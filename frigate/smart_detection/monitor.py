"""Thread that samples zone occupancy and watches for left behind objects."""

import datetime
import json
import logging
import os
import threading
import time
import uuid
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import cv2
import numpy as np
from titlecase import titlecase

from frigate.config import FrigateConfig
from frigate.const import CLIPS_DIR, REPLAY_CAMERA_PREFIX
from frigate.household.monitor import (
    FrameSource,
    Publisher,
    TrackedObjectFrameSource,
)
from frigate.models import SmartAlert, ZoneOccupancy
from frigate.smart_detection.left_behind import (
    AlertKind,
    LeftBehindWatcher,
    ObjectAlert,
)
from frigate.smart_detection.occupancy import (
    CountKey,
    OccupancyRow,
    OccupancySampler,
    count_zones,
)

logger = logging.getLogger(__name__)

SNAPSHOT_DIR = os.path.join(CLIPS_DIR, "smart")

# a frame older than this is stale; objects in it say nothing about now
STALE_FRAME_S = 30

# seconds between deletions of old occupancy history
CLEANUP_S = 3600

# the topic web push and MQTT already route per camera
NOTIFY_TOPIC = "camera_monitoring"


class SmartFrameSource(TrackedObjectFrameSource):
    """The household frame source, with the extra object fields needed here."""

    def get_tracked_objects(self, camera: str) -> list[dict[str, Any]]:
        state = self.processor.get_camera_state(camera)

        if state is None:
            return []

        with state.current_frame_lock:
            return [
                {
                    "id": object_id,
                    "label": obj.obj_data.get("label"),
                    "sub_label": _sub_label_name(obj.obj_data.get("sub_label")),
                    "current_zones": list(obj.current_zones),
                    "false_positive": obj.false_positive,
                    "box": [int(v) for v in obj.obj_data.get("box", (0, 0, 0, 0))],
                    "stationary": not obj.active,
                    "score": float(obj.obj_data.get("score", 0.0)),
                    "frame_time": float(obj.obj_data.get("frame_time", 0.0)),
                }
                for object_id, obj in state.tracked_objects.items()
            ]


def _sub_label_name(sub_label: Any) -> str | None:
    if isinstance(sub_label, (list, tuple)):
        sub_label = sub_label[0] if sub_label else None

    return str(sub_label) if sub_label else None


class SmartDetectionMonitor(threading.Thread):
    """Zone occupancy history and left behind and taken away alerts."""

    def __init__(
        self,
        config: FrigateConfig,
        frames: FrameSource,
        publisher: Publisher,
        stop_event: MpEvent,
    ) -> None:
        super().__init__(name="smart_detection", daemon=True)
        self.config = config
        self.smart = config.smart_detection
        self.frames = frames
        self.publisher = publisher
        self.stop_event = stop_event
        self._lock = threading.Lock()
        self.sampler = OccupancySampler(self.smart.occupancy.bucket_minutes * 60)
        self.left_behind = LeftBehindWatcher(self.smart.left_behind, time.time())
        self._last_cleanup = 0.0

    # ---- helpers ---------------------------------------------------------

    def _cameras(self, names: list[str] | None = None) -> list[str]:
        """Configured, enabled, real cameras from a list, or all if it is empty."""
        candidates = names or list(self.config.cameras.keys())
        return [
            name
            for name in candidates
            if name in self.config.cameras
            and not name.startswith(REPLAY_CAMERA_PREFIX)
            and self.config.cameras[name].enabled
        ]

    def _fresh(self, camera: str, now: float) -> bool:
        return now - self.frames.get_current_frame_time(camera) <= STALE_FRAME_S

    def _camera_name(self, camera: str) -> str:
        camera_config = self.config.cameras.get(camera)
        friendly = (
            getattr(camera_config, "friendly_name", None) if camera_config else None
        )
        return str(friendly or titlecase(camera.replace("_", " ")))

    def tracked_objects(self, camera: str) -> list[dict[str, Any]]:
        """A camera's tracked objects, or none if its frames are stale."""
        if not self._fresh(camera, time.time()):
            return []

        return self.frames.get_tracked_objects(camera)

    # ---- occupancy -------------------------------------------------------

    def sample_occupancy(self, now: float) -> None:
        if not self.smart.occupancy.enabled:
            return

        counts: dict[CountKey, int] = {}

        for camera in self._cameras():
            if not self.config.cameras[camera].zones or not self._fresh(camera, now):
                continue

            counts.update(
                count_zones(
                    camera,
                    self.frames.get_tracked_objects(camera),
                    self.smart.occupancy.labels,
                )
            )

        with self._lock:
            finished = self.sampler.sample(counts, now)

        if finished:
            self._store_occupancy(finished)

    def _store_occupancy(self, rows: list[OccupancyRow]) -> None:
        try:
            ZoneOccupancy.insert_many(
                [
                    {
                        "camera": row.camera,
                        "zone": row.zone,
                        "label": row.label,
                        "bucket": row.bucket,
                        "max_count": row.max_count,
                        "avg_count": row.avg_count,
                    }
                    for row in rows
                ]
            ).on_conflict_replace().execute()
        except Exception:
            logger.exception("Failed to store zone occupancy")

    def live_occupancy(self) -> dict[str, dict[str, dict[str, int]]]:
        """Camera to zone to label counts right now, with every zone listed."""
        with self._lock:
            current = dict(self.sampler.current)

        result: dict[str, dict[str, dict[str, int]]] = {}

        for camera in self._cameras():
            zones = self.config.cameras[camera].zones

            if not zones:
                continue

            result[camera] = {zone: {} for zone in zones}

        for (camera, zone, label), count in current.items():
            if camera in result and zone in result[camera]:
                result[camera][zone][label] = count

        return result

    def partial_occupancy(self) -> list[OccupancyRow]:
        """Rows for the history step in progress."""
        with self._lock:
            return self.sampler.partial()

    def cleanup(self, now: float) -> None:
        cutoff = now - self.smart.occupancy.retain_days * 86400

        try:
            ZoneOccupancy.delete().where(ZoneOccupancy.bucket < cutoff).execute()
            # alerts are kept as long as the occupancy history
            SmartAlert.delete().where(SmartAlert.time < cutoff).execute()
        except Exception:
            logger.exception("Failed to delete old smart detection history")

    # ---- left behind and taken away -------------------------------------

    def check_left_behind(self, now: float) -> None:
        config = self.smart.left_behind

        if not config.enabled:
            return

        for camera in self._cameras(config.cameras):
            if not self._fresh(camera, now):
                self.left_behind.pause(camera, now)
                continue

            alerts = self.left_behind.update(
                camera, self.frames.get_tracked_objects(camera), now
            )

            for alert in alerts:
                self._on_alert(alert)

    def _on_alert(self, alert: ObjectAlert) -> None:
        name = self._camera_name(alert.camera)
        label = alert.label.replace("_", " ")
        logger.info(
            "%s %s on %s", alert.label, alert.kind.value.replace("_", " "), alert.camera
        )
        snapshot = self._save_snapshot(alert)
        alert_id = f"{alert.time:.0f}-{uuid.uuid4().hex[:8]}"

        try:
            SmartAlert.create(
                id=alert_id,
                camera=alert.camera,
                kind=alert.kind.value,
                label=alert.label,
                object_id=alert.object_id,
                zones=alert.zones,
                box=alert.box,
                time=alert.time,
                snapshot=snapshot,
            )
        except Exception:
            logger.exception("Failed to store smart detection alert")

        if not self.smart.left_behind.notify:
            return

        if alert.kind == AlertKind.left_behind:
            title = f"Something left at {name}"
            message = f"A {label} has been sitting at {name} since {_clock(alert.time - self.smart.left_behind.left_after)}."
        else:
            title = f"Something taken from {name}"
            message = f"A {label} that was sitting at {name} is gone as of {_clock(alert.time)}."

        payload = {
            "camera": alert.camera,
            "source": "smart_detection",
            "kind": alert.kind.value,
            "title": title,
            "message": message,
            "direct_url": f"/insights?tab=alerts&camera={alert.camera}",
            "image": snapshot,
        }

        try:
            self.publisher.publish(NOTIFY_TOPIC, json.dumps(payload))
        except Exception:
            logger.exception("Failed to publish smart detection notification")

    def _save_snapshot(self, alert: ObjectAlert) -> str:
        """Save the current frame with the object's box; return its media path."""
        frame: np.ndarray | None = self.frames.get_current_frame(alert.camera)

        if frame is None:
            return ""

        frame = frame.copy()
        x1, y1, x2, y2 = alert.box
        color = (0, 165, 255) if alert.kind == AlertKind.taken_away else (0, 255, 255)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 3)
        os.makedirs(SNAPSHOT_DIR, exist_ok=True)
        file_name = f"{alert.kind.value}-{alert.camera}-{int(alert.time)}.jpg"

        if not cv2.imwrite(
            os.path.join(SNAPSHOT_DIR, file_name),
            frame,
            [int(cv2.IMWRITE_JPEG_QUALITY), 80],
        ):
            logger.warning("Could not save the alert snapshot for %s", alert.camera)
            return ""

        return f"clips/smart/{file_name}"

    # ---- loop ------------------------------------------------------------

    def tick(self, now: float) -> None:
        """Run whatever checks are due. The loop calls this every second."""
        self.sample_occupancy(now)
        self.check_left_behind(now)

        if now - self._last_cleanup >= CLEANUP_S:
            self._last_cleanup = now
            self.cleanup(now)

    def run(self) -> None:
        while not self.stop_event.wait(1):
            try:
                self.tick(time.time())
            except Exception:
                logger.exception("Smart detection check failed")

        # keep the step in progress
        with self._lock:
            rows = self.sampler.flush()

        if rows:
            self._store_occupancy(rows)

        logger.info("Exiting smart detection monitor")


def _clock(timestamp: float) -> str:
    return datetime.datetime.fromtimestamp(timestamp).strftime("%H:%M")
