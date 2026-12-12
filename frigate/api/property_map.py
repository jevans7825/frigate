"""Property map APIs: layout, live map, cross-camera journeys, and sounds (fork additions)."""

import logging
import os
import time
import uuid
from typing import Any

import cv2
import numpy as np
from fastapi import APIRouter, Depends, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from frigate.api.auth import (
    allow_any_authenticated,
    get_allowed_cameras_for_filter,
    require_role,
)
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig
from frigate.const import CONFIG_DIR
from frigate.models import CrossCameraLink, Event, SoundLocation
from frigate.property_map import get_monitor
from frigate.property_map.journeys import build_journeys
from frigate.property_map.layout import Layout, load_layout, save_layout

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.property_map])

IMAGE_DIR = os.path.join(CONFIG_DIR, "property_map")
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_SIDE = 8000
MAX_DAYS = 31


def _not_found(message: str) -> JSONResponse:
    return JSONResponse(content={"success": False, "message": message}, status_code=404)


def _layout_for(layout: Layout, allowed_cameras: list[str]) -> Layout:
    return layout.without_cameras(set(layout.cameras) - set(allowed_cameras))


def _apply(layout: Layout, image: str | None = None) -> None:
    monitor = get_monitor()

    if monitor is not None:
        monitor.apply_layout(layout, image)


def _scaled(layout: Layout, width: int, height: int) -> Layout:
    """The layout stretched onto a map of a new size."""
    sx = width / layout.width
    sy = height / layout.height
    average = (sx + sy) / 2
    data = layout.model_dump(mode="json")
    data["width"] = width
    data["height"] = height

    if data.get("meters_per_unit"):
        data["meters_per_unit"] = data["meters_per_unit"] / average

    for placement in data["cameras"].values():
        placement["x"] *= sx
        placement["y"] *= sy
        placement["range"] *= average

        for pair in placement["calibration"]:
            pair["map"] = [pair["map"][0] * sx, pair["map"][1] * sy]

    data["walls"] = [[[x * sx, y * sy] for x, y in wall] for wall in data["walls"]]
    data["boundary"] = [[x * sx, y * sy] for x, y in data["boundary"]]
    return Layout.model_validate(data)


# ---- layout ---------------------------------------------------------------


@router.get(
    "/property-map",
    dependencies=[Depends(allow_any_authenticated())],
    summary="The property map layout",
)
def get_map(
    request: Request,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Where each camera sits on the map, and the map's settings."""
    config: FrigateConfig = request.app.frigate_config
    layout, image = load_layout()

    return JSONResponse(
        content={
            "layout": _layout_for(layout, allowed_cameras).model_dump(mode="json"),
            "has_image": bool(image) and os.path.exists(image),
            "cameras": {
                name: {
                    "audio": camera.audio.enabled_in_config,
                    "width": camera.detect.width,
                    "height": camera.detect.height,
                }
                for name, camera in config.cameras.items()
                if name in allowed_cameras and camera.enabled_in_config
            },
            "cross_camera": config.property_map.cross_camera.model_dump(),
            "sound_locator": config.property_map.sound_locator.model_dump(),
        }
    )


@router.put(
    "/property-map",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Save the property map layout",
)
def put_map(request: Request, body: Layout) -> JSONResponse:
    """Replace the layout. Cameras that don't exist are dropped."""
    config: FrigateConfig = request.app.frigate_config
    layout = body.without_cameras(set(body.cameras) - set(config.cameras))
    save_layout(layout)
    _apply(layout)
    return JSONResponse(
        content={"success": True, "layout": layout.model_dump(mode="json")}
    )


@router.get(
    "/property-map/image",
    dependencies=[Depends(allow_any_authenticated())],
    summary="The property map image",
)
def get_image() -> Any:
    _, image = load_layout()

    if not image or not os.path.exists(image):
        return _not_found("No map image")

    return FileResponse(image, headers={"Cache-Control": "no-cache"})


@router.post(
    "/property-map/image",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Upload the property map image",
)
def upload_image(file: UploadFile) -> JSONResponse:
    """Use an image, such as a floor plan or an aerial photo, as the map.

    Camera places are stretched to the new image so they stay where they were.
    """
    data = file.file.read(MAX_IMAGE_BYTES + 1)

    if len(data) > MAX_IMAGE_BYTES:
        return JSONResponse(
            content={"success": False, "message": "The image is too large"},
            status_code=413,
        )

    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)

    if image is None:
        return JSONResponse(
            content={"success": False, "message": "The file is not an image"},
            status_code=400,
        )

    height, width = image.shape[:2]

    if max(width, height) > MAX_IMAGE_SIDE:
        shrink = MAX_IMAGE_SIDE / max(width, height)
        image = cv2.resize(image, (int(width * shrink), int(height * shrink)))
        height, width = image.shape[:2]

    # drawings stay sharp as png; photos are smaller as jpg
    is_png = data[:8] == b"\x89PNG\r\n\x1a\n"
    os.makedirs(IMAGE_DIR, exist_ok=True)
    path = os.path.join(IMAGE_DIR, "map.png" if is_png else "map.jpg")
    other = os.path.join(IMAGE_DIR, "map.jpg" if is_png else "map.png")

    if not cv2.imwrite(path, image):
        logger.error("Could not save the property map image")
        return JSONResponse(
            content={"success": False, "message": "Could not save the image"},
            status_code=500,
        )

    if os.path.exists(other):
        os.remove(other)

    layout, _ = load_layout()
    layout = _scaled(layout, width, height)
    save_layout(layout, path)
    _apply(layout, path)
    return JSONResponse(
        content={"success": True, "layout": layout.model_dump(mode="json")}
    )


@router.delete(
    "/property-map/image",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Remove the property map image",
)
def delete_image() -> JSONResponse:
    layout, image = load_layout()

    if image and os.path.exists(image):
        os.remove(image)

    save_layout(layout, "")
    _apply(layout, "")
    return JSONResponse(content={"success": True})


# ---- live -----------------------------------------------------------------


@router.get(
    "/property-map/live",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Objects and sounds on the map right now",
)
def live(
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    monitor = get_monitor()

    if monitor is None:
        return JSONResponse(
            content={"time": time.time(), "objects": [], "levels": {}, "sounds": []}
        )

    return JSONResponse(content=monitor.live(allowed_cameras))


@router.get(
    "/property-map/handoff/{object_id}",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Where a followed object went",
)
def handoff(
    object_id: str,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """The camera and object id a followed object is on now, if it moved.

    Returns found false while the object has not shown up on another camera.
    """
    monitor = get_monitor()
    sighting = monitor.handoff(object_id) if monitor else None

    if sighting is None or sighting["camera"] not in allowed_cameras:
        return JSONResponse(content={"found": False})

    return JSONResponse(content={"found": True, **sighting})


# ---- journeys -------------------------------------------------------------


def _events_for(object_ids: set[str]) -> dict[str, dict[str, Any]]:
    if not object_ids:
        return {}

    return {
        event.id: {
            "camera": event.camera,
            "label": event.label,
            "sub_label": event.sub_label,
            "start_time": event.start_time,
            "end_time": event.end_time,
            "has_snapshot": event.has_snapshot,
            "path_data": (event.data or {}).get("path_data") or [],
        }
        for event in Event.select(
            Event.id,
            Event.camera,
            Event.label,
            Event.sub_label,
            Event.start_time,
            Event.end_time,
            Event.has_snapshot,
            Event.data,
        ).where(Event.id << list(object_ids))
    }


def _journeys(
    links: list[dict[str, Any]], allowed_cameras: list[str]
) -> list[dict[str, Any]]:
    object_ids = {link["from_object"] for link in links} | {
        link["to_object"] for link in links
    }
    layout, _ = load_layout()
    return build_journeys(links, _events_for(object_ids), layout, set(allowed_cameras))


@router.get(
    "/property-map/journeys",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Objects followed across cameras",
)
def journeys(
    after: float | None = None,
    before: float | None = None,
    label: str | None = None,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Journeys across cameras in a period, newest first.

    Args:
        after: Start of the period, defaults to 24 hours ago
        before: End of the period, defaults to now
        label: Only this label
    """
    before = before or time.time()
    after = max(after or before - 86400, before - MAX_DAYS * 86400)
    query = CrossCameraLink.select(CrossCameraLink.identity).where(
        (CrossCameraLink.time >= after) & (CrossCameraLink.time <= before)
    )

    if label:
        query = query.where(CrossCameraLink.label == label)

    identities = [row.identity for row in query.distinct().limit(500)]
    links = (
        list(
            CrossCameraLink.select()
            .where(CrossCameraLink.identity << identities)
            .dicts()
        )
        if identities
        else []
    )

    return JSONResponse(
        content={
            "after": after,
            "before": before,
            "journeys": _journeys(links, allowed_cameras),
        }
    )


@router.get(
    "/property-map/journeys/{object_id}",
    dependencies=[Depends(allow_any_authenticated())],
    summary="The journey a tracked object is part of",
)
def journey(
    object_id: str,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    row = (
        CrossCameraLink.select(CrossCameraLink.identity)
        .where(
            (CrossCameraLink.from_object == object_id)
            | (CrossCameraLink.to_object == object_id)
        )
        .first()
    )

    if row is None:
        return _not_found("This object was not followed across cameras")

    links = list(
        CrossCameraLink.select().where(CrossCameraLink.identity == row.identity).dicts()
    )
    found = _journeys(links, allowed_cameras)

    if not found:
        return _not_found("This object was not followed across cameras")

    return JSONResponse(content=found[0])


@router.delete(
    "/property-map/links/{link_id}",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Remove a wrong cross-camera link",
)
def delete_link(link_id: str) -> JSONResponse:
    """Split a journey where two different objects were linked.

    The objects after the link get a new identity, so they form their own
    journey.
    """
    link = CrossCameraLink.get_or_none(CrossCameraLink.id == link_id)

    if link is None:
        return _not_found("Link not found")

    # everything reached through this link moves to a new journey
    later = list(
        CrossCameraLink.select().where(
            (CrossCameraLink.identity == link.identity)
            & (CrossCameraLink.time >= link.time)
            & (CrossCameraLink.id != link.id)
        )
    )
    reached = {link.to_object}
    moved: list[str] = []

    for row in sorted(later, key=lambda r: r.time):
        if row.from_object in reached:
            reached.add(row.to_object)
            moved.append(row.id)

    if moved:
        CrossCameraLink.update(identity=uuid.uuid4().hex[:12]).where(
            CrossCameraLink.id << moved
        ).execute()

    link.delete_instance()
    return JSONResponse(content={"success": True})


# ---- sounds ---------------------------------------------------------------


@router.get(
    "/property-map/sounds",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Sounds placed on the map",
)
def sounds(
    after: float | None = None,
    before: float | None = None,
    label: str | None = None,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Located sounds in a period, newest first, with the ones still going.

    A sound is listed when the camera that heard it loudest is one the user
    may see. Levels from other cameras are left out.
    """
    before = before or time.time()
    after = max(after or before - 86400, before - MAX_DAYS * 86400)
    query = SoundLocation.select().where(
        (SoundLocation.start_time >= after)
        & (SoundLocation.start_time <= before)
        & (SoundLocation.loudest_camera << allowed_cameras)
    )

    if label:
        query = query.where(SoundLocation.label == label)

    found: list[dict[str, Any]] = [
        {
            "id": row.id,
            "label": row.label,
            "start_time": row.start_time,
            "end_time": row.end_time,
            "levels": row.levels or {},
            "loudest_camera": row.loudest_camera,
            "x": row.x,
            "y": row.y,
            "radius": row.radius,
            "ongoing": False,
        }
        for row in query.order_by(SoundLocation.start_time.desc()).limit(500)
    ]
    monitor = get_monitor()

    if monitor is not None:
        stored = {sound["id"] for sound in found}
        found = [
            {**sound, "ongoing": True}
            for sound in monitor.open_sounds(allowed_cameras)
            if sound["id"] not in stored
            and after <= sound["start_time"] <= before
            and (not label or sound["label"] == label)
        ] + found

    allowed = set(allowed_cameras)

    for sound in found:
        sound["levels"] = {
            camera: level
            for camera, level in sound["levels"].items()
            if camera in allowed
        }

    return JSONResponse(content={"after": after, "before": before, "sounds": found})
