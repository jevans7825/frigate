"""Smart detection APIs: occupancy, alerts, visitors, pets, follow, and models (fork additions)."""

import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from peewee import DoesNotExist, fn

from frigate.api.auth import (
    allow_any_authenticated,
    get_allowed_cameras_for_filter,
    require_camera_access,
    require_role,
)
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig
from frigate.models import Event, SmartAlert, ZoneOccupancy
from frigate.plate_zoom import note_follow
from frigate.smart_detection import get_monitor
from frigate.smart_detection.follow import recorded_track
from frigate.smart_detection.occupancy import fill_history
from frigate.smart_detection.visitors import (
    DEFAULT_PETS,
    build_visits,
    pet_matches,
    summarize_pet,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.smart_detection])

MAX_HISTORY_HOURS = 24 * 31
MAX_VISITOR_DAYS = 31


def _event_dict(event: Event) -> dict[str, Any]:
    return {
        "id": event.id,
        "camera": event.camera,
        "label": event.label,
        "sub_label": event.sub_label,
        "start_time": event.start_time,
        "end_time": event.end_time,
        "zones": event.zones or [],
        "has_snapshot": event.has_snapshot,
    }


# ---- zone occupancy -------------------------------------------------------


@router.get(
    "/smart/occupancy",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Live object counts per zone",
)
def occupancy_now(
    request: Request,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Count of each label in every zone right now, per camera."""
    config: FrigateConfig = request.app.frigate_config
    monitor = get_monitor()
    live = monitor.live_occupancy() if monitor else {}

    return JSONResponse(
        content={
            "enabled": config.smart_detection.occupancy.enabled,
            "labels": config.smart_detection.occupancy.labels,
            "bucket_minutes": config.smart_detection.occupancy.bucket_minutes,
            "cameras": {
                camera: zones
                for camera, zones in live.items()
                if camera in allowed_cameras
            },
        }
    )


@router.get(
    "/smart/occupancy/history",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Zone occupancy history",
)
def occupancy_history(
    request: Request,
    camera: str,
    zone: str,
    label: str | None = None,
    hours: int = 24,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Max and average counts in a zone for each history step.

    Args:
        camera: The camera the zone is on
        zone: The zone name
        label: One label, or omit to add up every counted label
        hours: How far back to go
    """
    if camera not in allowed_cameras:
        return JSONResponse(
            content={"success": False, "message": "Camera not found"},
            status_code=404,
        )

    config: FrigateConfig = request.app.frigate_config
    bucket_seconds = config.smart_detection.occupancy.bucket_minutes * 60
    now = time.time()
    start = now - max(1, min(hours, MAX_HISTORY_HOURS)) * 3600

    query = ZoneOccupancy.select(
        ZoneOccupancy.bucket,
        fn.SUM(ZoneOccupancy.max_count).alias("max_count"),
        fn.SUM(ZoneOccupancy.avg_count).alias("avg_count"),
    ).where(
        (ZoneOccupancy.camera == camera)
        & (ZoneOccupancy.zone == zone)
        & (ZoneOccupancy.bucket >= start)
    )

    if label:
        query = query.where(ZoneOccupancy.label == label)

    rows = list(query.group_by(ZoneOccupancy.bucket).dicts())
    monitor = get_monitor()

    # the step in progress is not stored yet
    if monitor is not None:
        partial: dict[float, dict[str, Any]] = {}

        for row in monitor.partial_occupancy():
            if row.camera != camera or row.zone != zone:
                continue

            if label and row.label != label:
                continue

            point = partial.setdefault(
                row.bucket, {"bucket": row.bucket, "max_count": 0, "avg_count": 0.0}
            )
            point["max_count"] += row.max_count
            point["avg_count"] += row.avg_count

        stored = {float(row["bucket"]) for row in rows}
        rows.extend(point for bucket, point in partial.items() if bucket not in stored)

    return JSONResponse(
        content={
            "camera": camera,
            "zone": zone,
            "label": label,
            "bucket_minutes": bucket_seconds // 60,
            "points": fill_history(rows, start, now, bucket_seconds),
        }
    )


# ---- left behind and taken away -------------------------------------------


@router.get(
    "/smart/alerts",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Left behind and taken away alerts",
)
def list_alerts(
    camera: str | None = None,
    kind: str | None = None,
    limit: int = 100,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Recent alerts, newest first."""
    query = SmartAlert.select().where(SmartAlert.camera << allowed_cameras)

    if camera:
        query = query.where(SmartAlert.camera == camera)

    if kind:
        query = query.where(SmartAlert.kind == kind)

    alerts = query.order_by(SmartAlert.time.desc()).limit(max(1, min(limit, 500)))

    return JSONResponse(
        content=[
            {
                "id": alert.id,
                "camera": alert.camera,
                "kind": alert.kind,
                "label": alert.label,
                "object_id": alert.object_id,
                "zones": alert.zones or [],
                "box": alert.box or [],
                "time": alert.time,
                "snapshot": alert.snapshot,
                "acknowledged": bool(alert.acknowledged),
            }
            for alert in alerts
        ]
    )


@router.post(
    "/smart/alerts/{alert_id}/acknowledge",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Acknowledge a left behind or taken away alert",
)
def acknowledge_alert(
    alert_id: str,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Mark an alert as seen."""
    try:
        alert = SmartAlert.get_by_id(alert_id)
    except DoesNotExist:
        alert = None

    if alert is None or alert.camera not in allowed_cameras:
        return JSONResponse(
            content={"success": False, "message": "Alert not found"},
            status_code=404,
        )

    alert.acknowledged = True
    alert.save()
    return JSONResponse(content={"success": True})


# ---- visitor log ----------------------------------------------------------


@router.get(
    "/smart/visitors",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Visitor log",
)
def visitors(
    request: Request,
    after: float | None = None,
    before: float | None = None,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """People who came by, grouped into visits, newest first.

    Args:
        after: Start of the period, defaults to 24 hours ago
        before: End of the period, defaults to now
    """
    config: FrigateConfig = request.app.frigate_config
    log_config = config.smart_detection.visitor_log
    now = time.time()
    before = before or now
    after = max(after or before - 86400, before - MAX_VISITOR_DAYS * 86400)
    cameras = [
        camera
        for camera in (log_config.cameras or list(config.cameras.keys()))
        if camera in allowed_cameras
    ]

    events = [
        _event_dict(event)
        for event in Event.select(
            Event.id,
            Event.camera,
            Event.label,
            Event.sub_label,
            Event.start_time,
            Event.end_time,
            Event.zones,
            Event.has_snapshot,
        )
        .where(
            (Event.label == "person")
            & (Event.camera << cameras)
            & (Event.false_positive == False)  # noqa: E712
            & (Event.start_time >= after - log_config.merge_gap)
            & (Event.start_time <= before)
        )
        .order_by(Event.start_time)
        .iterator()
    ]

    visits = [
        visit for visit in build_visits(events, log_config, now) if visit.end >= after
    ]

    return JSONResponse(
        content={
            "after": after,
            "before": before,
            "cameras": cameras,
            "zones": log_config.zones,
            "visits": [visit.to_dict() for visit in visits],
        }
    )


# ---- pet finder -----------------------------------------------------------


@router.get(
    "/smart/pets",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Pet finder",
)
def pets(
    request: Request,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Where each pet is now or was last seen, with recent sightings."""
    config: FrigateConfig = request.app.frigate_config
    monitor = get_monitor()
    now = time.time()
    results: list[dict[str, Any]] = []

    for pet in config.smart_detection.pets or DEFAULT_PETS:
        cameras = [
            camera
            for camera in (pet.cameras or list(config.cameras.keys()))
            if camera in allowed_cameras
        ]

        if not cameras:
            continue

        query = Event.select(
            Event.id,
            Event.camera,
            Event.label,
            Event.sub_label,
            Event.start_time,
            Event.end_time,
            Event.zones,
            Event.has_snapshot,
        ).where(
            (Event.label == pet.label)
            & (Event.camera << cameras)
            & (Event.false_positive == False)  # noqa: E712
        )

        if pet.sub_label:
            # sub_label is stored as the name alone
            query = query.where(Event.sub_label == pet.sub_label)

        events = [
            _event_dict(event)
            for event in query.order_by(Event.start_time.desc()).limit(200)
        ]
        live: list[dict[str, Any]] = []

        if monitor is not None:
            for camera in cameras:
                for obj in monitor.tracked_objects(camera):
                    if not obj.get("false_positive") and pet_matches(
                        pet, obj.get("label"), obj.get("sub_label")
                    ):
                        live.append({**obj, "camera": camera})

        results.append(summarize_pet(pet, events, live, now))

    return JSONResponse(
        content={"configured": bool(config.smart_detection.pets), "pets": results}
    )


# ---- virtual PTZ ----------------------------------------------------------


@router.get(
    "/smart/follow/{camera_name}",
    dependencies=[Depends(require_camera_access)],
    summary="Object boxes for the live view to follow",
)
def follow(request: Request, camera_name: str) -> JSONResponse:
    """Boxes of the objects the live view can follow, in detect frame pixels."""
    config: FrigateConfig = request.app.frigate_config
    camera = config.cameras.get(camera_name)

    if camera is None:
        return JSONResponse(
            content={"success": False, "message": "Camera not found"},
            status_code=404,
        )

    # plate zoom holds the camera still while a live view follows on it
    note_follow(camera_name)
    labels = config.smart_detection.virtual_ptz.labels
    monitor = get_monitor()
    objects = monitor.tracked_objects(camera_name) if monitor else []

    return JSONResponse(
        content={
            "width": camera.detect.width,
            "height": camera.detect.height,
            "max_zoom": config.smart_detection.virtual_ptz.max_zoom,
            "objects": [
                {
                    "id": obj["id"],
                    "label": obj["label"],
                    "box": obj["box"],
                    "stationary": obj["stationary"],
                    "score": obj["score"],
                }
                for obj in objects
                if not obj.get("false_positive")
                and (not labels or obj.get("label") in labels)
            ],
        }
    )


@router.get(
    "/smart/follow/{camera_name}/recorded",
    dependencies=[Depends(require_camera_access)],
    summary="Object paths for following recorded footage",
)
def follow_recorded(
    request: Request, camera_name: str, after: float, before: float
) -> JSONResponse:
    """Where each followed object was over a recorded period.

    Each track has the object's size and a path of box centers, all as
    fractions of the frame, so playback can pan and zoom along with it.
    """
    config: FrigateConfig = request.app.frigate_config

    if camera_name not in config.cameras:
        return JSONResponse(
            content={"success": False, "message": "Camera not found"},
            status_code=404,
        )

    # an hour of footage at most
    before = min(before, after + 3600)
    labels = config.smart_detection.virtual_ptz.labels
    query = Event.select(
        Event.id, Event.label, Event.start_time, Event.end_time, Event.data
    ).where(
        (Event.camera == camera_name)
        & (Event.false_positive == False)  # noqa: E712
        & (Event.start_time <= before)
        & ((Event.end_time >= after) | (Event.end_time.is_null()))
    )

    if labels:
        query = query.where(Event.label << labels)

    tracks = [
        track
        for event in query.order_by(Event.start_time).limit(500)
        if (track := recorded_track(event.id, event.label, event.data or {}))
    ]

    return JSONResponse(
        content={
            "max_zoom": config.smart_detection.virtual_ptz.max_zoom,
            "tracks": tracks,
        }
    )


# ---- detection models -----------------------------------------------------


@router.get(
    "/smart/models",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Detection models and the cameras and devices they use",
)
def models(request: Request) -> JSONResponse:
    """Each configured model with its devices and cameras."""
    config: FrigateConfig = request.app.frigate_config
    shared = config.smart_detection.shared_devices
    cameras: dict[str, list[str]] = {model.scene: [] for model in config.models}

    for name in config.cameras:
        if name in config.cameras and config.cameras[name].enabled_in_config:
            cameras.setdefault(config.model_for_camera(name).scene, []).append(name)

    return JSONResponse(
        content={
            "shared_devices": shared,
            "models": [
                {
                    "scene": model.scene,
                    "path": model.path,
                    "width": model.width,
                    "height": model.height,
                    "model_type": model.model_type,
                    "labels": sorted(set(model.merged_labelmap.values())),
                    "devices": [
                        {"device": device.raw, "shared": device.raw in shared}
                        for device in config.devices_for_model(model)
                    ],
                    "cameras": cameras.get(model.scene, []),
                }
                for model in config.models
            ],
        }
    )
