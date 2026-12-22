"""Plate zoom PTZ control through Reolink's own HTTP API.

Some Reolink PTZ cameras, such as the RLC-423, offer ONVIF without its PTZ
service, so the ONVIF controller can't move them. Reolink's HTTP API (the
one its app uses) can still zoom to a position and go to a preset. It can
only pan and tilt by "move this way until told to stop", and older firmware
can't say where the camera points, so aiming works from timed moves that
plate zoom calibrates itself (see aim.py).
"""

import logging
import math
import os
import time
from collections.abc import Callable
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import numpy as np
import requests

from frigate.plate_zoom.aim import (
    MAX_MOVE_S,
    AxisRate,
    Calibration,
    corrected_gains,
    fit_rate,
    limit_moves,
    load_calibration,
    measure_shift,
    plan_moves,
    save_calibration,
    scaled,
    track_point,
)
from frigate.plate_zoom.controller import (
    MOVE_TIMEOUT_S,
    ONVIF_RETRY_S,
    POLL_S,
    Position,
    same_position,
)

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_S = 5
# preset moves run at the fastest speed the API takes
PRESET_SPEED = 64
# a preset move can't be watched on cameras that don't report where they
# point, so it is given this long to finish
PRESET_WAIT_S = 4.0
# time for the picture to settle after a timed move stops
SETTLE_S = 2.0
# calibration: the first timed move, and the shifts worth fitting
FIRST_MOVE_S = 0.4
SHORTEST_MOVE_S = 0.08
MIN_SAMPLE_SHIFT = 0.03
MAX_SAMPLE_SHIFT = 0.3
SAMPLE_TRIES = 6
# a checked aim: steps at most, how close to the middle is close enough, and
# the most a step may shift the picture so the frames still match
AIM_STEPS = 5
AIM_CLOSE = 0.06
AIM_STEP_SHIFT = 0.2
# a step that leaves the car further off than this has gone the wrong way
AIM_WORSE = 0.03


class ReolinkError(Exception):
    """The camera refused a command or couldn't be reached."""


class ReolinkClient:
    """One camera's HTTP API."""

    def __init__(self, host: str, user: str, password: str) -> None:
        self.url = f"http://{host}/api.cgi"
        self.user = user
        self.password = password
        self.session = requests.Session()

    def call(self, cmd: str, param: dict[str, Any], action: int = 0) -> dict[str, Any]:
        """Send one command and return its value."""
        try:
            response = self.session.post(
                self.url,
                params={"cmd": cmd, "user": self.user, "password": self.password},
                json=[{"cmd": cmd, "action": action, "param": param}],
                timeout=REQUEST_TIMEOUT_S,
            )
            body = response.json()
        except (requests.RequestException, ValueError) as err:
            # the error text can hold the address with the password
            raise ReolinkError(f"{cmd} failed: {type(err).__name__}") from None

        if not isinstance(body, list) or not body or body[0].get("code") != 0:
            detail = body[0].get("error", {}) if isinstance(body, list) and body else {}
            raise ReolinkError(f"{cmd} refused: {detail}")

        value: dict[str, Any] = body[0].get("value") or {}
        return value


class ReolinkDriver:
    """The PTZ moves plate zoom needs, for one Reolink camera.

    Has the same methods as PtzDriver, so the controller can use either.
    """

    def __init__(
        self,
        client: ReolinkClient,
        channel: int = 0,
        aim_speed: int = 8,
        calibration_path: str | None = None,
    ) -> None:
        self.client = client
        self.channel = channel
        self.aim_speed = aim_speed
        self.calibration_path = calibration_path
        self.calibration: Calibration | None = (
            load_calibration(calibration_path) if calibration_path else None
        )
        self.zoom_max: int | None = None
        self.preset_ids: dict[str, int] = {}
        self._failed: float | None = None
        self._calibration_failed: float | None = None
        self._has_pan_position = True
        # a move whose end can't be seen is waited out until this time
        self._busy_until = 0.0

    def _zoom_range(self) -> int:
        value = self.client.call("GetZoomFocus", {"channel": self.channel}, action=1)
        limits = value.get("range", {}).get("ZoomFocus", {}).get("zoom", {})
        top = int(limits.get("pos", {}).get("max", 0) or limits.get("max", 0) or 0)
        # the RLC-423 reports positions 0 to 32 when the range isn't given
        return top if top > 0 else 32

    def ready(self, camera: str) -> bool:
        if self.zoom_max is not None:
            return True

        if self._failed is not None and time.monotonic() - self._failed < ONVIF_RETRY_S:
            return False

        try:
            self.zoom_max = self._zoom_range()
            self._load_presets()
        except ReolinkError as err:
            if self._failed is None:
                logger.warning(
                    "Plate zoom can't reach %s over the Reolink API: %s", camera, err
                )

            self._failed = time.monotonic()
            self.zoom_max = None
            return False

        self._failed = None
        return True

    def _load_presets(self) -> None:
        value = self.client.call("GetPtzPreset", {"channel": self.channel})
        self.preset_ids = {
            str(p.get("name", "")).lower(): int(p["id"])
            for p in value.get("PtzPreset", [])
            if p.get("enable") and p.get("name") and "id" in p
        }

    def features(self, camera: str) -> list[str]:
        if self.calibration is not None:
            return ["pt-r-fov", "zoom", "zoom-a"]

        return ["zoom", "zoom-a"]

    def presets(self, camera: str) -> list[str]:
        return list(self.preset_ids)

    def position(self, camera: str) -> Position | None:
        try:
            value = self.client.call("GetZoomFocus", {"channel": self.channel})
        except ReolinkError:
            return None

        zoom = value.get("ZoomFocus", {}).get("zoom", {}).get("pos")
        pan = tilt = None

        if self._has_pan_position:
            # newer firmware reports where the camera points; older doesn't
            try:
                where = self.client.call("GetPtzCurPos", {"channel": self.channel})
                current = where.get("PtzCurPos", {})
                pan = current.get("Ppos")
                tilt = current.get("Tpos")
            except ReolinkError:
                self._has_pan_position = False

        return Position(
            pan=float(pan) if pan is not None else None,
            tilt=float(tilt) if tilt is not None else None,
            zoom=float(zoom) / (self.zoom_max or 32) if zoom is not None else None,
            moving=False,
        )

    def wait_stopped(self, camera: str, stop_event: MpEvent) -> Position | None:
        """Wait until two position checks in a row agree."""
        unseen = self._busy_until - time.monotonic()

        if unseen > 0:
            stop_event.wait(unseen)

        deadline = time.monotonic() + MOVE_TIMEOUT_S
        previous: Position | None = None
        stop_event.wait(POLL_S * 2)

        while time.monotonic() < deadline and not stop_event.is_set():
            current = self.position(camera)

            if current is None:
                stop_event.wait(3)
                return None

            if previous is not None and same_position(previous, current):
                return current

            previous = current
            stop_event.wait(POLL_S * 2)

        return previous

    def move_relative(self, camera: str, pan: float, tilt: float, zoom: float) -> None:
        """Aim by field of view, using timed moves from the calibration.

        Zoom isn't sent with the move: the features never offer zoom-r.
        """
        if self.calibration is None:
            raise ReolinkError("Aiming needs a calibration first")

        # pan and tilt use the ONVIF field of view space, -1 to 1 across the
        # frame, so the picture has to shift the other way by half as much
        moves = plan_moves(self.calibration, (-pan / 2, tilt / 2))

        for op, seconds in moves:
            self._timed_move(op, seconds, self.calibration.speed)

        if moves:
            self._busy_until = time.monotonic() + 1.0

    def aim_at(
        self,
        camera: str,
        point: tuple[float, float],
        grab: Callable[[], np.ndarray | None],
        stop_event: MpEvent,
    ) -> tuple[float, float] | None:
        """Bring a point of the picture to the middle in checked steps.

        Each step is a short timed move. The point is then found again in the
        new picture by matching features, so a camera that moves faster or
        slower than it did while calibrating still ends up on target.

        Args:
            camera: Camera name, for logs
            point: Where the car is now, as shares of the frame
            grab: Returns a fresh frame from the camera, or None
            stop_event: Cuts the aim short

        Returns:
            Where the car ended up, or None if it was lost
        """
        calibration = self.calibration

        if calibration is None:
            raise ReolinkError("Aiming needs a calibration first")

        can_pan, can_tilt = self.aim_axes(camera)
        frame = grab()

        if frame is None:
            return None

        # how much faster or slower than learned each axis moves here
        gains = (1.0, 1.0)

        for step in range(AIM_STEPS):
            off_x = point[0] - 0.5 if can_pan else 0.0
            off_y = point[1] - 0.5 if can_tilt else 0.0

            if abs(off_x) <= AIM_CLOSE and abs(off_y) <= AIM_CLOSE:
                break

            here = scaled(calibration, gains)
            moves = limit_moves(
                here, plan_moves(here, (-off_x, -off_y)), AIM_STEP_SHIFT
            )

            if not moves:
                break

            for op, seconds in moves:
                self._timed_move(op, seconds, calibration.speed)

            stop_event.wait(SETTLE_S)
            after = grab() if not stop_event.is_set() else None

            if after is None:
                return None

            moved = track_point(frame, after, point)

            if moved is None:
                logger.debug("Plate zoom lost the car on %s at step %s", camera, step)
                return None

            before = math.hypot(off_x, off_y)
            gains = corrected_gains(
                calibration,
                gains,
                moves,
                (moved[0] - point[0], moved[1] - point[1]),
            )
            point, frame = moved, after
            now = math.hypot(
                point[0] - 0.5 if can_pan else 0.0,
                point[1] - 0.5 if can_tilt else 0.0,
            )
            logger.debug(
                "Plate zoom aim on %s, step %s: %s, car now at (%.3f, %.3f), "
                "speed x%.2f pan x%.2f tilt",
                camera,
                step,
                moves,
                point[0],
                point[1],
                gains[0],
                gains[1],
            )

            if now > before + AIM_WORSE:
                logger.debug("Plate zoom aim on %s went the wrong way", camera)
                return None

        if not (0.05 < point[0] < 0.95 and 0.05 < point[1] < 0.95):
            return None

        return point

    def _command(self, op: str, speed: int | None = None) -> None:
        param: dict[str, Any] = {"channel": self.channel, "op": op}

        if speed is not None:
            param["speed"] = speed

        self.client.call("PtzCtrl", param)

    def _timed_move(self, op: str, seconds: float, speed: int) -> None:
        """Move one way for a set time.

        Waits with time.sleep, not the stop event, so a shutdown can't leave
        the camera moving.
        """
        self._command(op, speed)

        try:
            time.sleep(min(seconds, MAX_MOVE_S))
        finally:
            for _ in range(3):
                try:
                    self._command("Stop")
                    break
                except ReolinkError:
                    logger.warning("Plate zoom could not stop the camera, trying again")

    # ---- calibration -----------------------------------------------------

    def needs_calibration(self, camera: str, aim: bool = True) -> bool:
        """Whether aiming is wanted but not yet learned."""
        if not aim or self.calibration is not None:
            return False

        if (
            self._calibration_failed is not None
            and time.monotonic() - self._calibration_failed < ONVIF_RETRY_S
        ):
            return False

        return True

    def forget_calibration(self) -> None:
        """Drop the calibration, so the next close-up learns it again."""
        self.calibration = None
        self._calibration_failed = None

        if self.calibration_path:
            try:
                os.remove(self.calibration_path)
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning("Plate zoom could not remove the old calibration")

    def aim_axes(self, camera: str) -> tuple[bool, bool]:
        """Whether the camera can aim (pan, tilt), from what it learned."""
        calibration = self.calibration
        return (
            calibration is not None and calibration.pan is not None,
            calibration is not None and calibration.tilt is not None,
        )

    def aim_status(self) -> dict[str, Any]:
        calibration = self.calibration
        return {
            "calibrated": calibration is not None,
            "pan": list(calibration.pan.rate)
            if calibration and calibration.pan
            else None,
            "tilt": list(calibration.tilt.rate)
            if calibration and calibration.tilt
            else None,
        }

    def calibrate(
        self,
        camera: str,
        preset: str,
        grab: Callable[[], np.ndarray | None],
        stop_event: MpEvent,
    ) -> bool:
        """Learn how far timed moves shift the picture.

        Each sample starts from the home preset: grab a frame, move one way
        for a moment, stop, grab another and measure the shift. The camera is
        left away from home; the caller sends it back.

        Args:
            camera: Camera name, for logs
            preset: The home preset name
            grab: Returns a fresh frame from the camera, or None
            stop_event: Cuts the calibration short

        Returns:
            Whether at least one direction was learned
        """
        logger.info("Plate zoom is learning how %s moves", camera)
        pan = self._calibrate_axis(camera, preset, ("Left", "Right"), grab, stop_event)
        tilt = self._calibrate_axis(camera, preset, ("Up", "Down"), grab, stop_event)

        if pan is None and tilt is None:
            if not stop_event.is_set():
                logger.warning(
                    "Plate zoom could not learn how %s moves, so it zooms without aiming",
                    camera,
                )
                self._calibration_failed = time.monotonic()

            return False

        self.calibration = Calibration(pan=pan, tilt=tilt, speed=self.aim_speed)
        self._calibration_failed = None
        logger.info(
            "Plate zoom learned how %s moves: pan %s, tilt %s",
            camera,
            pan.rate if pan else None,
            tilt.rate if tilt else None,
        )

        if self.calibration_path:
            try:
                save_calibration(self.calibration_path, self.calibration)
            except OSError:
                logger.warning(
                    "Plate zoom could not save the calibration for %s", camera
                )

        return True

    def _calibrate_axis(
        self,
        camera: str,
        preset: str,
        ops: tuple[str, str],
        grab: Callable[[], np.ndarray | None],
        stop_event: MpEvent,
    ) -> AxisRate | None:
        """Learn one axis, trying the other way if the first is at its limit.

        The rate is kept as if measured the first way, so the second way's
        rate is flipped.
        """
        for op, sign in ((ops[0], 1.0), (ops[1], -1.0)):
            samples = self._samples(camera, preset, op, grab, stop_event)
            rate = fit_rate(samples) if samples else None

            if rate is not None:
                return AxisRate(
                    rate=(sign * rate.rate[0], sign * rate.rate[1]), lag=rate.lag
                )

            if stop_event.is_set():
                return None

            logger.debug("Plate zoom: %s didn't measure moving %s", camera, op)

        return None

    def _samples(
        self,
        camera: str,
        preset: str,
        op: str,
        grab: Callable[[], np.ndarray | None],
        stop_event: MpEvent,
    ) -> list[tuple[float, tuple[float, float]]] | None:
        """Two (seconds, shift) samples of one direction, or None.

        The move time is adjusted until the shift is big enough to measure
        but small enough that the frames still overlap.
        """
        seconds = FIRST_MOVE_S
        first: tuple[float, tuple[float, float]] | None = None

        for _ in range(SAMPLE_TRIES):
            if stop_event.is_set():
                return None

            shift = self._sample(camera, preset, op, seconds, grab, stop_event)

            if shift is None or math.hypot(*shift) > MAX_SAMPLE_SHIFT:
                # moved too far to line up the frames, or the frame was bad
                seconds /= 2
            elif math.hypot(*shift) < MIN_SAMPLE_SHIFT:
                if seconds >= MAX_MOVE_S:
                    # this way doesn't move the picture, probably at a limit
                    return None

                seconds = min(seconds * 2.5, MAX_MOVE_S)
            else:
                first = (seconds, shift)
                break

            if seconds < SHORTEST_MOVE_S:
                return None

        if first is None:
            return None

        # the second sample twice or half as long, whichever stays measurable
        size = math.hypot(*first[1])
        if size * 2 < MAX_SAMPLE_SHIFT and first[0] * 2 <= MAX_MOVE_S:
            second_s = first[0] * 2
        else:
            second_s = first[0] / 2

        shift = self._sample(camera, preset, op, second_s, grab, stop_event)

        if shift is None:
            return None

        return sorted([first, (second_s, shift)])

    def _sample(
        self,
        camera: str,
        preset: str,
        op: str,
        seconds: float,
        grab: Callable[[], np.ndarray | None],
        stop_event: MpEvent,
    ) -> tuple[float, float] | None:
        """Measure the shift from one timed move away from home."""
        try:
            self.goto_preset(camera, preset)
        except ReolinkError:
            logger.debug("Plate zoom could not send %s home to calibrate", camera)
            return None

        stop_event.wait(PRESET_WAIT_S)
        before = grab()

        if before is None or stop_event.is_set():
            return None

        try:
            self._timed_move(op, seconds, self.aim_speed)
        except ReolinkError:
            logger.debug("Plate zoom could not move %s %s", camera, op)
            return None

        stop_event.wait(SETTLE_S)
        after = grab()

        if after is None:
            return None

        shift = measure_shift(before, after)
        logger.debug(
            "Plate zoom: %s moved %s for %.2fs, picture shifted %s",
            camera,
            op,
            seconds,
            shift,
        )
        return shift

    def zoom_absolute(self, camera: str, zoom: float) -> None:
        position = round(min(max(zoom, 0.0), 1.0) * (self.zoom_max or 32))
        self.client.call(
            "StartZoomFocus",
            {"ZoomFocus": {"channel": self.channel, "op": "ZoomPos", "pos": position}},
        )

    def goto_preset(self, camera: str, preset: str) -> None:
        preset_id = self.preset_ids.get(preset.lower())

        if preset_id is None:
            raise ReolinkError(f"No preset named {preset}")

        self.client.call(
            "PtzCtrl",
            {
                "channel": self.channel,
                "op": "ToPos",
                "id": preset_id,
                "speed": PRESET_SPEED,
            },
        )
        self._busy_until = time.monotonic() + PRESET_WAIT_S

    def mark_stopped(self, camera: str) -> None:
        # nothing shared to tidy: the ONVIF controller never saw this move
        pass
