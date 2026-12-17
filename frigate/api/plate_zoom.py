"""Plate zoom APIs: PTZ close-ups of stopped cars and their plate reads (fork addition)."""

import logging
import os
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from frigate.api.auth import (
    allow_any_authenticated,
    get_allowed_cameras_for_filter,
    require_camera_access,
    require_role,
)
from frigate.api.defs.tags import Tags
from frigate.comms.event_metadata_updater import EventMetadataPublisher
from frigate.config import FrigateConfig
from frigate.models import PlateZoom
from frigate.plate_zoom import get_controller
from frigate.plate_zoom.capture import grab_frames, stream_url
from frigate.plate_zoom.controller import SNAPSHOT_DIR
from frigate.plate_zoom.recording_read import read_frames_area, store_read
from frigate.plate_zoom.tap import pick_tapped, tap_area
from frigate.smart_detection import get_monitor

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.plate_zoom])

MAX_LIMIT = 500


def _not_found(message: str) -> JSONResponse:
    return JSONResponse(content={"success": False, "message": message}, status_code=404)


def _row(row: PlateZoom) -> dict[str, Any]:
    return {
        "id": row.id,
        "camera": row.camera,
        "event_id": row.event_id,
        "label": row.label,
        "time": float(row.time),
        "status": row.status,
        "plate": row.plate,
        "confidence": row.confidence,
        "candidates": row.candidates,
        "zoom": row.zoom,
        "plate_width": row.plate_width,
        "has_image": bool(row.snapshot),
    }


@router.get(
    "/plate-zoom/status",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Plate zoom state of each camera",
)
def status(request: Request) -> JSONResponse:
    """Whether each plate zoom camera is idle, zoomed in, or on its way home."""
    controller = get_controller()

    return JSONResponse(
        content={
            "enabled": request.app.frigate_config.plate_zoom.enabled,
            "running": controller is not None,
            "cameras": controller.status() if controller else {},
        }
    )


@router.get(
    "/plate-zoom",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Recent plate zoom close-ups",
)
def closeups(
    camera: str | None = None,
    event_id: str | None = None,
    limit: int = 50,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Close-ups, newest first, from the cameras the user may see."""
    query = PlateZoom.select().where(PlateZoom.camera << allowed_cameras)

    if camera:
        query = query.where(PlateZoom.camera == camera)

    if event_id:
        query = query.where(PlateZoom.event_id == event_id)

    rows = query.order_by(PlateZoom.time.desc()).limit(max(1, min(limit, MAX_LIMIT)))
    return JSONResponse(content=[_row(row) for row in rows])


@router.get(
    "/plate-zoom/closeup/{closeup_id}",
    dependencies=[Depends(allow_any_authenticated())],
    summary="A plate zoom close-up image",
    description="The whole close-up, or with car=true only the area around the car.",
)
def closeup_image(
    closeup_id: str,
    car: bool = False,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
):
    row = PlateZoom.get_or_none(PlateZoom.id == closeup_id)

    if row is None or row.camera not in allowed_cameras or not row.snapshot:
        return _not_found("Close-up not found")

    path = row.snapshot.replace(".jpg", "-car.jpg") if car else row.snapshot

    # only ever serve files plate zoom wrote itself
    if not os.path.realpath(path).startswith(
        os.path.realpath(SNAPSHOT_DIR) + os.sep
    ) or not os.path.isfile(path):
        return _not_found("Close-up not found")

    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=31536000"},
    )


@router.post(
    "/plate-zoom/{camera_name}/test",
    dependencies=[Depends(require_role(["admin"])), Depends(require_camera_access)],
    summary="Zoom in on a car now",
    description=(
        "Takes a close-up of the biggest car in view (or object_id), without "
        "waiting for it to stop and without the rate limits. Autotracking, a "
        "live view following an object, or a person moving in view still hold it."
    ),
)
def test_zoom(camera_name: str, object_id: str | None = None) -> JSONResponse:
    controller = get_controller()

    if controller is None:
        return JSONResponse(
            content={"success": False, "message": "Plate zoom is turned off"},
            status_code=409,
        )

    reason = controller.request(camera_name, object_id)

    if reason is not None:
        return JSONResponse(
            content={"success": False, "message": "Camera has no plate zoom settings"},
            status_code=400,
        )

    return JSONResponse(
        content={"success": True, "message": "Close-up requested"},
    )


CALIBRATE_REFUSALS = {
    "not_configured": "Camera has no plate zoom settings",
    "not_needed": "Camera reports its own position, so it needs no calibration",
    "aim_off": "Aiming is turned off for this camera",
}


@router.post(
    "/plate-zoom/{camera_name}/calibrate",
    dependencies=[Depends(require_role(["admin"])), Depends(require_camera_access)],
    summary="Learn the camera's aim again",
    description=(
        "For cameras that can't report where they point: forgets how far timed "
        "moves shift the picture and learns it again as soon as the camera is "
        "free. The camera makes a few short moves from its home preset, then "
        "returns home."
    ),
)
def calibrate(camera_name: str) -> JSONResponse:
    controller = get_controller()

    if controller is None:
        return JSONResponse(
            content={"success": False, "message": "Plate zoom is turned off"},
            status_code=409,
        )

    reason = controller.request_calibration(camera_name)

    if reason is not None:
        return JSONResponse(
            content={
                "success": False,
                "message": CALIBRATE_REFUSALS.get(reason, "Calibration not possible"),
            },
            status_code=400,
        )

    return JSONResponse(
        content={"success": True, "message": "Calibration requested"},
    )


# frames grabbed from the live stream for a tap
TAP_FRAMES = 4


def _sub_label_name(obj: dict[str, Any] | None) -> str | None:
    """A tracked object's sub label holds its name and score."""
    sub_label = obj.get("sub_label") if obj else None

    if isinstance(sub_label, (list, tuple)):
        sub_label = sub_label[0] if sub_label else None

    return str(sub_label) if sub_label else None


@router.post(
    "/plate-zoom/{camera_name}/tap",
    dependencies=[Depends(require_role(["admin"])), Depends(require_camera_access)],
    summary="Read the plate of the car at a point in the live view",
    description=(
        "x and y are shares of the frame. Grabs a few frames from the full "
        "resolution stream, enhances the tapped car (or the area around the "
        "tap if no car is there) and reads its plate. A camera with plate "
        "zoom settings also zooms in on the car; that close-up is saved with "
        "the car a little later."
    ),
)
def tap_read(
    request: Request,
    camera_name: str,
    x: float = Query(ge=0, le=1),
    y: float = Query(ge=0, le=1),
) -> JSONResponse:
    config: FrigateConfig = request.app.frigate_config
    camera = config.cameras.get(camera_name)

    if camera is None:
        return _not_found("Camera not found")

    if not config.lpr.enabled:
        return JSONResponse(
            content={
                "success": False,
                "reason": "lpr_disabled",
                "message": "License plate recognition is turned off",
            },
            status_code=409,
        )

    width = camera.detect.width or 1
    height = camera.detect.height or 1
    monitor = get_monitor()
    objects = monitor.tracked_objects(camera_name) if monitor else []
    obj = pick_tapped(
        objects,
        x,
        y,
        width,
        height,
        config.plate_zoom.recording_read.labels,
    )

    # the optical close-up runs on its own while the stream is read here
    zooming = False
    controller = get_controller()

    if obj is not None and controller is not None:
        zooming = controller.request(camera_name, obj["id"]) is None

    frames = grab_frames(
        config.ffmpeg.ffmpeg_path, stream_url(config, camera, None), TAP_FRAMES
    )

    if not frames:
        return JSONResponse(
            content={
                "success": False,
                "reason": "no_frames",
                "message": "Unable to read the camera stream",
            },
            status_code=503,
        )

    candidates, image = read_frames_area(
        config,
        request.app.embeddings,
        camera_name,
        frames,
        tap_area(obj, x, y, width, height),
    )

    if candidates is None:
        return JSONResponse(
            content={
                "success": False,
                "reason": "busy",
                "message": "The text reader is busy, try again",
            },
            status_code=503,
        )

    publisher = EventMetadataPublisher() if obj is not None else None

    try:
        best, closeup_id = store_read(
            config,
            publisher,
            camera_name,
            obj["id"] if obj else "",
            obj.get("label", "car") if obj else "car",
            _sub_label_name(obj),
            candidates,
            image,
        )
    finally:
        if publisher is not None:
            publisher.stop()

    return JSONResponse(
        content={
            "success": True,
            "object_id": obj["id"] if obj else None,
            "label": obj.get("label") if obj else None,
            "plate": best.text if best else None,
            "known_name": best.known_name if best else None,
            "candidates": [
                {
                    "text": c.text,
                    "confidence": c.confidence,
                    "votes": c.votes,
                    "known_name": c.known_name,
                    "known_plate": c.known_plate,
                }
                for c in candidates
            ],
            "closeup_id": closeup_id,
            "zooming": zooming,
        }
    )
