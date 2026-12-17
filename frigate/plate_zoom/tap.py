"""Tap to read: read the plate of the car someone taps in the live view."""

from typing import Any

# a tap this close to a car, as a share of the frame, still picks it
NEAR = 0.05
# area read around a tap that hits no car, as a share of the frame width
TAP_AREA = 0.2
# margin kept around a tapped car, as a share of its size
CAR_MARGIN = 0.1


def pick_tapped(
    objects: list[dict[str, Any]],
    x: float,
    y: float,
    width: int,
    height: int,
    labels: list[str],
) -> dict[str, Any] | None:
    """The object at a tap, given as shares of the frame.

    Boxes are in detect pixels. When boxes overlap, the smallest one under
    the tap wins, since that is the car in front. A tap just beside a car
    picks the nearest one.
    """
    px, py = x * width, y * height
    near = NEAR * max(width, height)
    best: tuple[float, float, dict[str, Any]] | None = None

    for obj in objects:
        if labels and obj.get("label") not in labels:
            continue

        box = obj.get("box")

        if not box or len(box) != 4:
            continue

        left, top, right, bottom = (float(v) for v in box)
        dx = max(left - px, 0.0, px - right)
        dy = max(top - py, 0.0, py - bottom)
        distance = (dx * dx + dy * dy) ** 0.5

        if distance > near:
            continue

        area = (right - left) * (bottom - top)
        key = (distance, area)

        if best is None or key < best[:2]:
            best = (distance, area, obj)

    return best[2] if best else None


def tap_area(
    obj: dict[str, Any] | None,
    x: float,
    y: float,
    width: int,
    height: int,
) -> tuple[float, float, float, float]:
    """The area to read as relative x, y, w, h: the car, or around the tap."""
    if obj is not None:
        left, top, right, bottom = (float(v) for v in obj["box"])
        margin_x = (right - left) * CAR_MARGIN
        margin_y = (bottom - top) * CAR_MARGIN
        rel = (
            (left - margin_x) / width,
            (top - margin_y) / height,
            (right + margin_x) / width,
            (bottom + margin_y) / height,
        )
    else:
        half_w = TAP_AREA / 2
        half_h = TAP_AREA * width / height * 0.75 / 2
        rel = (x - half_w, y - half_h, x + half_w, y + half_h)

    left = min(max(rel[0], 0.0), 1.0)
    top = min(max(rel[1], 0.0), 1.0)
    right = min(max(rel[2], left + 0.01), 1.0)
    bottom = min(max(rel[3], top + 0.01), 1.0)
    return left, top, right - left, bottom - top
