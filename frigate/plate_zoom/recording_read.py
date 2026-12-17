"""Read plates from the full resolution recording after a car leaves.

Live license plate recognition only sees the detect stream. On a camera that
records at 2560x1920 but detects at 1280x720, a plate in the driveway is
about ten pixels tall there, too small to read, while the recording shows it
clearly. This thread waits for car events to end, takes a few frames from the
recording at the car's best moment, enhances the area around the car, and
reads it with the same reader as the Enhance dialog.
"""

import logging
import os
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import cv2
import numpy as np

from frigate.comms.embeddings_updater import EmbeddingsRequestor
from frigate.comms.event_metadata_updater import (
    EventMetadataPublisher,
    EventMetadataTypeEnum,
)
from frigate.config import FrigateConfig
from frigate.models import Event, PlateZoom, Recordings
from frigate.plate_zoom.controller import SNAPSHOT_DIR
from frigate.util.recording_coverage import recording_overlap
from frigate.video_tools.enhance import EnhanceOptions, enhance_frames, read_frames
from frigate.video_tools.plate_reader import (
    Candidate,
    best_plate,
    match_known,
    request_reads,
    vote,
)
from frigate.video_tools.straighten import straighten

logger = logging.getLogger(__name__)

# how often to look for ended events
CHECK_SECONDS = 15
# recordings are written in segments, so wait this long after an event ends
SETTLE_SECONDS = 30
# events that ended longer ago than this are left alone
LOOKBACK_SECONDS = 20 * 60
# margin kept around the car, as a share of its size
CAR_MARGIN = 0.1
# margin kept around a detected plate, as a share of its size on each side
PLATE_MARGIN = 1.0
READ_TRIES = 3
# a read counts as the plate when its vote share is at least this
MIN_SHARE = 0.4


class _ReadClient:
    """What request_reads expects: something with a requestor."""

    def __init__(self) -> None:
        self.requestor = EmbeddingsRequestor()


def read_area(data: dict[str, Any]) -> tuple[float, float, float, float] | None:
    """The part of the frame to read, as relative x, y, w, h.

    The stored license plate box is used with a wide margin when there is
    one, since it is the best guess of where the plate was. Otherwise the
    whole car is read and the reader finds the plate in it.
    """
    plates = [
        a
        for a in data.get("attributes") or []
        if a.get("label") == "license_plate" and a.get("box")
    ]

    if plates:
        x, y, w, h = max(plates, key=lambda a: a.get("score", 0))["box"]
        margin_x, margin_y = w * PLATE_MARGIN, h * PLATE_MARGIN
    else:
        box = data.get("box")

        if not box or len(box) != 4:
            return None

        x, y, w, h = box
        margin_x, margin_y = w * CAR_MARGIN, h * CAR_MARGIN

    left = max(0.0, x - margin_x)
    top = max(0.0, y - margin_y)
    right = min(1.0, x + w + margin_x)
    bottom = min(1.0, y + h + margin_y)

    if right - left <= 0 or bottom - top <= 0:
        return None

    return left, top, right - left, bottom - top


def read_frames_area(
    config: FrigateConfig,
    reader: Any,
    camera: str,
    frames: list[np.ndarray],
    area: tuple[float, float, float, float],
    wait: Callable[[float], Any] = time.sleep,
) -> tuple[list[Candidate] | None, np.ndarray | None]:
    """Enhance an area of a few frames and read the plate in it.

    Returns the candidates, or None if the reader didn't answer, and the
    enhanced picture that was read.
    """
    x, y, w, h = area
    result = enhance_frames(
        frames,
        EnhanceOptions(
            x=x, y=y, w=w, h=h, scale=2.0, stack=len(frames), straighten=False
        ),
    )
    images = [result.image] + [straighten(layer) for layer in result.layers]

    for _ in range(READ_TRIES):
        reads = request_reads(reader, camera, images)

        if reads is not None:
            candidates = match_known(
                vote(reads),
                config.lpr.known_plates,
                max(config.lpr.match_distance, 1),
            )
            return candidates, result.image

        wait(1)

    return None, result.image


def _write_image(camera: str, row_id: str, image: np.ndarray) -> str:
    folder = os.path.join(SNAPSHOT_DIR, camera)
    path = os.path.join(folder, f"{row_id}.jpg")

    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        logger.warning("Unable to create %s", folder)
        return ""

    # the close-up and its car crop are the same picture here
    for name in (path, path.replace(".jpg", "-car.jpg")):
        cv2.imwrite(name, image, [int(cv2.IMWRITE_JPEG_QUALITY), 92])

    return path


def store_read(
    config: FrigateConfig,
    publisher: EventMetadataPublisher | None,
    camera: str,
    event_id: str,
    label: str,
    sub_label: str | None,
    candidates: list[Candidate] | None,
    image: np.ndarray | None,
) -> tuple[Candidate | None, str | None]:
    """Save a plate read made without zooming, and set the event's plate.

    The read is stored with the close-ups, marked with zoom 0, so it shows
    on the tracked object's page. Returns the plate that was set, if any,
    and the stored row's id when it has a picture.
    """
    lpr = config.lpr
    best = (
        best_plate(candidates, MIN_SHARE, lpr.min_plate_length, lpr.format)
        if candidates
        else None
    )

    if candidates is None:
        status = "not_read"
    elif best is None:
        status = "no_plate"
    else:
        status = "read"

    row_id = f"{time.time():.3f}-{uuid.uuid4().hex[:8]}"
    snapshot = _write_image(camera, row_id, image) if image is not None else ""

    try:
        PlateZoom.insert(
            id=row_id,
            camera=camera,
            event_id=event_id,
            label=label,
            time=time.time(),
            status=status,
            plate=best.text if best else None,
            confidence=best.confidence if best else 0,
            candidates=[asdict(c) for c in candidates or []],
            # 0 marks a read without a PTZ zoom
            zoom=0,
            plate_width=0,
            snapshot=snapshot,
        ).execute()
    except Exception:
        logger.exception("Failed to store a plate read")
        snapshot = ""

    stored = row_id if snapshot else None

    if best is None or publisher is None or not event_id:
        return best, stored

    publisher.publish(
        (event_id, "recognized_license_plate", best.text, best.confidence),
        EventMetadataTypeEnum.attribute.value,
    )

    if best.known_name and not sub_label:
        publisher.publish(
            (event_id, best.known_name, best.confidence),
            EventMetadataTypeEnum.sub_label.value,
        )

    return best, stored


class RecordingPlateReader(threading.Thread):
    """Read plates of ended car events from the recording."""

    def __init__(self, config: FrigateConfig, stop_event: MpEvent) -> None:
        super().__init__(name="plate_recording_read", daemon=True)
        self.config = config
        self.settings = config.plate_zoom.recording_read
        self.stop_event = stop_event
        # event id to when it was read, so each event is read once
        self.checked: dict[str, float] = {}
        self.recent: dict[str, deque[float]] = {}
        self._reader: _ReadClient | None = None
        self._metadata: EventMetadataPublisher | None = None

    def cameras(self) -> list[str]:
        """Cameras with license plate recognition on that are read."""
        wanted = self.settings.cameras or list(self.config.cameras)
        return [
            camera
            for camera in wanted
            if camera in self.config.cameras
            and self.config.cameras[camera].lpr.enabled
            and self.config.cameras[camera].record.enabled
        ]

    def wanted(self, event: Event) -> bool:
        """Whether an ended event is worth reading."""
        data = event.data or {}

        if data.get("recognized_license_plate"):
            return False

        if self.settings.zones and not set(event.zones or []) & set(
            self.settings.zones
        ):
            return False

        box = data.get("box") or [0, 0, 0, 0]
        return float(box[2]) >= self.settings.min_car_width

    def _allowed(self, camera: str, now: float) -> bool:
        recent = self.recent.setdefault(camera, deque())

        while recent and now - recent[0] > 3600:
            recent.popleft()

        if len(recent) >= self.settings.max_per_hour:
            return False

        recent.append(now)
        return True

    def pending(self, now: float) -> list[Event]:
        cameras = self.cameras()

        if not cameras:
            return []

        events = (
            Event.select()
            .where(Event.camera << cameras)
            .where(Event.label << self.settings.labels)
            .where(Event.end_time.is_null(False))
            .where(Event.end_time >= now - LOOKBACK_SECONDS)
            .where(Event.end_time <= now - SETTLE_SECONDS)
            .order_by(Event.end_time.asc())
        )
        return [e for e in events if e.id not in self.checked and self.wanted(e)]

    def frames_at(self, camera: str, when: float, count: int) -> list[Any]:
        recording = (
            Recordings.select(Recordings.path, Recordings.start_time)
            .where(recording_overlap(when, when))
            .where(Recordings.camera == camera)
            .order_by(Recordings.stream_type.asc(), Recordings.start_time.desc())
            .first()
        )

        if recording is None:
            return []

        return read_frames(
            self.config.ffmpeg,
            recording.path,
            when - float(recording.start_time),
            count,
        )

    def read_event(
        self, event: Event
    ) -> tuple[list[Candidate] | None, np.ndarray | None]:
        """Read the plate of one event from the recording."""
        data = event.data or {}
        area = read_area(data)
        # stored as a timestamp, though the field is typed as a datetime
        start: Any = event.start_time
        when = float(data.get("snapshot_frame_time") or 0) or float(start)

        if area is None:
            return None, None

        frames = self.frames_at(event.camera, when, self.settings.frames)

        if not frames:
            return None, None

        if self._reader is None:
            self._reader = _ReadClient()

        return read_frames_area(
            self.config, self._reader, event.camera, frames, area, self.stop_event.wait
        )

    def save(
        self,
        event: Event,
        candidates: list[Candidate] | None,
        image: np.ndarray | None = None,
    ) -> None:
        if self._metadata is None:
            self._metadata = EventMetadataPublisher()

        best, _ = store_read(
            self.config,
            self._metadata,
            event.camera,
            event.id,
            event.label,
            event.sub_label,
            candidates,
            image,
        )

        if best is not None:
            logger.debug(
                "%s: read plate %s for %s from the recording",
                event.camera,
                best.text,
                event.id,
            )

    def check(self, now: float) -> None:
        for event in self.pending(now):
            if self.stop_event.is_set():
                return

            self.checked[event.id] = now

            if not self._allowed(event.camera, now):
                continue

            candidates, image = self.read_event(event)
            self.save(event, candidates, image)

        # forget events too old to come up again
        self.checked = {
            event_id: seen
            for event_id, seen in self.checked.items()
            if now - seen < LOOKBACK_SECONDS * 2
        }

    def run(self) -> None:
        if not self.settings.enabled:
            return

        while not self.stop_event.wait(CHECK_SECONDS):
            try:
                self.check(time.time())
            except Exception:
                logger.exception("Reading plates from recordings failed")

        if self._metadata is not None:
            self._metadata.stop()

        if self._reader is not None:
            self._reader.requestor.stop()
