"""Object paths for following recorded footage with the virtual PTZ."""

from typing import Any


def recorded_track(
    event_id: str, label: str, data: dict[str, Any]
) -> dict[str, Any] | None:
    """Turn a tracked object's stored path into box centers over time.

    The stored path holds the bottom center of the box, as fractions of the
    frame, each time the object moved far enough. The box size comes from the
    object's snapshot box, so it is only an estimate of the size elsewhere.

    Args:
        event_id: The tracked object id
        label: Its label
        data: The event data, with path_data and box ([x, y, w, h] fractions)

    Returns:
        The track, or None if the object has no path or box
    """
    path = data.get("path_data") or []
    box = data.get("box") or []

    if not path or len(box) != 4:
        return None

    width = float(box[2])
    height = float(box[3])
    points = []

    for point in path:
        try:
            (x, y), timestamp = point
        except (TypeError, ValueError):
            continue

        points.append(
            [round(float(x), 4), round(float(y) - height / 2, 4), float(timestamp)]
        )

    if not points:
        return None

    return {
        "id": event_id,
        "label": label,
        "size": [round(width, 4), round(height, 4)],
        "path": points,
    }
