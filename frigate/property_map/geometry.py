"""Map geometry: where a point in a camera's frame is on the property map.

Map points are in map units, which are the pixels of the map image (or of the
blank map when there is no image). Directions are degrees clockwise from the
top of the map.
"""

import math

import cv2
import numpy as np

from frigate.property_map.layout import CameraPlacement, Layout

Point = tuple[float, float]

# the nearest an object is placed to a camera without calibration, as a
# fraction of the camera's range
NEAREST = 0.08


def heading(degrees: float) -> Point:
    """Unit vector for a map direction."""
    radians = math.radians(degrees)
    return math.sin(radians), -math.cos(radians)


def distance(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def homography(placement: CameraPlacement) -> np.ndarray | None:
    """The frame to map transform from the camera's calibration points."""
    pairs = placement.calibration

    if len(pairs) < 4:
        return None

    src = np.array([pair.frame for pair in pairs], dtype=np.float64)
    dst = np.array([pair.map for pair in pairs], dtype=np.float64)

    if len(pairs) == 4:
        matrix = cv2.getPerspectiveTransform(
            src.astype(np.float32), dst.astype(np.float32)
        )
    else:
        matrix, _ = cv2.findHomography(src, dst)

    if matrix is None or not np.all(np.isfinite(matrix)):
        return None

    return matrix


def frame_to_map(
    placement: CameraPlacement,
    point: Point,
    matrix: np.ndarray | None = None,
) -> Point:
    """Where a point on the ground in the camera's frame is on the map.

    With four or more calibration points the frame is mapped exactly onto the
    ground. Without them the point is placed inside the camera's view cone:
    left to right across the frame turns across the field of view, and lower
    in the frame is closer to the camera. That is only a rough guess.

    Args:
        placement: The camera's place on the map
        point: x and y as fractions of the frame, normally the bottom center
            of an object's box (where it stands)
        matrix: The camera's homography, if already worked out

    Returns:
        The map point
    """
    fx = min(max(point[0], 0.0), 1.0)
    fy = min(max(point[1], 0.0), 1.0)

    if matrix is None:
        matrix = homography(placement)

    if matrix is not None:
        mapped = cv2.perspectiveTransform(
            np.array([[[fx, fy]]], dtype=np.float64), matrix
        )[0][0]

        if np.all(np.isfinite(mapped)):
            return float(mapped[0]), float(mapped[1])

    bearing = placement.direction + (fx - 0.5) * min(placement.fov, 180)
    reach = placement.range * min(max((1.0 - fy) * 1.25, NEAREST), 1.0)
    dx, dy = heading(bearing)
    return placement.x + dx * reach, placement.y + dy * reach


def box_foot(box: list[int] | tuple[int, ...], width: int, height: int) -> Point:
    """Bottom center of a box in detect pixels, as fractions of the frame."""
    x1, _, x2, y2 = box
    return ((x1 + x2) / 2 / max(width, 1), y2 / max(height, 1))


def diagonal(layout: Layout) -> float:
    return math.hypot(layout.width, layout.height)
