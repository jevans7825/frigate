"""Journeys: the cross-camera links of one object put together in order."""

from typing import Any

from frigate.property_map.geometry import frame_to_map, homography
from frigate.property_map.layout import Layout


def map_path(camera: str, path_data: list[Any], layout: Layout) -> list[list[float]]:
    """A stored object path as map points with their times.

    Args:
        camera: The camera the path was seen on
        path_data: Frigate's stored path, [[x, y], time] with x and y as
            fractions of the frame at the bottom center of the box
        layout: The map

    Returns:
        [x, y, time] map points, or nothing if the camera isn't placed
    """
    placement = layout.cameras.get(camera)

    if placement is None:
        return []

    matrix = homography(placement)
    points: list[list[float]] = []

    for point in path_data or []:
        try:
            (fx, fy), when = point
        except (TypeError, ValueError):
            continue

        x, y = frame_to_map(placement, (float(fx), float(fy)), matrix)
        points.append([round(x, 1), round(y, 1), float(when)])

    return points


def build_journeys(
    links: list[dict[str, Any]],
    events: dict[str, dict[str, Any]],
    layout: Layout,
    allowed_cameras: set[str],
) -> list[dict[str, Any]]:
    """Put links into journeys, newest first.

    Args:
        links: Stored links, each with identity, from/to camera and object,
            gap, score, and id
        events: Event id to its camera, label, sub_label, start_time,
            end_time, has_snapshot, and path_data
        layout: The map, for paths
        allowed_cameras: Cameras the user may see; other segments are left out

    Returns:
        Journeys that still cross at least two cameras the user may see
    """
    grouped: dict[str, list[dict[str, Any]]] = {}

    for link in links:
        grouped.setdefault(link["identity"], []).append(link)

    journeys: list[dict[str, Any]] = []

    for identity, group in grouped.items():
        # how each object was reached
        entry = {link["to_object"]: link for link in group}
        object_ids = {link["from_object"] for link in group} | set(entry)
        segments: list[dict[str, Any]] = []

        for object_id in object_ids:
            event = events.get(object_id)

            if event is None or event["camera"] not in allowed_cameras:
                continue

            reached = entry.get(object_id)
            segments.append(
                {
                    "camera": event["camera"],
                    "event_id": object_id,
                    "label": event["label"],
                    "sub_label": event.get("sub_label"),
                    "start_time": event["start_time"],
                    "end_time": event.get("end_time"),
                    "has_snapshot": bool(event.get("has_snapshot")),
                    "link_id": reached["id"] if reached else None,
                    "gap": reached["gap"] if reached else None,
                    "score": reached["score"] if reached else None,
                    "reasons": reached.get("reasons", []) if reached else [],
                    "path": map_path(
                        event["camera"], event.get("path_data") or [], layout
                    ),
                }
            )

        if len({segment["camera"] for segment in segments}) < 2:
            continue

        segments.sort(key=lambda s: s["start_time"])
        ends = [s["end_time"] for s in segments if s["end_time"]]
        scores = [s["score"] for s in segments if s["score"] is not None]
        cameras: list[str] = []

        for segment in segments:
            if not cameras or cameras[-1] != segment["camera"]:
                cameras.append(segment["camera"])

        journeys.append(
            {
                "identity": identity,
                "label": segments[0]["label"],
                "names": sorted(
                    {s["sub_label"] for s in segments if s.get("sub_label")}
                ),
                "start_time": segments[0]["start_time"],
                "end_time": max(ends) if len(ends) == len(segments) else None,
                "cameras": cameras,
                "score": min(scores) if scores else None,
                "segments": segments,
            }
        )

    journeys.sort(key=lambda j: j["start_time"], reverse=True)
    return journeys
