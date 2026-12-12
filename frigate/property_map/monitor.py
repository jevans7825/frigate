"""Thread that follows objects across cameras and locates sounds on the map."""

import logging
import threading
import time
import uuid
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

from frigate.comms.detections_updater import DetectionSubscriber, DetectionTypeEnum
from frigate.config import FrigateConfig
from frigate.const import REPLAY_CAMERA_PREFIX
from frigate.household.monitor import FrameSource
from frigate.models import CrossCameraLink, SoundLocation
from frigate.property_map.cross_camera import CrossCameraTracker, Link
from frigate.property_map.layout import Layout, load_layout
from frigate.property_map.sound import Sound, SoundLocator

logger = logging.getLogger(__name__)

# a frame older than this is stale; objects in it say nothing about now
STALE_FRAME_S = 30

# seconds between deletions of old history
CLEANUP_S = 3600

# seconds to wait for audio between tracking rounds
AUDIO_WAIT_S = 0.2


class PropertyMapMonitor(threading.Thread):
    """Cross-camera links and located sounds, kept up to date every second."""

    def __init__(
        self,
        config: FrigateConfig,
        frames: FrameSource,
        camera_metrics: Any,
        stop_event: MpEvent,
    ) -> None:
        super().__init__(name="property_map", daemon=True)
        self.config = config
        self.settings = config.property_map
        self.frames = frames
        self.camera_metrics = camera_metrics
        self.stop_event = stop_event
        self._lock = threading.Lock()
        self.layout, self.image = load_layout()
        self.tracker = CrossCameraTracker(self.settings.cross_camera, self.layout)
        self.sounds = SoundLocator(self.settings.sound_locator, self.layout)
        self._last_tick = 0.0
        self._last_cleanup = 0.0

    # ---- layout ----------------------------------------------------------

    def apply_layout(self, layout: Layout, image: str | None = None) -> None:
        """Use a newly saved layout."""
        with self._lock:
            self.layout = layout

            if image is not None:
                self.image = image

            self.tracker.set_layout(layout)
            self.sounds.set_layout(layout)

    # ---- helpers ---------------------------------------------------------

    def _cameras(self) -> list[str]:
        return [
            name
            for name, camera in self.config.cameras.items()
            if camera.enabled and not name.startswith(REPLAY_CAMERA_PREFIX)
        ]

    def _fresh(self, camera: str, now: float) -> bool:
        return now - self.frames.get_current_frame_time(camera) <= STALE_FRAME_S

    # ---- tracking --------------------------------------------------------

    def track(self, now: float) -> None:
        links: list[Link] = []

        with self._lock:
            for camera in self._cameras():
                if not self._fresh(camera, now):
                    self.tracker.forget_camera(camera)
                    continue

                detect = self.config.cameras[camera].detect
                self.tracker.update(
                    camera,
                    self.frames.get_tracked_objects(camera),
                    detect.width or 1,
                    detect.height or 1,
                    now,
                )

            links = self.tracker.link(now)

        for link in links:
            logger.debug(
                "Followed %s from %s to %s (score %.2f)",
                link.label,
                link.from_camera,
                link.to_camera,
                link.score,
            )

        if links:
            self._store_links(links)

    def _store_links(self, links: list[Link]) -> None:
        try:
            CrossCameraLink.insert_many(
                [
                    {
                        "id": f"{link.time:.0f}-{uuid.uuid4().hex[:8]}",
                        "identity": link.identity,
                        "label": link.label,
                        "from_camera": link.from_camera,
                        "from_object": link.from_object,
                        "to_camera": link.to_camera,
                        "to_object": link.to_object,
                        "gap": link.gap,
                        "score": link.score,
                        "reasons": link.reasons,
                        "time": link.time,
                    }
                    for link in links
                ]
            ).execute()
        except Exception:
            logger.exception("Failed to store cross-camera links")

    def handoff(self, object_id: str) -> dict[str, Any] | None:
        """Where a followed object is now, if it moved to another camera."""
        with self._lock:
            sighting = self.tracker.handoff(object_id)

        return sighting.to_dict() if sighting else None

    # ---- sounds ----------------------------------------------------------

    def hear(self, camera: str, when: float, dbfs: float, labels: list[str]) -> None:
        with self._lock:
            self.sounds.hear(camera, when, dbfs, labels)

    def finish_sounds(self, now: float) -> None:
        with self._lock:
            done = self.sounds.finish(now)

        if done:
            self._store_sounds(done)

    def _store_sounds(self, sounds: list[Sound]) -> None:
        try:
            SoundLocation.insert_many(
                [
                    {
                        "id": sound.id,
                        "label": sound.label,
                        "start_time": sound.start,
                        "end_time": sound.end,
                        "levels": {c: round(v, 1) for c, v in sound.levels.items()},
                        "loudest_camera": sound.loudest,
                        "x": sound.x,
                        "y": sound.y,
                        "radius": sound.radius,
                    }
                    for sound in sounds
                    if sound.levels
                ]
            ).on_conflict_replace().execute()
        except Exception:
            logger.exception("Failed to store located sounds")

    # ---- live view -------------------------------------------------------

    def live(self, cameras: list[str]) -> dict[str, Any]:
        """Objects on the map, each camera's loudness, and sounds being heard."""
        now = time.time()
        objects: list[dict[str, Any]] = []
        levels: dict[str, float] = {}

        for camera in cameras:
            if camera not in self.config.cameras:
                continue

            metrics = self.camera_metrics.get(camera) if self.camera_metrics else None

            if (
                metrics is not None
                and self.config.cameras[camera].audio.enabled
                and metrics.audio_dBFS.value
            ):
                levels[camera] = round(float(metrics.audio_dBFS.value), 1)

            if not self._fresh(camera, now):
                continue

            detect = self.config.cameras[camera].detect
            tracked = self.frames.get_tracked_objects(camera)

            with self._lock:
                for obj in tracked:
                    if obj.get("false_positive"):
                        continue

                    pos = self.tracker.position(
                        camera,
                        obj.get("box") or [],
                        detect.width or 1,
                        detect.height or 1,
                    )

                    if pos is None:
                        continue

                    objects.append(
                        {
                            "camera": camera,
                            "id": obj["id"],
                            "label": obj.get("label"),
                            "sub_label": obj.get("sub_label"),
                            "stationary": obj.get("stationary", False),
                            "identity": self.tracker.identity_of(str(obj["id"])),
                            "x": round(pos[0], 1),
                            "y": round(pos[1], 1),
                        }
                    )

        return {
            "time": now,
            "objects": objects,
            "levels": levels,
            "sounds": self.open_sounds(cameras),
        }

    def open_sounds(self, cameras: list[str]) -> list[dict[str, Any]]:
        """Sounds still being heard, loudest on one of the given cameras."""
        with self._lock:
            return [
                sound.to_dict()
                for sound in self.sounds.active()
                if sound.levels and sound.loudest in cameras
            ]

    # ---- loop ------------------------------------------------------------

    def cleanup(self, now: float) -> None:
        try:
            CrossCameraLink.delete().where(
                CrossCameraLink.time
                < now - self.settings.cross_camera.retain_days * 86400
            ).execute()
            SoundLocation.delete().where(
                SoundLocation.start_time
                < now - self.settings.sound_locator.retain_days * 86400
            ).execute()
        except Exception:
            logger.exception("Failed to delete old property map history")

    def tick(self, now: float) -> None:
        """Run whatever is due. The loop calls this about every second."""
        self.track(now)
        self.finish_sounds(now)

        if now - self._last_cleanup >= CLEANUP_S:
            self._last_cleanup = now
            self.cleanup(now)

    def _read_audio(self, subscriber: DetectionSubscriber) -> None:
        """Take every waiting audio reading."""
        timeout: float = AUDIO_WAIT_S

        while True:
            update = subscriber.check_for_update(timeout=timeout)

            if not update or update[0] is None:
                return

            timeout = 0
            _, data = update

            try:
                camera, when, dbfs, labels = data
            except (TypeError, ValueError):
                continue

            if camera in self.config.cameras:
                self.hear(str(camera), float(when), float(dbfs), list(labels or []))

    def run(self) -> None:
        audio_used = self.settings.sound_locator.enabled and any(
            camera.audio.enabled_in_config for camera in self.config.cameras.values()
        )
        subscriber = (
            DetectionSubscriber(DetectionTypeEnum.audio.value) if audio_used else None
        )

        while not self.stop_event.is_set():
            if subscriber is not None:
                try:
                    self._read_audio(subscriber)
                except Exception:
                    logger.exception("Failed to read audio levels")
            else:
                self.stop_event.wait(AUDIO_WAIT_S)

            now = time.time()

            if now - self._last_tick < 1:
                continue

            self._last_tick = now

            try:
                self.tick(now)
            except Exception:
                logger.exception("Property map check failed")

        # keep the sounds still being heard
        with self._lock:
            open_sounds = self.sounds.active()

        if open_sounds:
            self._store_sounds(open_sounds)

        if subscriber is not None:
            subscriber.stop()

        logger.info("Exiting property map monitor")
