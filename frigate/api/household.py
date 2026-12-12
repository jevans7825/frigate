"""Household helper and event notes APIs (fork additions)."""

import datetime
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from peewee import DoesNotExist
from pydantic import BaseModel, Field

from frigate.api.auth import (
    allow_any_authenticated,
    get_allowed_cameras_for_filter,
    get_current_user,
    require_camera_access,
    require_role,
)
from frigate.api.defs.tags import Tags
from frigate.household import get_monitor
from frigate.household.monitor import HouseholdMonitor
from frigate.models import Event, EventNote

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.household])
notes_router = APIRouter(tags=[Tags.events])

MAX_NOTES_LENGTH = 5000
MAX_TAGS = 20
MAX_TAG_LENGTH = 32


class EventNoteBody(BaseModel):
    notes: str | None = Field(
        default=None,
        max_length=MAX_NOTES_LENGTH,
        description="Free text notes. Omit to keep the current notes.",
    )
    tags: list[str] | None = Field(
        default=None,
        description="Tags for the tracked object. Omit to keep the current tags.",
    )


def normalize_tags(tags: list[str]) -> list[str]:
    """Trim, lowercase, and de-duplicate tags, keeping their order."""
    normalized: list[str] = []

    for tag in tags:
        clean = " ".join(tag.split()).lower()[:MAX_TAG_LENGTH]

        if clean and clean not in normalized:
            normalized.append(clean)

    return normalized[:MAX_TAGS]


def _note_dict(event_id: str, note: EventNote | None) -> dict[str, Any]:
    if note is None:
        return {
            "event_id": event_id,
            "notes": "",
            "tags": [],
            "updated_by": None,
            "updated_at": None,
        }

    return {
        "event_id": note.event_id,
        "notes": note.notes,
        "tags": note.tags or [],
        "updated_by": note.updated_by,
        "updated_at": note.updated_at,
    }


def _not_found(event_id: str) -> JSONResponse:
    return JSONResponse(
        content={"success": False, "message": f"Event {event_id} not found"},
        status_code=404,
    )


# ---- event notes and tags -------------------------------------------------
#
# These live under /events/ so the per-camera checks below apply instead of the
# global admin default. The router is included before the events router so
# /events/notes is not read as an event id.


@notes_router.get(
    "/events/notes",
    dependencies=[Depends(allow_any_authenticated())],
    summary="List tracked objects with notes or tags",
)
def list_event_notes(
    tag: str | None = None,
    search: str | None = None,
    limit: int = 100,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """List tracked objects that have notes or tags, newest first.

    Args:
        tag: Only objects with this tag
        search: Only objects whose notes contain this text
        limit: Most results to return
    """
    query = (
        EventNote.select(EventNote, Event.label, Event.start_time)
        .join(Event, on=(EventNote.event_id == Event.id), attr="event")
        .where(EventNote.camera << allowed_cameras)
        .order_by(EventNote.updated_at.desc())
    )

    if search:
        query = query.where(EventNote.notes.contains(search))

    results: list[dict[str, Any]] = []
    wanted = normalize_tags([tag])[0] if tag and normalize_tags([tag]) else None

    # tags are a JSON list, so filtering by tag happens here
    for note in query.iterator():
        if wanted and wanted not in (note.tags or []):
            continue

        entry = _note_dict(note.event_id, note)
        entry["camera"] = note.camera
        entry["label"] = note.event.label
        entry["start_time"] = note.event.start_time
        results.append(entry)

        if len(results) >= max(1, min(limit, 1000)):
            break

    return JSONResponse(content=results)


@notes_router.get(
    "/events/notes/tags",
    dependencies=[Depends(allow_any_authenticated())],
    summary="List tags in use",
)
def list_event_tags(
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """List every tag in use on visible cameras, with how often it is used."""
    counts: dict[str, int] = {}

    for note in (
        EventNote.select(EventNote.tags)
        .where(EventNote.camera << allowed_cameras)
        .iterator()
    ):
        for tag in note.tags or []:
            counts[tag] = counts.get(tag, 0) + 1

    return JSONResponse(
        content=[
            {"tag": tag, "count": count}
            for tag, count in sorted(
                counts.items(), key=lambda item: (-item[1], item[0])
            )
        ]
    )


@notes_router.get(
    "/events/{event_id}/notes",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Get a tracked object's notes and tags",
)
async def get_event_notes(request: Request, event_id: str) -> JSONResponse:
    try:
        event: Event = Event.get(Event.id == event_id)
    except DoesNotExist:
        return _not_found(event_id)

    await require_camera_access(event.camera, request=request)
    return JSONResponse(
        content=_note_dict(
            event_id, EventNote.get_or_none(EventNote.event_id == event_id)
        )
    )


@notes_router.put(
    "/events/{event_id}/notes",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Set a tracked object's notes and tags",
)
async def set_event_notes(
    request: Request, event_id: str, body: EventNoteBody
) -> JSONResponse:
    """Set notes and tags. Clearing both removes the record."""
    try:
        event: Event = Event.get(Event.id == event_id)
    except DoesNotExist:
        return _not_found(event_id)

    await require_camera_access(event.camera, request=request)
    user = await get_current_user(request)
    username = user.get("username") if isinstance(user, dict) else None

    note = EventNote.get_or_none(EventNote.event_id == event_id)
    notes = body.notes if body.notes is not None else (note.notes if note else "")
    tags = (
        normalize_tags(body.tags)
        if body.tags is not None
        else (note.tags if note else [])
    )
    notes = notes.strip()

    if not notes and not tags:
        EventNote.delete().where(EventNote.event_id == event_id).execute()
        return JSONResponse(content=_note_dict(event_id, None))

    now = datetime.datetime.now().timestamp()
    EventNote.insert(
        event_id=event_id,
        camera=event.camera,
        notes=notes,
        tags=tags,
        updated_by=username,
        updated_at=now,
    ).on_conflict(
        conflict_target=[EventNote.event_id],
        update={
            EventNote.notes: notes,
            EventNote.tags: tags,
            EventNote.updated_by: username,
            EventNote.updated_at: now,
        },
    ).execute()

    return JSONResponse(
        content=_note_dict(event_id, EventNote.get(EventNote.event_id == event_id))
    )


# ---- household helpers ----------------------------------------------------


def _monitor_or_error() -> HouseholdMonitor | JSONResponse:
    monitor = get_monitor()

    if monitor is None:
        return JSONResponse(
            content={"success": False, "message": "Household monitor is not running"},
            status_code=503,
        )

    return monitor


@router.get(
    "/household/status",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Household helper status",
)
def household_status() -> JSONResponse:
    """Offline cameras, tamper signs, mail, and bin night state."""
    monitor = _monitor_or_error()

    if isinstance(monitor, JSONResponse):
        return monitor

    return JSONResponse(content=monitor.status())


@router.post(
    "/household/mail/collected",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Mark the mail as collected",
)
def mail_collected() -> JSONResponse:
    monitor = _monitor_or_error()

    if isinstance(monitor, JSONResponse):
        return monitor

    if not monitor.mark_mail_collected():
        return JSONResponse(
            content={"success": False, "message": "Mail alerts are not enabled"},
            status_code=400,
        )

    return JSONResponse(content={"success": True, "message": "Mail marked collected"})


@router.post(
    "/household/bins/out",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Mark tonight's bins as out",
)
def bins_out() -> JSONResponse:
    """Stop tonight's bin reminders."""
    monitor = _monitor_or_error()

    if isinstance(monitor, JSONResponse):
        return monitor

    if monitor.bins is None:
        return JSONResponse(
            content={"success": False, "message": "Bin night is not enabled"},
            status_code=400,
        )

    if monitor.mark_bins_out() is None:
        return JSONResponse(
            content={"success": False, "message": "No bins are collected tomorrow"},
            status_code=400,
        )

    return JSONResponse(content={"success": True, "message": "Bins marked as out"})


@router.post(
    "/household/tamper/{camera}/reset",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Forget a camera's tamper reference view",
)
def reset_tamper(request: Request, camera: str) -> JSONResponse:
    """Clear tamper alerts and capture a new reference, for example after
    moving a camera on purpose."""
    if camera not in request.app.frigate_config.cameras:
        return JSONResponse(
            content={"success": False, "message": f"Camera {camera} not found"},
            status_code=404,
        )

    monitor = _monitor_or_error()

    if isinstance(monitor, JSONResponse):
        return monitor

    if not monitor.reset_tamper(camera):
        return JSONResponse(
            content={
                "success": False,
                "message": f"Camera {camera} has no tamper checks yet",
            },
            status_code=400,
        )

    return JSONResponse(
        content={"success": True, "message": f"Tamper reference reset for {camera}"}
    )
