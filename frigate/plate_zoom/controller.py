"""Thread that zooms PTZ cameras in on stopped cars and reads their plates."""

import asyncio
import logging
import os
import threading
import time
import uuid
from collections.abc import Coroutine
from dataclasses import asdict, dataclass, field
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import cv2
import numpy as np

from frigate.camera import PTZMetrics
from frigate.comms.embeddings_updater import EmbeddingsRequestor
from frigate.comms.event_metadata_updater import (
    EventMetadataPublisher,
    EventMetadataTypeEnum,
)
from frigate.config import FrigateConfig
from frigate.config.plate_zoom import PlateZoomCameraConfig, PlateZoomModeEnum
from frigate.const import CLIPS_DIR, CONFIG_DIR, REPLAY_CAMERA_PREFIX
from frigate.models import PlateZoom
from frigate.plate_zoom import seconds_since_follow, seconds_since_manual_move
from frigate.plate_zoom.capture import crop_share, grab_frames, sharpest, stream_url
from frigate.plate_zoom.planner import (
    RateLimiter,
    StopWatcher,
    ZoomPlan,
    estimated_plate_width,
    plan_zoom,
    relative_zoom,
    shift_crop,
)
from frigate.smart_detection.monitor import SmartFrameSource
from frigate.video_tools.enhance import EnhanceOptions, enhance_frames
from frigate.video_tools.plate_reader import (
    best_plate,
    match_known,
    request_reads,
    vote,
)
from frigate.video_tools.straighten import straighten

logger = logging.getLogger(__name__)

SNAPSHOT_DIR = os.path.join(CLIPS_DIR, "plate_zoom")
# what plate zoom learned about cameras that can't report where they point
CALIBRATION_DIR = os.path.join(CONFIG_DIR, "plate_zoom")

# a frame older than this is stale; objects in it say nothing about now
STALE_FRAME_S = 10
# a live view that asked for follow boxes this recently is still following
FOLLOW_HOLD_S = 15
# the longest a pan, tilt or zoom may take before giving up on waiting
MOVE_TIMEOUT_S = 12
# time between position checks while waiting for the camera to stop
POLL_S = 0.4
# tries at sending the camera home before leaving it to the next loop
RETURN_TRIES = 3
# seconds between deletions of old close-ups
CLEANUP_S = 3600
# times the plate reader is asked again when it is busy with another read
READ_TRIES = 3
# longest side of a close-up picture sent to the reader (see MAX_SEND_SIDE)
CLOSEUP_READ_SIDE = 2048
# the longest to wait for a detect frame newer than the request
FRESH_FRAME_S = 5
# seconds before trying again to set up ONVIF on a camera where it failed,
# so a camera without PTZ over ONVIF doesn't fill the log every second
ONVIF_RETRY_S = 600


@dataclass
class Position:
    pan: float | None
    tilt: float | None
    zoom: float | None
    moving: bool


def _close(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return True

    return abs(a - b) <= max(0.02, 0.01 * max(abs(a), abs(b)))


def same_position(a: Position, b: Position) -> bool:
    """Whether two positions are the same, give or take motor slack."""
    return _close(a.pan, b.pan) and _close(a.tilt, b.tilt) and _close(a.zoom, b.zoom)


class PlateFrameSource(SmartFrameSource):
    """The smart detection frame source, with each object's plate."""

    def get_tracked_objects(self, camera: str) -> list[dict[str, Any]]:
        state = self.processor.get_camera_state(camera)

        if state is None:
            return []

        objects = super().get_tracked_objects(camera)

        with state.current_frame_lock:
            for obj in objects:
                tracked = state.tracked_objects.get(obj["id"])
                plate = (
                    tracked.obj_data.get("recognized_license_plate")
                    if tracked is not None
                    else None
                )
                obj["plate"] = plate[0] if isinstance(plate, (list, tuple)) else plate

        return objects


class PtzDriver:
    """The PTZ moves plate zoom needs, run on the ONVIF controller's loop."""

    def __init__(self, onvif: Any, ptz_metrics: dict[str, PTZMetrics]) -> None:
        self.onvif = onvif
        self.ptz_metrics = ptz_metrics
        # camera to when its last ONVIF setup failed
        self._failed: dict[str, float] = {}

    def _run(self, coroutine: Coroutine[Any, Any, Any], timeout: float = 15) -> Any:
        future = asyncio.run_coroutine_threadsafe(coroutine, self.onvif.loop)
        return future.result(timeout=timeout)

    def ready(self, camera: str) -> bool:
        """Connect to the camera if needed. False if it has no ONVIF."""
        if self.onvif is None or camera not in self.onvif.cams:
            return False

        if self.onvif.cams[camera].get("init"):
            return True

        failed = self._failed.get(camera)

        if failed is not None and time.monotonic() - failed < ONVIF_RETRY_S:
            return False

        ok = False

        try:
            ok = bool(self._run(self.onvif._init_onvif(camera), timeout=30))
        except Exception:
            logger.debug("ONVIF setup for %s raised", camera)

        if ok and self.onvif.cams[camera].get("init"):
            self._failed.pop(camera, None)
            return True

        if failed is None:
            logger.warning(
                "Plate zoom can't control %s over ONVIF, trying again every %s minutes",
                camera,
                ONVIF_RETRY_S // 60,
            )

        self._failed[camera] = time.monotonic()
        return False

    def features(self, camera: str) -> list[str]:
        return list(self.onvif.cams[camera].get("features", []))

    def presets(self, camera: str) -> list[str]:
        return [str(p).lower() for p in self.onvif.cams[camera].get("presets", {})]

    async def _status(self, camera: str) -> Position | None:
        cam = self.onvif.cams[camera]
        status = await cam["ptz"].GetStatus(
            {"ProfileToken": cam["move_request"].ProfileToken}
        )
        position = getattr(status, "Position", None)
        pan_tilt = getattr(position, "PanTilt", None)
        zoom = getattr(position, "Zoom", None)
        move = getattr(status, "MoveStatus", None)
        states = [
            str(getattr(move, part, "") or "").upper() for part in ("PanTilt", "Zoom")
        ]

        return Position(
            pan=getattr(pan_tilt, "x", None),
            tilt=getattr(pan_tilt, "y", None),
            zoom=getattr(zoom, "x", None),
            moving="MOVING" in states,
        )

    def position(self, camera: str) -> Position | None:
        """Where the camera points now, or None if it can't say."""
        try:
            result: Position | None = self._run(self._status(camera), timeout=5)
        except Exception:
            return None

        return result

    def wait_stopped(self, camera: str, stop_event: MpEvent) -> Position | None:
        """Wait until the camera stops moving, and return where it stopped.

        Some cameras never report a move status, so a position that holds
        still for two checks in a row counts as stopped too.
        """
        deadline = time.monotonic() + MOVE_TIMEOUT_S
        previous: Position | None = None
        # give the move time to start before asking whether it's done
        stop_event.wait(POLL_S)

        while time.monotonic() < deadline and not stop_event.is_set():
            current = self.position(camera)

            if current is None:
                # no status at all: fall back to a fixed wait
                stop_event.wait(3)
                return None

            if not current.moving and (
                previous is not None and same_position(previous, current)
            ):
                return current

            previous = current
            stop_event.wait(POLL_S)

        return previous

    def move_relative(self, camera: str, pan: float, tilt: float, zoom: float) -> None:
        self._run(self.onvif._move_relative(camera, pan, tilt, zoom, 1))

    def zoom_absolute(self, camera: str, zoom: float) -> None:
        self._run(self.onvif._zoom_absolute(camera, zoom, 1))

    def goto_preset(self, camera: str, preset: str) -> None:
        self._run(self.onvif._move_to_preset(camera, preset))

    def mark_stopped(self, camera: str) -> None:
        """Leave the shared motor state as if no move had happened."""
        self.onvif.cams[camera]["active"] = False
        metrics = self.ptz_metrics.get(camera)

        if metrics is not None:
            metrics.start_time.value = 0
            metrics.stop_time.value = 0
            metrics.motor_stopped.set()


class _ReadClient:
    """What request_reads expects: something with a requestor."""

    def __init__(self) -> None:
        self.requestor = EmbeddingsRequestor()


# the same skip reason is logged at most this often
SKIP_LOG_S = 300


@dataclass
class CameraState:
    state: str = "idle"
    last_skip: str | None = None
    last_zoom: float | None = None
    home: Position | None = None
    # a camera that didn't make it home is sent again before anything else
    needs_return: bool = False
    zooms: list[float] = field(default_factory=list)
    # when each skip reason was last logged, so two parked cars skipped for
    # different reasons don't log every second
    skips_logged: dict[str, float] = field(default_factory=dict)


def closeup_images(
    frames: list[np.ndarray], crop: tuple[float, float, float, float]
) -> list[np.ndarray]:
    """The pictures to read from a close-up: the car area of each frame
    stacked into one cleaner picture, plus straightened copies.

    Raw crops lose to camera noise and a slanted plate, which the recording
    reads already handle, so the close-up gets the same treatment.
    """
    left, top, right, bottom = crop
    longest = max(
        (right - left) * frames[0].shape[1], (bottom - top) * frames[0].shape[0]
    )
    result = enhance_frames(
        frames,
        EnhanceOptions(
            x=left,
            y=top,
            w=max(right - left, 0.01),
            h=max(bottom - top, 0.01),
            # small cars get upscaled, big ones stay under what the reader takes
            scale=max(1.0, min(2.0, CLOSEUP_READ_SIDE / max(longest, 1.0))),
            stack=len(frames),
            straighten=False,
        ),
    )
    return [result.image] + [straighten(layer) for layer in result.layers]


class PlateZoomController(threading.Thread):
    """Zoom in on stopped cars, take a close-up, read the plate, go home."""

    def __init__(
        self,
        config: FrigateConfig,
        frames: Any,
        onvif: Any,
        ptz_metrics: dict[str, PTZMetrics],
        autotracker: Any,
        stop_event: MpEvent,
        driver: PtzDriver | None = None,
    ) -> None:
        super().__init__(name="plate_zoom", daemon=True)
        self.config = config
        self.settings = config.plate_zoom
        self.frames = frames
        self.driver = driver or PtzDriver(onvif, ptz_metrics)
        # cameras moved with their maker's own API instead of ONVIF
        self.drivers: dict[str, Any] = {}
        self.autotracker = autotracker
        self.stop_event = stop_event
        self._lock = threading.Lock()
        self.watchers: dict[str, StopWatcher] = {}
        self.limiters: dict[str, RateLimiter] = {}
        self.states: dict[str, CameraState] = {}
        self.requests: dict[str, str | None] = {}
        # how the last request of each camera went: ("done", close-up id)
        # or ("skipped", why), for a caller waiting on it
        self.outcomes: dict[str, tuple[str, str | None]] = {}
        # cameras asked to learn their aim again
        self.calibrate_requests: set[str] = set()
        self._reader: _ReadClient | None = None
        self._metadata: EventMetadataPublisher | None = None
        self._last_cleanup = 0.0
        # id of each camera's latest close-up
        self.last_closeup: dict[str, str] = {}

        for camera, camera_settings in self.settings.cameras.items():
            camera_config = config.cameras.get(camera)

            if camera_config is None:
                logger.warning("Plate zoom camera %s is not a camera", camera)
                continue

            if camera_settings.reolink is not None and driver is None:
                from frigate.plate_zoom.reolink import ReolinkClient, ReolinkDriver

                api = camera_settings.reolink
                self.drivers[camera] = ReolinkDriver(
                    ReolinkClient(str(api.host), str(api.user), str(api.password)),
                    api.channel,
                    aim_speed=api.aim_speed,
                    calibration_path=os.path.join(CALIBRATION_DIR, f"{camera}.json"),
                )

            self.watchers[camera] = StopWatcher(camera_config.detect.width or 1)
            self.limiters[camera] = RateLimiter(
                cooldown=camera_settings.cooldown,
                max_per_hour=camera_settings.max_per_hour,
                repeat_seconds=camera_settings.repeat_minutes * 60,
            )
            self.states[camera] = CameraState(
                # a close-up cut short by a restart left the camera zoomed in
                needs_return=os.path.exists(self._marker(camera))
            )

    # ---- helpers ---------------------------------------------------------

    @staticmethod
    def _marker(camera: str) -> str:
        return os.path.join(SNAPSHOT_DIR, f".zoomed-{camera}")

    def _driver(self, camera: str) -> Any:
        return self.drivers.get(camera, self.driver)

    def _settings(self, camera: str) -> PlateZoomCameraConfig:
        return self.settings.cameras[camera]

    def _preset(self, camera: str) -> str:
        preset = self._settings(camera).return_preset
        return (
            preset or self.config.cameras[camera].onvif.autotracking.return_preset
        ).lower()

    def _active_cameras(self) -> list[str]:
        return [
            camera
            for camera in self.states
            if self._settings(camera).enabled
            and not camera.startswith(REPLAY_CAMERA_PREFIX)
            and self.config.cameras[camera].enabled
        ]

    def _skip(self, camera: str, reason: str) -> str:
        state = self.states[camera]

        now = time.monotonic()

        if now - state.skips_logged.get(reason, -SKIP_LOG_S) >= SKIP_LOG_S:
            logger.debug("Plate zoom on %s skipped: %s", camera, reason)
            state.skips_logged[reason] = now

        state.last_skip = reason
        return reason

    def status(self) -> dict[str, Any]:
        """Each camera's plate zoom state, for the API."""
        now = time.time()

        with self._lock:
            return {
                camera: {
                    "state": state.state,
                    "last_skip": state.last_skip,
                    "last_zoom": state.last_zoom,
                    "zooms_last_hour": len([t for t in state.zooms if now - t < 3600]),
                    "needs_return": state.needs_return,
                    "home": asdict(state.home) if state.home else None,
                    "aim": self._aim_status(camera),
                }
                for camera, state in self.states.items()
            }

    def _aim_status(self, camera: str) -> dict[str, Any] | None:
        driver = self._driver(camera)
        return driver.aim_status() if hasattr(driver, "aim_status") else None

    def _wants_aim(self, camera: str) -> bool:
        reolink = self._settings(camera).reolink
        return reolink is not None and reolink.aim

    def request(self, camera: str, object_id: str | None = None) -> str | None:
        """Ask for a close-up now, skipping the stop wait and rate limits.

        Returns why it can't be done, or None once it is queued.
        """
        if camera not in self.states:
            return "not_configured"

        with self._lock:
            self.requests[camera] = object_id
            self.outcomes.pop(camera, None)

        return None

    def outcome(self, camera: str) -> tuple[str, str | None] | None:
        """How the last request went, or None while it is still running."""
        with self._lock:
            return self.outcomes.get(camera)

    def _answer(self, camera: str, status: str, detail: str | None) -> None:
        with self._lock:
            self.outcomes[camera] = (status, detail)

    def request_calibration(self, camera: str) -> str | None:
        """Forget a camera's aim and learn it again as soon as it is free.

        Returns why it can't be done, or None once it is queued.
        """
        if camera not in self.states:
            return "not_configured"

        driver = self._driver(camera)

        if not hasattr(driver, "calibrate"):
            return "not_needed"

        if not self._wants_aim(camera):
            return "aim_off"

        driver.forget_calibration()

        with self._lock:
            self.calibrate_requests.add(camera)

        return None

    # ---- checks ----------------------------------------------------------

    def _candidates(self, camera: str) -> list[dict[str, Any]]:
        settings = self._settings(camera)
        now = time.time()

        if now - self.frames.get_current_frame_time(camera) > STALE_FRAME_S:
            return []

        return [
            obj
            for obj in self.frames.get_tracked_objects(camera)
            if obj.get("label") in settings.labels
            and not obj.get("false_positive")
            and not obj.get("plate")
            and (
                not settings.zones
                or any(z in settings.zones for z in obj.get("current_zones", []))
            )
        ]

    def busy(self, camera: str, objects: list[dict[str, Any]]) -> str | None:
        """Why the camera shouldn't zoom right now, or None if it may."""
        settings = self._settings(camera)
        autotracking = self.config.cameras[camera].onvif.autotracking

        if autotracking.enabled and self.autotracker is not None:
            if self.autotracker.tracked_object.get(camera) is not None:
                return "autotracking"

            if self.autotracker.tracked_object_history.get(camera):
                # autotracking hasn't sent the camera home yet
                return "autotracking"

        if seconds_since_manual_move(camera) < settings.manual_hold:
            return "manual_move"

        if seconds_since_follow(camera) < FOLLOW_HOLD_S:
            return "follow"

        for obj in objects:
            if (
                obj.get("label") in settings.hold_labels
                and not obj.get("stationary")
                and not obj.get("false_positive")
            ):
                return "activity"

        return None

    # ---- the close-up ----------------------------------------------------

    def _pause_autotracking(self, camera: str) -> bool:
        autotracking = self.config.cameras[camera].onvif.autotracking

        if not autotracking.enabled:
            return False

        # the autotracker runs in this process and reads this flag before
        # each move, so it stays put while the close-up is taken
        autotracking.enabled = False
        return True

    def _resume_autotracking(self, camera: str, paused: bool) -> None:
        if paused:
            self.config.cameras[camera].onvif.autotracking.enabled = True

    def _write_marker(self, camera: str) -> None:
        os.makedirs(SNAPSHOT_DIR, exist_ok=True)

        try:
            with open(self._marker(camera), "w") as f:
                f.write(str(time.time()))
        except OSError:
            logger.debug("Could not write the plate zoom marker for %s", camera)

    def _clear_marker(self, camera: str) -> None:
        try:
            os.remove(self._marker(camera))
        except FileNotFoundError:
            pass
        except OSError:
            logger.debug("Could not remove the plate zoom marker for %s", camera)

    def return_home(self, camera: str) -> bool:
        """Send the camera to its home preset and check that it got there.

        The first return teaches the controller where home is. A later return
        that ends somewhere else is retried. If two tries end at the same new
        place, the preset itself was moved, so that becomes home.
        """
        state = self.states[camera]
        preset = self._preset(camera)
        last: Position | None = None

        for attempt in range(RETURN_TRIES):
            try:
                self._driver(camera).goto_preset(camera, preset)
            except Exception:
                logger.warning("Plate zoom could not send %s home", camera)
                continue

            where = self._driver(camera).wait_stopped(camera, self.stop_event)

            if where is None:
                # the camera can't say where it is, so trust the preset
                state.needs_return = False
                break

            if state.home is None or same_position(state.home, where):
                state.home = where
                state.needs_return = False
                break

            if last is not None and same_position(last, where):
                logger.info("Plate zoom: %s home preset has moved", camera)
                state.home = where
                state.needs_return = False
                break

            logger.debug(
                "Plate zoom: %s stopped away from home on try %s", camera, attempt + 1
            )
            last = where
        else:
            state.needs_return = True

        self._driver(camera).mark_stopped(camera)

        if state.needs_return:
            logger.error("Plate zoom could not return %s to its home preset", camera)
        else:
            self._clear_marker(camera)

        return not state.needs_return

    def _choose_mode(
        self, camera: str, features: list[str]
    ) -> tuple[PlateZoomModeEnum, bool] | None:
        """The zoom mode to use and whether the car can be centered."""
        can_center = "pt-r-fov" in features
        mode = self._settings(camera).zoom_mode

        if mode == PlateZoomModeEnum.relative and not (
            can_center and "zoom-r" in features
        ):
            mode = PlateZoomModeEnum.absolute

        if mode == PlateZoomModeEnum.absolute and "zoom-a" not in features:
            if can_center and "zoom-r" in features:
                mode = PlateZoomModeEnum.relative
            else:
                return None

        return mode, can_center

    def _fresh_frame(self, camera: str) -> np.ndarray | None:
        """The next detect frame taken after this call, or None."""
        asked = time.time()
        deadline = time.monotonic() + FRESH_FRAME_S

        while time.monotonic() < deadline and not self.stop_event.is_set():
            if self.frames.get_current_frame_time(camera) > asked:
                frame: np.ndarray | None = self.frames.get_current_frame(camera)
                return frame

            self.stop_event.wait(0.1)

        return None

    def calibrate(self, camera: str) -> bool:
        """Learn how the camera's timed moves shift the picture, then go home."""
        state = self.states[camera]

        with self._lock:
            state.state = "calibrating"
            self.calibrate_requests.discard(camera)

        paused = self._pause_autotracking(camera)
        self._write_marker(camera)
        learned = False

        try:
            learned = self._driver(camera).calibrate(
                camera,
                self._preset(camera),
                lambda: self._fresh_frame(camera),
                self.stop_event,
            )
        except Exception:
            logger.exception("Plate zoom calibration failed on %s", camera)
        finally:
            with self._lock:
                state.state = "returning"

            self.return_home(camera)
            self._resume_autotracking(camera, paused)

            with self._lock:
                state.state = "idle"

        return learned

    def zoom_on(self, camera: str, obj: dict[str, Any]) -> str | None:
        """Take a close-up of one object. Returns why not, or None when done."""
        camera_config = self.config.cameras[camera]
        settings = self._settings(camera)
        width = camera_config.detect.width or 1
        height = camera_config.detect.height or 1
        box = tuple(int(v) for v in obj["box"])

        if not self._driver(camera).ready(camera):
            return self._skip(camera, "no_onvif")

        driver = self._driver(camera)

        if hasattr(driver, "needs_calibration") and driver.needs_calibration(
            camera, self._wants_aim(camera)
        ):
            if self._preset(camera) not in driver.presets(camera):
                return self._skip(camera, "no_preset")

            # the car is likely still there once this is done, and the next
            # look zooms in on it with the aim learned here
            self.calibrate(camera)
            return self._skip(camera, "calibrating")

        chosen = self._choose_mode(camera, self._driver(camera).features(camera))

        if chosen is None:
            return self._skip(camera, "no_zoom")

        mode, can_center = chosen
        aim: bool | tuple[bool, bool] = can_center

        if can_center and hasattr(driver, "aim_axes"):
            # a self-calibrated camera may have learned only one direction
            aim = driver.aim_axes(camera)

        plan = plan_zoom(box, width, height, settings, aim)  # type: ignore[arg-type]

        if isinstance(plan, str):
            return self._skip(camera, plan)

        if self._preset(camera) not in self._driver(camera).presets(camera):
            return self._skip(camera, "no_preset")

        state = self.states[camera]
        start = self._driver(camera).position(camera)

        if start is not None:
            if start.moving:
                return self._skip(camera, "camera_moving")

            if state.home is not None and not same_position(state.home, start):
                # someone else has the camera pointed elsewhere
                return self._skip(camera, "not_home")

        now = time.time()
        self.limiters[camera].record(now, obj["id"], box)  # type: ignore[arg-type]

        with self._lock:
            state.state = "zooming"
            state.last_skip = None
            state.skips_logged.clear()
            state.last_zoom = now
            state.zooms = [t for t in state.zooms if now - t < 3600] + [now]

        logger.debug(
            "Plate zoom on %s: %s at %.1fx, pan %s tilt %s",
            camera,
            obj["id"],
            plan.magnification,
            plan.pan,
            plan.tilt,
        )

        paused = self._pause_autotracking(camera)
        self._write_marker(camera)
        frames: list[np.ndarray] = []

        try:
            frames = self._take_closeup(camera, mode, plan)
        except Exception:
            logger.exception("Plate zoom close-up failed on %s", camera)
        finally:
            with self._lock:
                state.state = "returning"

            self.return_home(camera)
            self._resume_autotracking(camera, paused)

            with self._lock:
                state.state = "idle"

        row_id = self._finish(camera, obj, box, plan, frames, now)  # type: ignore[arg-type]
        self.last_closeup[camera] = row_id
        return None

    def _take_closeup(
        self, camera: str, mode: PlateZoomModeEnum, plan: ZoomPlan
    ) -> list[np.ndarray]:
        settings = self._settings(camera)
        driver = self._driver(camera)

        if plan.centers and hasattr(driver, "aim_at"):
            # aim in checked steps, for cameras whose moves are only timed
            target = (0.5 + plan.pan / 2, 0.5 - plan.tilt / 2)
            where = driver.aim_at(
                camera, target, lambda: self._fresh_frame(camera), self.stop_event
            )

            if where is None:
                self._skip(camera, "aim_lost")
                return []

            plan.crop = shift_crop(plan.crop, where, plan.magnification)
        elif plan.centers:
            driver.move_relative(camera, plan.pan, plan.tilt, relative_zoom(plan, mode))
            driver.wait_stopped(camera, self.stop_event)

        if mode == PlateZoomModeEnum.absolute:
            self._driver(camera).zoom_absolute(camera, plan.zoom)
            self._driver(camera).wait_stopped(camera, self.stop_event)

        self.stop_event.wait(settings.settle_seconds)

        if self.stop_event.is_set():
            return []

        url = stream_url(self.config, self.config.cameras[camera], settings.stream)
        frames = grab_frames(
            self.config.cameras[camera].ffmpeg.ffmpeg_path, url, settings.frames
        )

        if not frames:
            # the detect stream is smaller, but better than nothing
            frame = self.frames.get_current_frame(camera)

            if frame is not None:
                frames = [frame]

        return frames

    # ---- after the close-up ----------------------------------------------

    def _read(self, camera: str, crops: list[np.ndarray]) -> list[Any] | None:
        if not self.settings.read_plate or not self.config.lpr.enabled:
            return None

        if self._reader is None:
            self._reader = _ReadClient()

        for _ in range(READ_TRIES):
            reads = request_reads(self._reader, camera, crops)

            if reads is not None:
                return match_known(
                    vote(reads),
                    self.config.lpr.known_plates,
                    max(self.config.lpr.match_distance, 1),
                )

            self.stop_event.wait(1)

        return None

    def _set_plate(self, event_id: str, plate: str, confidence: float) -> None:
        if self._metadata is None:
            self._metadata = EventMetadataPublisher()

        self._metadata.publish(
            (event_id, "recognized_license_plate", plate, confidence),
            EventMetadataTypeEnum.attribute.value,
        )

    def _finish(
        self,
        camera: str,
        obj: dict[str, Any],
        box: tuple[int, int, int, int],
        plan: ZoomPlan,
        frames: list[np.ndarray],
        when: float,
    ) -> str:
        """Read and store a close-up. Returns its id."""
        row_id = f"{when:.3f}-{uuid.uuid4().hex[:8]}"
        width = self.config.cameras[camera].detect.width or 1

        hold = self._settings(camera).no_plate_minutes

        if not frames:
            self._store(row_id, camera, obj, when, "failed", plan, 0, "", None)

            if hold > 0:
                # a car the aim keeps losing isn't worth moving for again soon
                self.limiters[camera].hold(box, when + hold * 60)

            return row_id

        best = sharpest(frames, plan.crop)
        crops = [crop_share(frame, plan.crop) for frame in frames]
        candidates = self._read(camera, closeup_images(frames, plan.crop))
        folder = os.path.join(SNAPSHOT_DIR, camera)
        os.makedirs(folder, exist_ok=True)
        snapshot = os.path.join(folder, f"{row_id}.jpg")
        cv2.imwrite(snapshot, frames[best], [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        cv2.imwrite(
            os.path.join(folder, f"{row_id}-car.jpg"),
            crops[best],
            [int(cv2.IMWRITE_JPEG_QUALITY), 95],
        )
        plate_width = estimated_plate_width(
            box, width, plan.magnification, frames[best].shape[1]
        )

        if candidates is None:
            status = "not_read"
        elif candidates:
            status = "read"
        else:
            status = "no_plate"

        self._store(
            row_id,
            camera,
            obj,
            when,
            status,
            plan,
            plate_width,
            snapshot,
            candidates,
        )

        if status == "no_plate" and hold > 0:
            self.limiters[camera].hold(box, when + hold * 60)

        lpr = self.config.lpr
        plate = (
            best_plate(
                candidates,
                self.settings.min_confidence,
                lpr.min_plate_length,
                lpr.format,
            )
            if candidates
            else None
        )

        if plate is not None:
            # the camera's date overlay is often the clearest text in view
            self._set_plate(obj["id"], plate.text, plate.confidence)

        return row_id

    def _store(
        self,
        row_id: str,
        camera: str,
        obj: dict[str, Any],
        when: float,
        status: str,
        plan: ZoomPlan,
        plate_width: int,
        snapshot: str,
        candidates: list[Any] | None,
    ) -> None:
        top = candidates[0] if candidates else None

        try:
            PlateZoom.insert(
                id=row_id,
                camera=camera,
                event_id=obj["id"],
                label=obj.get("label") or "",
                time=when,
                status=status,
                plate=top.text if top else None,
                confidence=top.confidence if top else 0,
                candidates=[asdict(c) for c in candidates or []],
                zoom=plan.magnification,
                plate_width=plate_width,
                snapshot=snapshot,
            ).execute()
        except Exception:
            logger.exception("Failed to store a plate zoom close-up")

    def cleanup(self, now: float) -> None:
        """Delete close-ups older than the keep time."""
        cutoff = now - self.settings.keep_days * 86400

        try:
            old = list(
                PlateZoom.select(PlateZoom.id, PlateZoom.snapshot).where(
                    PlateZoom.time < cutoff
                )
            )
        except Exception:
            logger.exception("Failed to look up old plate zoom close-ups")
            return

        for row in old:
            if row.snapshot:
                for path in (row.snapshot, row.snapshot.replace(".jpg", "-car.jpg")):
                    try:
                        os.remove(path)
                    except OSError:
                        pass

        if old:
            PlateZoom.delete().where(PlateZoom.time < cutoff).execute()

    # ---- loop ------------------------------------------------------------

    def check_camera(self, camera: str, now: float) -> None:
        """One look at a camera: zoom in on a stopped car if the time is right."""
        state = self.states[camera]

        if state.needs_return:
            if self._driver(camera).ready(camera) and self._preset(
                camera
            ) in self._driver(camera).presets(camera):
                self.return_home(camera)

            return

        with self._lock:
            calibrate = camera in self.calibrate_requests

        if calibrate:
            if self.busy(camera, self.frames.get_tracked_objects(camera)) is None:
                driver = self._driver(camera)

                if driver.ready(camera) and self._preset(camera) in driver.presets(
                    camera
                ):
                    self.calibrate(camera)
                else:
                    with self._lock:
                        self.calibrate_requests.discard(camera)

                    self._skip(camera, "no_preset")

            return

        with self._lock:
            requested = camera in self.requests
            wanted_id = self.requests.pop(camera, None)

        objects = self.frames.get_tracked_objects(camera)
        candidates = self._candidates(camera)
        stopped = self.watchers[camera].update(
            candidates, now, self._settings(camera).stopped_seconds
        )

        if requested:
            # a test from the UI: any car will do, stopped or not
            pool = [o for o in candidates if wanted_id in (None, o["id"])]

            if not pool:
                self._answer(camera, "skipped", self._skip(camera, "no_car"))
                return

            stopped = pool
        elif not stopped:
            return

        reason = self.busy(camera, objects)

        if reason is not None:
            self._skip(camera, reason)

            if requested:
                self._answer(camera, "skipped", reason)

            return

        # biggest first: it is the closest, so its plate is the likeliest read
        stopped.sort(key=lambda o: o["box"][2] - o["box"][0], reverse=True)

        for obj in stopped:
            if not requested:
                blocked = self.limiters[camera].blocked(
                    now,
                    obj["id"],
                    tuple(obj["box"]),
                )

                if blocked is not None:
                    self._skip(camera, blocked)
                    continue

            reason = self.zoom_on(camera, obj)

            if requested:
                if reason is None:
                    self._answer(camera, "done", self.last_closeup.get(camera))
                else:
                    self._answer(camera, "skipped", reason)

                return

            if reason is None:
                # one close-up per look, so the camera is home in between
                return

    def run(self) -> None:
        if not self.settings.enabled:
            return

        while not self.stop_event.wait(1):
            now = time.time()

            for camera in self._active_cameras():
                try:
                    self.check_camera(camera, now)
                except Exception:
                    logger.exception("Plate zoom check failed on %s", camera)

            if now - self._last_cleanup > CLEANUP_S:
                self._last_cleanup = now
                self.cleanup(now)

        for camera, state in self.states.items():
            if state.state != "idle":
                self.return_home(camera)

        if self._metadata is not None:
            self._metadata.stop()

        if self._reader is not None:
            self._reader.requestor.stop()
