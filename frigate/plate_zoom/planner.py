"""Deciding when and how far to zoom in on a stopped car.

Everything here is plain math on boxes and times, so it can be tested without
a camera.
"""

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from frigate.config.plate_zoom import PlateZoomCameraConfig, PlateZoomModeEnum
from frigate.smart_detection.left_behind import box_iou

# a plate is about a quarter as wide as the car seen from the front or back
PLATE_SHARE_OF_CAR = 0.25
# room left around the expected car when cutting it out of the close-up,
# since pan and tilt are never exact
CROP_MARGIN = 1.6
# the car's center may drift this share of its own width while it is
# "stopped", which covers box jitter from frame to frame
STILL_SHARE = 0.25
# and always at least this share of the frame width
STILL_FRAME_SHARE = 0.01
# a car must be at least this share of the frame wide to be worth zooming;
# smaller ones are too far away for the plate to come out even zoomed in
MIN_WIDTH_SHARE = 0.015
# boxes that overlap this much are the same parking spot
SAME_SPOT_IOU = 0.5
# or whose centers are closer than this share of the bigger box's longer
# side: small far-off boxes jitter too much between tracks to overlap well
SAME_SPOT_CENTER = 0.75


Box = tuple[int, int, int, int]


def _center(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


@dataclass
class _Still:
    box: Box
    since: float


class StopWatcher:
    """Notice cars that stay put.

    A car counts as stopped once its box center has stayed within a small
    distance for long enough. Frigate's own stationary flag takes longer to
    turn on, and a car stopping briefly to drop someone off is still worth a
    close-up.
    """

    def __init__(self, frame_width: int) -> None:
        self.frame_width = frame_width
        self.still: dict[str, _Still] = {}

    def update(
        self, objects: list[dict[str, Any]], now: float, stopped_seconds: float
    ) -> list[dict[str, Any]]:
        """Feed the current objects and return those stopped long enough."""
        stopped = []
        seen = set()

        for obj in objects:
            object_id = obj["id"]
            box: Box = tuple(obj["box"])
            seen.add(object_id)
            previous = self.still.get(object_id)

            if previous is None or self._moved(previous.box, box):
                self.still[object_id] = _Still(box, now)
                continue

            if now - previous.since >= stopped_seconds:
                stopped.append(obj)

        for object_id in list(self.still):
            if object_id not in seen:
                del self.still[object_id]

        return stopped

    def _moved(self, before: Box, after: Box) -> bool:
        bx, by = _center(before)
        ax, ay = _center(after)
        width = max(before[2] - before[0], 1)
        limit = max(width * STILL_SHARE, self.frame_width * STILL_FRAME_SHARE)
        return math.hypot(ax - bx, ay - by) > limit


@dataclass
class RateLimiter:
    """Keep a camera from zooming in too often."""

    cooldown: float
    max_per_hour: int
    repeat_seconds: float
    times: deque[float] = field(default_factory=deque)
    # parking spots recently zoomed in on, with when each may be tried again
    spots: list[tuple[Box, float]] = field(default_factory=list)
    done: dict[str, float] = field(default_factory=dict)

    def blocked(self, now: float, object_id: str, box: Box) -> str | None:
        """Why a close-up can't happen now, or None if it can."""
        self._forget(now)

        if object_id in self.done:
            return "already_zoomed"

        if self.times and now - self.times[-1] < self.cooldown:
            return "cooldown"

        if len(self.times) >= self.max_per_hour:
            return "hourly_limit"

        for spot, _ in self.spots:
            if same_spot(spot, box):
                return "same_spot"

        return None

    def record(self, now: float, object_id: str, box: Box) -> None:
        """Note a close-up, so the limits count it."""
        self.times.append(now)
        self.done[object_id] = now

        if self.repeat_seconds > 0:
            self.spots.append((box, now + self.repeat_seconds))

    def hold(self, box: Box, until: float) -> None:
        """Leave a spot alone until a set time, such as after a failed read.

        A car parked side-on shows no plate however often it is zoomed in
        on, so a spot that gave nothing is left for longer.
        """
        self.spots = [(b, t) for b, t in self.spots if not same_spot(b, box)]
        self.spots.append((box, until))

    def _forget(self, now: float) -> None:
        while self.times and now - self.times[0] > 3600:
            self.times.popleft()

        self.spots = [(b, t) for b, t in self.spots if now < t]
        # object ids are only kept long enough to cover a long park
        self.done = {k: t for k, t in self.done.items() if now - t < 86400}


def same_spot(a: Box, b: Box) -> bool:
    """Whether two car boxes are the same parking spot."""
    if box_iou(list(a), list(b)) >= SAME_SPOT_IOU:
        return True

    size = max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1])
    distance = math.hypot(
        (a[0] + a[2]) / 2 - (b[0] + b[2]) / 2, (a[1] + a[3]) / 2 - (b[1] + b[3]) / 2
    )
    return distance <= size * SAME_SPOT_CENTER


@dataclass
class ZoomPlan:
    # pan and tilt in the camera's relative field of view space, -1 to 1
    pan: float
    tilt: float
    # how much bigger the car will look, such as 3.5 for 3.5x
    magnification: float
    # the value sent to the camera: an absolute zoom level from 0 to 1, or a
    # relative zoom step
    zoom: float
    # where the car is expected in the close-up, as shares of the frame:
    # (left, top, right, bottom)
    crop: tuple[float, float, float, float]
    # whether pan and tilt are sent at all
    centers: bool


def plan_zoom(
    box: Box,
    frame_width: int,
    frame_height: int,
    camera: PlateZoomCameraConfig,
    can_center: bool | tuple[bool, bool],
) -> ZoomPlan | str:
    """Work out how to frame a car, or why it isn't worth it.

    Args:
        box: The car's box in detect frame pixels
        frame_width: Detect frame width
        frame_height: Detect frame height
        camera: The camera's plate zoom settings
        can_center: Whether the camera can pan and tilt by field of view, so
            the car can be centered before zooming, or (pan, tilt) for a
            camera that can only aim one way

    Returns:
        The plan, or a short reason the car is skipped
    """
    if isinstance(can_center, tuple):
        center_x, center_y = can_center
    else:
        center_x = center_y = can_center

    width = (box[2] - box[0]) / frame_width
    height = (box[3] - box[1]) / frame_height
    cx, cy = _center(box)
    offset_x = cx / frame_width - 0.5
    offset_y = cy / frame_height - 0.5

    if width < MIN_WIDTH_SHARE:
        return "too_far"

    wanted = camera.target_width / width

    if wanted < 1.5:
        # already big enough for normal plate reading
        return "close_enough"

    most = 1 + (camera.optical_zoom - 1) * camera.max_zoom
    magnification = min(wanted, most)

    # zooming in on the frame center pushes an off-center car out of view,
    # so on an axis that can't be aimed, only zoom as far as keeps it all in
    if not center_x:
        magnification = min(magnification, 0.5 / (abs(offset_x) + width / 2))

    if not center_y:
        magnification = min(magnification, 0.5 / (abs(offset_y) + height / 2))

    if magnification < 1.5:
        return "cannot_center"

    if camera.optical_zoom > 1:
        zoom = (magnification - 1) / (camera.optical_zoom - 1)
    else:
        zoom = 0.0

    zoom = round(min(max(zoom, 0.0), camera.max_zoom), 3)

    expect_x = 0.5 if center_x else 0.5 + offset_x * magnification
    expect_y = 0.5 if center_y else 0.5 + offset_y * magnification

    half_w = min(width * magnification * CROP_MARGIN, 1.0) / 2
    half_h = min(height * magnification * CROP_MARGIN, 1.0) / 2
    crop = (
        round(max(expect_x - half_w, 0.0), 4),
        round(max(expect_y - half_h, 0.0), 4),
        round(min(expect_x + half_w, 1.0), 4),
        round(min(expect_y + half_h, 1.0), 4),
    )

    return ZoomPlan(
        pan=round(offset_x * 2, 4) if center_x else 0.0,
        tilt=round(-offset_y * 2, 4) if center_y else 0.0,
        magnification=round(magnification, 2),
        zoom=zoom,
        crop=crop,
        centers=center_x or center_y,
    )


def estimated_plate_width(
    box: Box, frame_width: int, magnification: float, closeup_width: int
) -> int:
    """Rough plate width in close-up pixels, from the car's width."""
    share = (box[2] - box[0]) / frame_width * magnification
    return int(min(share, 1.0) * closeup_width * PLATE_SHARE_OF_CAR)


def shift_crop(
    crop: tuple[float, float, float, float],
    where: tuple[float, float],
    magnification: float,
) -> tuple[float, float, float, float]:
    """Move a centered crop to where an aim that stopped short left the car.

    Args:
        crop: The planned crop, centered on the frame
        where: Where the car was left before zooming, as shares of the frame
        magnification: How far the zoom enlarges the picture
    """
    dx = (where[0] - 0.5) * magnification
    dy = (where[1] - 0.5) * magnification
    left, top, right, bottom = crop
    return (
        round(min(max(left + dx, 0.0), 1.0), 4),
        round(min(max(top + dy, 0.0), 1.0), 4),
        round(min(max(right + dx, 0.0), 1.0), 4),
        round(min(max(bottom + dy, 0.0), 1.0), 4),
    )


def relative_zoom(plan: ZoomPlan, mode: PlateZoomModeEnum) -> float:
    """The zoom sent with the pan and tilt move, which is 0 in absolute mode."""
    return plan.zoom if mode == PlateZoomModeEnum.relative else 0.0
