"""Highlight reels: a few seconds of each review item, stitched into one video.

A reel is saved as a normal export, so it shows up on the Exports page with
everything that page already does (play, rename, download, delete).
"""

import datetime
import logging
import os
import random
import string
import subprocess as sp
import threading
from dataclasses import dataclass
from multiprocessing.synchronize import Event as MpEvent

from frigate.config import FrigateConfig
from frigate.config.video_tools import HighlightReelConfig
from frigate.const import CLIPS_DIR, EXPORT_DIR
from frigate.models import Export, ReviewSegment
from frigate.video_tools.clips import (
    Window,
    local_timezone,
    merge_windows,
    render_windows,
    ts,
)
from frigate.video_tools.share import cleanup_expired

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReelRequest:
    camera: str
    start: float
    end: float
    severity: list[str]
    seconds_per_item: int
    pre_roll: int
    max_items: int
    name: str


def day_range(config: FrigateConfig, day: datetime.date) -> tuple[float, float]:
    """Start and end timestamps of a local calendar day."""
    tz = local_timezone(config)
    start = datetime.datetime.combine(day, datetime.time.min, tz)
    end = start + datetime.timedelta(days=1)
    return start.timestamp(), end.timestamp()


def plan_windows(
    reviews: list[ReviewSegment], camera: str, request: ReelRequest
) -> list[Window]:
    """The video windows that make up a reel, oldest first."""
    windows = []

    for review in reviews[: request.max_items]:
        start = ts(review.start_time) - request.pre_roll
        end = start + request.pre_roll + request.seconds_per_item

        if review.end_time is not None:
            # short items keep their real end plus a little after it
            end = min(end, ts(review.end_time) + 1)

        windows.append(Window(camera, max(start, request.start), min(end, request.end)))

    return merge_windows(windows)


def find_reviews(request: ReelRequest) -> list[ReviewSegment]:
    return list(
        ReviewSegment.select()
        .where(
            ReviewSegment.camera == request.camera,
            ReviewSegment.start_time >= request.start,
            ReviewSegment.start_time < request.end,
            ReviewSegment.severity << request.severity,
        )
        .order_by(ReviewSegment.start_time.asc())
    )


def _export_id(camera: str) -> str:
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return f"{camera}_{suffix}"


def _save_thumbnail(config: FrigateConfig, video_path: str, export_id: str) -> str:
    os.makedirs(os.path.join(CLIPS_DIR, "export"), exist_ok=True)
    thumb_path = os.path.join(CLIPS_DIR, f"export/{export_id}.jpg")
    cmd = [
        config.ffmpeg.ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        video_path,
        "-vf",
        "scale=-1:180",
        "-frames:v",
        "1",
        "-q:v",
        "8",
        thumb_path,
    ]

    try:
        sp.run(cmd, capture_output=True, timeout=60)
    except (sp.TimeoutExpired, OSError):
        logger.warning("Unable to make a thumbnail for %s", video_path)

    return thumb_path


def build_reel(config: FrigateConfig, request: ReelRequest) -> str | None:
    """Render a reel into a new export. Returns the export id, or None.

    Runs in the caller's thread; the API starts it in a background thread.
    """
    reviews = find_reviews(request)

    if not reviews:
        logger.info("No review items for a %s highlight reel", request.camera)
        return None

    windows = plan_windows(reviews, request.camera, request)
    export_id = _export_id(request.camera)
    day = datetime.datetime.fromtimestamp(request.start, local_timezone(config))
    video_path = os.path.join(
        EXPORT_DIR,
        f"{request.camera}_highlights_{day.strftime('%Y%m%d')}_{export_id.split('_')[-1]}.mp4",
    )
    thumb_path = os.path.join(CLIPS_DIR, f"export/{export_id}.jpg")

    Export.insert(
        {
            Export.id: export_id,
            Export.camera: request.camera,
            Export.name: request.name[:100],
            Export.date: request.start,
            Export.video_path: video_path,
            Export.thumb_path: thumb_path,
            Export.in_progress: True,
        }
    ).execute()

    os.makedirs(EXPORT_DIR, exist_ok=True)

    try:
        rendered = render_windows(config.ffmpeg, request.camera, windows, video_path)
    finally:
        # a reel that never finished must not sit on the Exports page forever
        if not os.path.exists(video_path):
            Export.delete().where(Export.id == export_id).execute()

    if not rendered:
        Export.delete().where(Export.id == export_id).execute()
        return None

    _save_thumbnail(config, video_path, export_id)
    Export.update({Export.in_progress: False}).where(Export.id == export_id).execute()
    logger.info("Built %s highlight reel with %d clips", request.camera, len(windows))
    return export_id


def reel_request(
    config: FrigateConfig,
    camera: str,
    day: datetime.date,
    settings: HighlightReelConfig,
    severity: list[str] | None = None,
    seconds_per_item: int | None = None,
) -> ReelRequest:
    start, end = day_range(config, day)
    return ReelRequest(
        camera=camera,
        start=start,
        end=end,
        severity=severity or settings.severity,
        seconds_per_item=seconds_per_item or settings.seconds_per_item,
        pre_roll=settings.pre_roll,
        max_items=settings.max_items,
        name=f"Highlights {camera.replace('_', ' ')} {day.isoformat()}",
    )


def reel_cameras(config: FrigateConfig, settings: HighlightReelConfig) -> list[str]:
    """Cameras that get a daily reel."""
    if settings.cameras:
        return [c for c in settings.cameras if c in config.cameras]

    return [
        name
        for name, camera in config.cameras.items()
        if camera.enabled_in_config and camera.record.enabled
    ]


class VideoToolsScheduler(threading.Thread):
    """Builds the daily reels and removes expired share links."""

    CHECK_INTERVAL = 60

    def __init__(self, config: FrigateConfig, stop_event: MpEvent) -> None:
        super().__init__(name="video_tools", daemon=True)
        self.config = config
        self.stop_event = stop_event
        self.last_reel_day: datetime.date | None = None

    def due_day(self, now: datetime.datetime) -> datetime.date | None:
        """The day whose reels should be built now, if any."""
        settings = self.config.video_tools.highlights

        if not settings.auto:
            return None

        if now.strftime("%H:%M") < settings.time:
            return None

        yesterday = now.date() - datetime.timedelta(days=1)

        if self.last_reel_day == yesterday:
            return None

        return yesterday

    def run_once(self, now: datetime.datetime) -> None:
        try:
            cleanup_expired()
        except Exception:
            logger.exception("Failed to clean up expired share links")

        day = self.due_day(now)

        if day is None:
            return

        self.last_reel_day = day
        settings = self.config.video_tools.highlights

        for camera in reel_cameras(self.config, settings):
            if self.stop_event.is_set():
                return

            request = reel_request(self.config, camera, day, settings)

            # a restart after the build time must not build the same reel twice
            if Export.select().where(Export.name == request.name).exists():
                continue

            try:
                build_reel(self.config, request)
            except Exception:
                logger.exception("Failed to build the %s highlight reel", camera)

    def run(self) -> None:
        while not self.stop_event.wait(self.CHECK_INTERVAL):
            self.run_once(datetime.datetime.now(local_timezone(self.config)))
