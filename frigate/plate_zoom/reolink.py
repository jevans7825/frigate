"""Plate zoom PTZ control through Reolink's own HTTP API.

Some Reolink PTZ cameras, such as the RLC-423, offer ONVIF without its PTZ
service, so the ONVIF controller can't move them. Reolink's HTTP API (the
one its app uses) can still zoom to a position and go to a preset. It can't
pan by a field of view amount, so close-ups zoom in on the frame center.
"""

import logging
import time
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import requests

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

    def __init__(self, client: ReolinkClient, channel: int = 0) -> None:
        self.client = client
        self.channel = channel
        self.zoom_max: int | None = None
        self.preset_ids: dict[str, int] = {}
        self._failed: float | None = None
        self._has_pan_position = True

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
        raise ReolinkError("The Reolink API can't move by a field of view amount")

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

    def mark_stopped(self, camera: str) -> None:
        # nothing shared to tidy: the ONVIF controller never saw this move
        pass
