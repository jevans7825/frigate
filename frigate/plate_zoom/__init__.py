"""Plate zoom: PTZ close-ups of stopped cars, so their plates can be read.

The controller runs as a thread in the main process, next to the ONVIF
controller and the autotracker. The API and the PTZ command handler run in
the same process, so they reach it through the module level functions below.
"""

import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from frigate.plate_zoom.controller import PlateZoomController

_controller: "PlateZoomController | None" = None
_lock = threading.Lock()
# camera to the last time someone moved it by hand
_manual_moves: dict[str, float] = {}
# camera to the last time a live view following an object asked for boxes
_follows: dict[str, float] = {}


def set_controller(controller: "PlateZoomController | None") -> None:
    """Register the running controller so the API can reach it."""
    global _controller
    _controller = controller


def get_controller() -> "PlateZoomController | None":
    """The running controller, or None before startup or in tests."""
    return _controller


def note_manual_move(camera: str) -> None:
    """Record that someone moved a camera by hand, so plate zoom waits."""
    with _lock:
        _manual_moves[camera] = time.monotonic()


def note_follow(camera: str) -> None:
    """Record that a live view is following an object on a camera."""
    with _lock:
        _follows[camera] = time.monotonic()


def seconds_since_manual_move(camera: str) -> float:
    with _lock:
        moved = _manual_moves.get(camera)

    return float("inf") if moved is None else time.monotonic() - moved


def seconds_since_follow(camera: str) -> float:
    with _lock:
        followed = _follows.get(camera)

    return float("inf") if followed is None else time.monotonic() - followed
