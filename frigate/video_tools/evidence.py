"""Evidence packs: one zip with the clips, snapshots, and facts of an incident.

A pack holds the video of every chosen camera for the time range, a
snapshot of each tracked object, a metadata file, and a SHA256SUMS file so
anyone who receives the pack can check that nothing in it was changed.
"""

import datetime
import hashlib
import json
import logging
import os
import tempfile
import zipfile
from dataclasses import dataclass, field
from typing import Any

from frigate.config import FrigateConfig
from frigate.const import CACHE_DIR
from frigate.models import Event, EventNote, ReviewSegment
from frigate.util.file import get_event_snapshot_bytes
from frigate.video_tools.clips import local_timezone, render_clip, ts

logger = logging.getLogger(__name__)

README = """Frigate evidence pack
=====================

This pack was made by Frigate NVR on {created}.

What is inside
--------------
clips/       Video of each camera for the time range, copied from the
             original recordings without re-encoding.
snapshots/   The best snapshot of each tracked object, with its box and
             the time it was taken drawn on the image.
incident.json  The cameras, times, objects, zones, and notes for the
             incident, in machine readable form.
SHA256SUMS   A SHA-256 checksum of every other file in the pack.

Checking the pack
-----------------
On Linux or macOS, open a terminal in the unzipped folder and run:

    sha256sum -c SHA256SUMS      (Linux)
    shasum -a 256 -c SHA256SUMS  (macOS)

Every line should end in OK. A file that fails was changed after the pack
was made.

Times
-----
Times are given in {timezone} and as Unix timestamps (seconds since
1970-01-01 UTC).
"""


@dataclass
class EvidenceRequest:
    """What goes in a pack."""

    cameras: list[str]
    start: float
    end: float
    title: str = ""
    review: ReviewSegment | None = None
    event_ids: list[str] = field(default_factory=list)


def _iso(value: Any, tz: datetime.tzinfo) -> str | None:
    if value is None:
        return None

    return datetime.datetime.fromtimestamp(ts(value), tz).isoformat(timespec="seconds")


def _frigate_version() -> str:
    try:
        from frigate.version import VERSION
    except ImportError:
        return "unknown"

    return VERSION


def _event_record(event: Event, tz: datetime.tzinfo) -> dict[str, Any]:
    note = EventNote.get_or_none(EventNote.event_id == event.id)
    data = event.data or {}
    return {
        "id": event.id,
        "camera": event.camera,
        "label": event.label,
        "sub_label": event.sub_label,
        "score": data.get("top_score") or data.get("score"),
        "zones": event.zones or [],
        "start_time": event.start_time,
        "end_time": event.end_time,
        "start": _iso(event.start_time, tz),
        "end": _iso(event.end_time, tz),
        "notes": note.notes if note else "",
        "tags": (note.tags or []) if note else [],
    }


def collect_events(request: EvidenceRequest) -> list[Event]:
    """The tracked objects that belong in the pack."""
    if request.event_ids:
        ids = request.event_ids
    elif request.review is not None:
        ids = list((request.review.data or {}).get("detections", []))
    else:
        ids = []

    if ids:
        return list(Event.select().where(Event.id << ids).order_by(Event.start_time))

    # an arbitrary range takes every object seen on its cameras during it
    return list(
        Event.select()
        .where(
            Event.camera << request.cameras,
            Event.start_time < request.end,
            (Event.end_time.is_null()) | (Event.end_time > request.start),
        )
        .order_by(Event.start_time)
        .limit(200)
    )


def build_metadata(
    config: FrigateConfig,
    request: EvidenceRequest,
    events: list[Event],
    clips: dict[str, str | None],
    created: float,
) -> dict[str, Any]:
    """The incident.json contents."""
    tz = local_timezone(config)
    review = request.review
    review_info = None

    if review is not None:
        data = review.data or {}
        review_info = {
            "id": review.id,
            "camera": review.camera,
            "severity": review.severity,
            "start_time": review.start_time,
            "end_time": review.end_time,
            "objects": data.get("objects", []),
            "audio": data.get("audio", []),
            "zones": data.get("zones", []),
            "sub_labels": data.get("sub_labels", []),
        }

    return {
        "title": request.title,
        "created": _iso(created, tz),
        "created_time": created,
        "timezone": str(tz),
        "frigate_version": _frigate_version(),
        "start": _iso(request.start, tz),
        "end": _iso(request.end, tz),
        "start_time": request.start,
        "end_time": request.end,
        "cameras": [
            {"name": camera, "clip": clips.get(camera)} for camera in request.cameras
        ],
        "review": review_info,
        "objects": [_event_record(event, tz) for event in events],
    }


def build_pack(config: FrigateConfig, request: EvidenceRequest) -> str | None:
    """Build the zip in the cache and return its path, or None if empty.

    The caller deletes the file once it has been sent.
    """
    created = datetime.datetime.now().timestamp()
    tz = local_timezone(config)
    os.makedirs(CACHE_DIR, exist_ok=True)
    work_dir = tempfile.mkdtemp(prefix="fork_evidence_", dir=CACHE_DIR)
    fd, zip_path = tempfile.mkstemp(prefix="evidence_", suffix=".zip", dir=CACHE_DIR)
    os.close(fd)
    checksums: list[tuple[str, str]] = []

    try:
        clips: dict[str, str | None] = {}

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:

            def add_bytes(name: str, data: bytes, compress: bool = True) -> None:
                archive.writestr(
                    name,
                    data,
                    compress_type=zipfile.ZIP_DEFLATED
                    if compress
                    else zipfile.ZIP_STORED,
                )
                checksums.append((hashlib.sha256(data).hexdigest(), name))

            for camera in request.cameras:
                clip_file = os.path.join(work_dir, f"{camera}.mp4")

                if not render_clip(
                    config.ffmpeg, camera, request.start, request.end, clip_file
                ):
                    clips[camera] = None
                    continue

                name = f"clips/{camera}.mp4"
                digest = hashlib.sha256()

                with open(clip_file, "rb") as clip:
                    for chunk in iter(lambda: clip.read(1024 * 1024), b""):
                        digest.update(chunk)

                # video is already compressed, so it is stored as is
                archive.write(clip_file, name, compress_type=zipfile.ZIP_STORED)
                checksums.append((digest.hexdigest(), name))
                clips[camera] = name
                os.unlink(clip_file)

            events = collect_events(request)

            for event in events:
                image, _ = get_event_snapshot_bytes(
                    event, ext="jpg", timestamp=True, bounding_box=True
                )

                if image:
                    add_bytes(f"snapshots/{event.id}.jpg", image, compress=False)

            if not any(clips.values()) and not events:
                return None

            metadata = build_metadata(config, request, events, clips, created)
            add_bytes(
                "incident.json", json.dumps(metadata, indent=2, default=str).encode()
            )
            add_bytes(
                "README.txt",
                README.format(created=_iso(created, tz), timezone=str(tz)).encode(),
            )
            archive.writestr(
                "SHA256SUMS",
                "".join(f"{digest}  {name}\n" for digest, name in checksums),
            )

        return zip_path
    except Exception:
        logger.exception("Failed to build evidence pack")
        _unlink(zip_path)
        return None
    finally:
        for name in os.listdir(work_dir):
            _unlink(os.path.join(work_dir, name))

        os.rmdir(work_dir)

        if zip_path and not _zip_complete(zip_path, checksums):
            _unlink(zip_path)


def _zip_complete(path: str, checksums: list[tuple[str, str]]) -> bool:
    return os.path.exists(path) and len(checksums) > 0


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
