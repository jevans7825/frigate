"""Thread that runs the household helpers and publishes what they find."""

import datetime
import glob
import json
import logging
import os
import threading
import time
from multiprocessing.managers import DictProxy
from multiprocessing.synchronize import Event as MpEvent
from typing import Any, Protocol

import cv2
import numpy as np
from titlecase import titlecase

from frigate.camera import CameraMetrics
from frigate.config import FrigateConfig
from frigate.const import CLIPS_DIR, REPLAY_CAMERA_PREFIX
from frigate.household.bins import BinNightScheduler, BinReminder, next_collection
from frigate.household.health import (
    CameraTamperState,
    FrameSignature,
    OfflineTracker,
    TamperReason,
    TamperThresholds,
    check_tamper,
    frame_signature,
)
from frigate.household.mail import MailDelivery, MailWatcher
from frigate.notices import raise_notice, resolve_notice

logger = logging.getLogger(__name__)

HOUSEHOLD_DIR = os.path.join(CLIPS_DIR, "household")
TAMPER_DIR = os.path.join(HOUSEHOLD_DIR, "tamper")

# cameras take a while to connect after a start
STARTUP_GRACE_S = 60

# seconds between offline checks; fps samples update about this often
OFFLINE_CHECK_S = 5

# seconds between bin night checks
BIN_CHECK_S = 30

# a frame older than this is stale, so tamper checks skip it
STALE_FRAME_S = 60

# the topic web push and MQTT already route per camera
NOTIFY_TOPIC = "camera_monitoring"


class Publisher(Protocol):
    def publish(self, topic: str, payload: Any, retain: bool = False) -> None: ...


class FrameSource(Protocol):
    def get_current_frame(
        self, camera: str, draw_options: dict[str, Any] = {}
    ) -> np.ndarray | None: ...

    def get_current_frame_time(self, camera: str) -> float: ...

    def get_tracked_objects(self, camera: str) -> list[dict[str, Any]]: ...


class TrackedObjectFrameSource:
    """Adapt the tracked object processor to what the monitor needs."""

    def __init__(self, processor: Any) -> None:
        self.processor = processor

    def get_current_frame(
        self, camera: str, draw_options: dict[str, Any] = {}
    ) -> np.ndarray | None:
        frame: np.ndarray | None = self.processor.get_current_frame(
            camera, draw_options
        )
        return frame

    def get_current_frame_time(self, camera: str) -> float:
        return float(self.processor.get_current_frame_time(camera))

    def get_tracked_objects(self, camera: str) -> list[dict[str, Any]]:
        state = self.processor.get_camera_state(camera)

        if state is None:
            return []

        # the processing thread changes these objects, so copy what is needed
        # under the same lock the current frame uses
        with state.current_frame_lock:
            return [
                {
                    "id": object_id,
                    "label": obj.obj_data.get("label"),
                    "sub_label": obj.obj_data.get("sub_label"),
                    "current_zones": list(obj.current_zones),
                    "false_positive": obj.false_positive,
                }
                for object_id, obj in state.tracked_objects.items()
            ]


class HouseholdMonitor(threading.Thread):
    """Camera offline and tamper alerts, mail's here, and bin night reminders."""

    def __init__(
        self,
        config: FrigateConfig,
        camera_metrics: "DictProxy | dict[str, CameraMetrics]",
        frames: FrameSource,
        publisher: Publisher,
        stop_event: MpEvent,
    ) -> None:
        super().__init__(name="household_monitor", daemon=True)
        self.config = config
        self.household = config.household
        self.camera_metrics = camera_metrics
        self.frames = frames
        self.publisher = publisher
        self.stop_event = stop_event
        self.started_at = time.time()
        self._lock = threading.Lock()

        self.offline = OfflineTracker(self.household.camera_offline.timeout)
        self._connection_published: dict[str, str] = {}

        self.tamper_states: dict[str, CameraTamperState] = {}
        self.tamper_thresholds = TamperThresholds(
            covered_std=self.household.tamper.covered_threshold,
            moved_similarity=self.household.tamper.moved_threshold,
            blur_ratio=self.household.tamper.blur_ratio,
        )

        self.mail: MailWatcher | None = None
        if self.household.mail.enabled:
            if self._valid_mail_config():
                self.mail = MailWatcher(self.household.mail)

        self.bins: BinNightScheduler | None = None
        if self.household.bin_night.enabled:
            if self.household.bin_night.camera in config.cameras:
                self.bins = BinNightScheduler(self.household.bin_night)
            else:
                logger.warning(
                    "Bin night camera %s is not configured, reminders are off",
                    self.household.bin_night.camera,
                )

        self._last_offline_check = 0.0
        self._last_bin_check = 0.0

    # ---- setup -----------------------------------------------------------

    def _valid_mail_config(self) -> bool:
        mail = self.household.mail
        camera = self.config.cameras.get(mail.camera or "")

        if camera is None:
            logger.warning(
                "Mail camera %s is not configured, mail alerts are off", mail.camera
            )
            return False

        if mail.zone not in camera.zones:
            logger.warning(
                "Zone %s is not on camera %s, mail alerts are off",
                mail.zone,
                mail.camera,
            )
            return False

        return True

    def _watched_cameras(self, names: list[str]) -> list[str]:
        """Configured, enabled, real cameras from a list, or all if it is empty."""
        candidates = names or list(self.config.cameras.keys())
        return [
            name
            for name in candidates
            if name in self.config.cameras
            and not name.startswith(REPLAY_CAMERA_PREFIX)
            and self.config.cameras[name].enabled
        ]

    def _tamper_cameras(self) -> list[str]:
        tamper = self.household.tamper
        cameras = self._watched_cameras(tamper.cameras)

        if tamper.cameras:
            return cameras

        # a PTZ camera moves on purpose; it is only checked when listed by name
        return [name for name in cameras if not self.config.cameras[name].onvif.host]

    def _camera_name(self, camera: str) -> str:
        camera_config = self.config.cameras.get(camera)
        friendly = (
            getattr(camera_config, "friendly_name", None) if camera_config else None
        )
        return str(friendly or titlecase(camera.replace("_", " ")))

    # ---- publishing ------------------------------------------------------

    def _notify(
        self,
        camera: str,
        kind: str,
        title: str,
        message: str,
        direct_url: str = "",
        image: str = "",
    ) -> None:
        """Send a push notification through the camera monitoring route."""
        payload = {
            "camera": camera,
            "source": "household",
            "kind": kind,
            "title": title,
            "message": message,
            "direct_url": direct_url,
            "image": image,
        }

        try:
            self.publisher.publish(NOTIFY_TOPIC, json.dumps(payload))
        except Exception:
            logger.exception("Failed to publish household %s notification", kind)

    def _publish_state(self, topic: str, payload: Any) -> None:
        try:
            self.publisher.publish(topic, payload, True)
        except Exception:
            logger.exception("Failed to publish %s", topic)

    def _save_snapshot(self, camera: str, name: str) -> str:
        """Save the camera's current frame; return its media path for push."""
        frame = self.frames.get_current_frame(camera)

        if frame is None:
            return ""

        os.makedirs(HOUSEHOLD_DIR, exist_ok=True)

        # one file per kind and camera; a new name each time so phones do
        # not show a cached older picture
        for old in glob.glob(os.path.join(HOUSEHOLD_DIR, f"{name}-{camera}-*.jpg")):
            try:
                os.remove(old)
            except OSError:
                pass

        file_name = f"{name}-{camera}-{int(time.time())}.jpg"
        path = os.path.join(HOUSEHOLD_DIR, file_name)

        if not cv2.imwrite(path, frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80]):
            logger.warning("Could not save %s snapshot for %s", name, camera)
            return ""

        return f"clips/household/{file_name}"

    # ---- camera offline --------------------------------------------------

    def check_offline(self, now: float) -> None:
        offline_config = self.household.camera_offline
        watched = set(self._watched_cameras(offline_config.cameras))

        for camera in set(self.camera_metrics.keys()) - watched:
            if self.offline.is_offline(camera):
                # disabling a camera is not the camera coming back online
                resolve_notice("camera_offline", camera)
            self.offline.forget(camera)

        for camera in watched:
            metrics = self.camera_metrics.get(camera)

            if metrics is None:
                continue

            change = self.offline.update(camera, float(metrics.camera_fps.value), now)
            state = "offline" if self.offline.is_offline(camera) else "online"

            # a camera only counts as online once it has sent a frame
            if state == "online" and metrics.camera_fps.value <= 0:
                continue

            if self._connection_published.get(camera) != state:
                self._connection_published[camera] = state
                self._publish_state(f"{camera}/connection", state)

            if change is None:
                continue

            name = self._camera_name(camera)

            if change.offline:
                logger.warning("Camera %s is offline", camera)
                raise_notice(
                    "camera_offline",
                    scope=camera,
                    params={"seconds": int(change.duration)},
                )
                self._notify(
                    camera,
                    "camera_offline",
                    f"{name} is offline",
                    f"{name} has sent no video for {int(change.duration)} seconds.",
                    direct_url="/system#cameras",
                )
            else:
                logger.info("Camera %s is back online", camera)
                resolve_notice("camera_offline", camera)
                self._notify(
                    camera,
                    "camera_online",
                    f"{name} is back online",
                    f"{name} was offline for {_duration_text(change.duration)}.",
                    direct_url=f"/#{camera}",
                )

    # ---- tamper ----------------------------------------------------------

    def _reference_path(self, camera: str, infrared: bool) -> str:
        return os.path.join(TAMPER_DIR, f"{camera}-{'ir' if infrared else 'day'}.png")

    def _load_references(self, camera: str, state: CameraTamperState) -> None:
        for infrared in (False, True):
            path = self._reference_path(camera, infrared)

            if not os.path.exists(path):
                continue

            gray: np.ndarray | None = cv2.imread(path, cv2.IMREAD_GRAYSCALE)

            # unreadable files come back as None despite the stubs
            if gray is None:
                continue

            signature = frame_signature(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR))
            signature.infrared = infrared
            state.references[infrared] = signature
            state.reference_times[infrared] = os.path.getmtime(path)

    def _store_reference(
        self,
        camera: str,
        state: CameraTamperState,
        signature: FrameSignature,
        now: float,
    ) -> None:
        state.references[signature.infrared] = signature
        state.reference_times[signature.infrared] = now

        try:
            os.makedirs(TAMPER_DIR, exist_ok=True)
            cv2.imwrite(
                self._reference_path(camera, signature.infrared), signature.gray
            )
        except (OSError, cv2.error):
            logger.warning("Could not save the tamper reference for %s", camera)

    def reset_tamper(self, camera: str) -> bool:
        """Forget a camera's reference views, for example after moving it on purpose."""
        with self._lock:
            state = self.tamper_states.get(camera)

            if state is None:
                return False

            if state.active:
                resolve_notice("camera_tamper", camera)

            self.tamper_states[camera] = CameraTamperState()

        for infrared in (False, True):
            try:
                os.remove(self._reference_path(camera, infrared))
            except FileNotFoundError:
                pass

        self._publish_state(f"{camera}/tamper", "ok")
        return True

    def check_tamper(self, now: float) -> None:
        tamper = self.household.tamper

        for camera in self._tamper_cameras():
            with self._lock:
                state = self.tamper_states.get(camera)

                if state is None:
                    state = CameraTamperState()
                    self._load_references(camera, state)
                    self.tamper_states[camera] = state

            if now - state.last_check < tamper.check_interval:
                continue

            state.last_check = now

            if self.offline.is_offline(camera):
                continue

            if now - self.frames.get_current_frame_time(camera) > STALE_FRAME_S:
                # detection is off or the camera stalled; start fresh later
                state.previous_std = None
                continue

            frame = self.frames.get_current_frame(camera)

            if frame is None:
                continue

            self._check_camera_tamper(camera, state, frame_signature(frame), now)

    def _check_camera_tamper(
        self,
        camera: str,
        state: CameraTamperState,
        signature: FrameSignature,
        now: float,
    ) -> None:
        tamper = self.household.tamper
        reference = state.references.get(signature.infrared)
        covered_active = (
            TamperReason.covered in state.active
            or TamperReason.covered in state.streaks
        )
        result = check_tamper(
            signature,
            reference,
            state.previous_std,
            self.tamper_thresholds,
            covered_active,
        )

        with self._lock:
            raised, cleared = state.record(result, tamper.confirm_checks)

        healthy = not result.reasons and not state.active and not state.streaks
        is_flat = signature.brightness_std < self.tamper_thresholds.covered_std
        reference_time = state.reference_times.get(signature.infrared, 0.0)

        if (
            healthy
            and not is_flat
            and (
                reference is None or now - reference_time >= tamper.reference_age * 3600
            )
        ):
            self._store_reference(camera, state, signature, now)

        if not raised and not cleared:
            return

        reasons = sorted(reason.value for reason in state.active)
        self._publish_state(f"{camera}/tamper", ",".join(reasons) or "ok")
        name = self._camera_name(camera)

        for reason in cleared:
            logger.info("Camera %s no longer looks %s", camera, reason.value)

        # one notice per camera that lists every current sign
        if not state.active:
            resolve_notice("camera_tamper", camera)
        elif raised:
            raise_notice(
                "camera_tamper", scope=camera, params={"reasons": ", ".join(reasons)}
            )

        for reason in raised:
            logger.warning("Camera %s looks %s", camera, reason.value)
            image = self._save_snapshot(camera, "tamper")
            self._notify(
                camera,
                "camera_tamper",
                f"{name} may have been tampered with",
                _TAMPER_MESSAGES[reason].format(name=name),
                direct_url=f"/#{camera}",
                image=image,
            )

    # ---- mail ------------------------------------------------------------

    def check_mail(self, now: float) -> None:
        if self.mail is None:
            return

        camera = self.household.mail.camera or ""

        if not self.config.cameras[camera].enabled:
            return

        with self._lock:
            delivery = self.mail.update(self.frames.get_tracked_objects(camera), now)

        if delivery is not None:
            self._on_delivery(delivery)

    def _on_delivery(self, delivery: MailDelivery) -> None:
        logger.info("Mail delivered at %s", delivery.camera)
        self._publish_mail_state()
        image = self._save_snapshot(delivery.camera, "mail")
        self._notify(
            delivery.camera,
            "mail",
            "Mail's here",
            f"Someone stopped at the letterbox at {_clock(delivery.time)}.",
            direct_url=f"/explore?event_id={delivery.event_id}",
            image=image,
        )

    def _publish_mail_state(self) -> None:
        if self.mail is None:
            return

        self._publish_state(
            f"{self.household.mail.camera}/mail", json.dumps(self.mail_status())
        )

    def mark_mail_collected(self, now: float | None = None) -> bool:
        if self.mail is None:
            return False

        with self._lock:
            self.mail.mark_collected(now if now is not None else time.time())

        self._publish_mail_state()
        return True

    def mail_status(self) -> dict[str, Any]:
        if self.mail is None:
            return {"enabled": False}

        delivery = self.mail.last_delivery
        return {
            "enabled": True,
            "camera": self.household.mail.camera,
            "zone": self.household.mail.zone,
            "state": "delivered" if self.mail.waiting else "empty",
            "last_delivery": delivery.time if delivery else None,
            "event_id": delivery.event_id if delivery else None,
            "collected_at": self.mail.collected_at,
        }

    # ---- bins ------------------------------------------------------------

    def check_bins(self, now: datetime.datetime) -> None:
        if self.bins is None:
            return

        with self._lock:
            reminder = self.bins.check(now)

        if reminder is not None:
            self._send_bin_reminder(reminder)

    def _send_bin_reminder(self, reminder: BinReminder) -> None:
        camera = self.household.bin_night.camera or ""
        names = _join_names(reminder.bins)
        logger.info("Sending bin night reminder for %s", names)
        self._publish_bin_state()
        image = self._save_snapshot(camera, "bins")
        self._notify(
            camera,
            "bin_night",
            "Still need to put the bins out" if reminder.repeat else "Bin night",
            f"{names} {'is' if len(reminder.bins) == 1 else 'are'} collected tomorrow. "
            "Mark them as out in Frigate to stop reminders.",
            direct_url=f"/#{camera}",
            image=image,
        )

    def _publish_bin_state(self) -> None:
        if self.bins is None:
            return

        self._publish_state(
            f"{self.household.bin_night.camera}/bin_night",
            json.dumps(self.bin_status()),
        )

    def mark_bins_out(self) -> datetime.date | None:
        if self.bins is None:
            return None

        with self._lock:
            done = self.bins.mark_done(datetime.datetime.now())

        self._publish_bin_state()
        return done

    def bin_status(self) -> dict[str, Any]:
        if self.bins is None:
            return {"enabled": False}

        now = datetime.datetime.now()
        collection_date, tonight = self.bins.tonight(now)
        upcoming = next_collection(self.household.bin_night, now.date())

        if not tonight:
            state = "none"
        elif self.bins.done_for == collection_date:
            state = "done"
        else:
            state = "due"

        return {
            "enabled": True,
            "camera": self.household.bin_night.camera,
            "state": state,
            "tonight": tonight,
            "next_collection": upcoming[0].isoformat() if upcoming else None,
            "next_bins": upcoming[1] if upcoming else [],
        }

    # ---- status and loop -------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Everything the household API reports."""
        with self._lock:
            tamper = {
                camera: {
                    "reasons": sorted(reason.value for reason in state.active),
                    "has_reference": bool(state.references),
                    "last_check": state.last_check or None,
                    "similarity": state.last_result.similarity
                    if state.last_result
                    else None,
                    "sharpness_ratio": state.last_result.sharpness_ratio
                    if state.last_result
                    else None,
                }
                for camera, state in self.tamper_states.items()
            }

        return {
            "camera_offline": {
                "enabled": self.household.camera_offline.enabled,
                "offline": self.offline.offline_cameras(),
            },
            "tamper": {"enabled": self.household.tamper.enabled, "cameras": tamper},
            "mail": self.mail_status(),
            "bin_night": self.bin_status(),
        }

    def tick(self, now: float) -> None:
        """Run whatever checks are due. The loop calls this every second."""
        in_grace = now - self.started_at < STARTUP_GRACE_S

        if (
            self.household.camera_offline.enabled
            and not in_grace
            and now - self._last_offline_check >= OFFLINE_CHECK_S
        ):
            self._last_offline_check = now
            self.check_offline(now)

        if self.household.tamper.enabled and not in_grace:
            self.check_tamper(now)

        self.check_mail(now)

        if now - self._last_bin_check >= BIN_CHECK_S:
            self._last_bin_check = now
            self.check_bins(datetime.datetime.fromtimestamp(now))

    def run(self) -> None:
        self._publish_mail_state()
        self._publish_bin_state()

        while not self.stop_event.wait(1):
            try:
                self.tick(time.time())
            except Exception:
                logger.exception("Household monitor check failed")

        logger.info("Exiting household monitor")


_TAMPER_MESSAGES = {
    TamperReason.covered: "{name} looks covered or blacked out.",
    TamperReason.moved: "{name} is pointing somewhere new. It may have been moved.",
    TamperReason.blurred: "{name} looks out of focus. The lens may be smeared or fogged.",
}


def _clock(timestamp: float) -> str:
    return datetime.datetime.fromtimestamp(timestamp).strftime("%H:%M")


def _duration_text(seconds: float) -> str:
    minutes = int(seconds // 60)

    if minutes < 1:
        return f"{int(seconds)} seconds"

    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"

    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min"


def _join_names(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)

    return f"{', '.join(names[:-1])} and {names[-1]}"
