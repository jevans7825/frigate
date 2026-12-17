"""Video and clip tool APIs (fork additions).

Share links, evidence packs, highlight reels, audio review, and frame
enhancement. The /share/ routes are public on purpose: the random token in
the link is what grants access, and nginx serves them without a login.
"""

import datetime
import html
import logging
import os
import threading
from dataclasses import asdict
from typing import Annotated, Any

import cv2
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from peewee import DoesNotExist
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from frigate.api.auth import (
    allow_any_authenticated,
    allow_public,
    get_allowed_cameras_for_filter,
    get_current_user,
    require_camera_access,
    require_role,
)
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig
from frigate.const import CACHE_DIR
from frigate.models import Recordings, ReviewSegment, ShareLink
from frigate.util.recording_coverage import recording_overlap
from frigate.video_tools import audio as audio_review
from frigate.video_tools.clips import local_timezone, render_clip
from frigate.video_tools.enhance import (
    EnhanceOptions,
    EnhanceResult,
    enhance_frames,
    read_frames,
)
from frigate.video_tools.evidence import EvidenceRequest, build_pack
from frigate.video_tools.highlights import build_reel, reel_request
from frigate.video_tools.plate_reader import match_known, request_reads, vote
from frigate.video_tools.share import (
    ShareLinkError,
    create_link,
    delete_link,
    ensure_clip,
    get_active_link,
    render_in_background,
)
from frigate.video_tools.straighten import straighten

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.video_tools])

MAX_EVIDENCE_SECONDS = 30 * 60
MAX_AUDIO_SECONDS = 30 * 60
MAX_AUDIO_REVIEW_SECONDS = 2 * 24 * 3600


def _error(message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        content={"success": False, "message": message}, status_code=status_code
    )


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _safe_name(value: str) -> str:
    keep = "".join(c if c.isalnum() or c in "-_" else "_" for c in value)
    return keep.strip("_")[:60] or "frigate"


def _username(request: Request) -> str | None:
    user = request.headers.get("remote-user")
    return user if user and user != "anonymous" else None


# Enhance


class EnhanceQuery(BaseModel):
    """Query parameters shared by the enhance and read text routes."""

    x: float = Field(0.0, ge=0, le=1)
    y: float = Field(0.0, ge=0, le=1)
    w: float = Field(1.0, gt=0, le=1)
    h: float = Field(1.0, gt=0, le=1)
    scale: float = Field(2.0, ge=1, le=4)
    denoise: bool = True
    sharpen: float = Field(1.0, ge=0, le=3)
    contrast: bool = True
    stack: int = Field(1, ge=1, le=15)
    straighten: bool = False
    ai: bool = False


def _enhance_recording(
    config: FrigateConfig, camera_name: str, frame_time: float, query: EnhanceQuery
) -> EnhanceResult | JSONResponse:
    """Read the frames around a time and enhance them, or an error response."""
    if camera_name not in config.cameras:
        return _error("Camera not found", 404)

    recording = (
        Recordings.select(Recordings.path, Recordings.start_time)
        .where(recording_overlap(frame_time, frame_time))
        .where(Recordings.camera == camera_name)
        .order_by(Recordings.stream_type.asc(), Recordings.start_time.desc())
        .first()
    )

    if recording is None:
        return _error(f"Recording not found at {frame_time}", 404)

    frames = read_frames(
        config.ffmpeg,
        recording.path,
        frame_time - float(recording.start_time),
        query.stack,
    )

    if not frames:
        return _error(f"Unable to read a frame at {frame_time}", 404)

    return enhance_frames(frames, EnhanceOptions(**query.model_dump()))


@router.get(
    "/{camera_name}/recordings/{frame_time}/enhanced.jpg",
    dependencies=[Depends(require_camera_access)],
    summary="Enhance a recorded frame",
    description=(
        "Returns a recorded frame after cropping, upscaling, denoising, "
        "sharpening, and contrast lifting. Crop values are relative to the "
        "frame (0 to 1). stack combines several frames sampled a quarter "
        "second apart around the time, following the subject if it moves. "
        "straighten levels a tilted plate. ai upscales with an AI model that "
        "draws plausible detail. The X-Frames-Used, X-Frames-Total, and "
        "X-Enhance-AI headers describe the result."
    ),
)
def enhanced_frame(
    request: Request,
    camera_name: str,
    frame_time: float,
    query: Annotated[EnhanceQuery, Query()],
):
    config: FrigateConfig = request.app.frigate_config
    result = _enhance_recording(config, camera_name, frame_time, query)

    if isinstance(result, JSONResponse):
        return result

    ok, encoded = cv2.imencode(
        ".jpg", result.image, [int(cv2.IMWRITE_JPEG_QUALITY), 95]
    )

    if not ok:
        return _error("Unable to encode the enhanced frame", 500)

    return Response(
        encoded.tobytes(),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Frames-Used": str(result.used),
            "X-Frames-Total": str(result.total),
            "X-Enhance-AI": "true" if result.ai else "false",
        },
    )


@router.get(
    "/{camera_name}/recordings/{frame_time}/read_text",
    dependencies=[Depends(require_camera_access)],
    summary="Read a plate or text in a recorded frame",
    description=(
        "Enhances the boxed area like enhanced.jpg, then reads the text in "
        "each lined up frame with the license plate recognition models and "
        "votes on the result. Candidates that match a known plate carry its "
        "name. Needs license plate recognition turned on. AI upscaling is "
        "never used for reading, since it can invent letters."
    ),
)
def read_text(
    request: Request,
    camera_name: str,
    frame_time: float,
    query: Annotated[EnhanceQuery, Query()],
):
    config: FrigateConfig = request.app.frigate_config

    if not config.lpr.enabled:
        return JSONResponse(
            content={
                "success": False,
                "reason": "lpr_disabled",
                "message": "License plate recognition is turned off",
            },
            status_code=409,
        )

    # reading drawn-in detail would turn a guess into an answer
    query = query.model_copy(update={"ai": False})
    result = _enhance_recording(config, camera_name, frame_time, query)

    if isinstance(result, JSONResponse):
        return result

    images = [result.image] + [
        straighten(layer) if query.straighten else layer for layer in result.layers
    ]
    reads = request_reads(request.app.embeddings, camera_name, images)

    if reads is None:
        return JSONResponse(
            content={
                "success": False,
                "reason": "busy",
                "message": "The text reader is busy, try again",
            },
            status_code=503,
        )

    candidates = match_known(
        vote(reads), config.lpr.known_plates, max(config.lpr.match_distance, 1)
    )

    return JSONResponse(
        content={
            "success": True,
            "candidates": [asdict(c) for c in candidates],
            "frames_read": len(images),
            "frames_with_text": len(reads),
        }
    )


# Evidence packs


def _evidence_response(
    config: FrigateConfig, evidence: EvidenceRequest, file_base: str
) -> Response:
    zip_path = build_pack(config, evidence)

    if zip_path is None:
        return _error("No recordings or snapshots found for this time range", 404)

    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=f"{_safe_name(file_base)}.zip",
        background=BackgroundTask(_unlink, zip_path),
    )


def _other_cameras(
    config: FrigateConfig,
    main_camera: str,
    cameras: str | None,
    include_all: bool,
    allowed: list[str],
) -> list[str]:
    wanted: list[str] = [main_camera]

    if include_all:
        wanted += [c for c in config.cameras if c != main_camera]
    elif cameras:
        wanted += [c.strip() for c in cameras.split(",") if c.strip()]

    result: list[str] = []

    for camera in wanted:
        if camera in config.cameras and camera in allowed and camera not in result:
            result.append(camera)

    return result


@router.get(
    "/review/{review_id}/evidence.zip",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Download an evidence pack for a review item",
    description=(
        "A zip with the clip, object snapshots, notes, incident metadata, "
        "and a SHA256SUMS file. include_other_cameras adds the same time "
        "range from every other camera the user can see."
    ),
)
def review_evidence_pack(
    request: Request,
    review_id: str,
    include_other_cameras: bool = False,
    padding: int = Query(5, ge=0, le=120),
    before: int | None = Query(
        None, ge=0, le=900, description="Seconds before the item; overrides padding"
    ),
    after: int | None = Query(
        None, ge=0, le=900, description="Seconds after the item; overrides padding"
    ),
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
):
    config: FrigateConfig = request.app.frigate_config

    try:
        review = ReviewSegment.get(ReviewSegment.id == review_id)
    except DoesNotExist:
        return _error("Review item not found", 404)

    if review.camera not in allowed_cameras:
        return _error("Access denied to this camera", 403)

    start = float(review.start_time) - (padding if before is None else before)
    end = (
        float(review.end_time)
        if review.end_time is not None
        else datetime.datetime.now().timestamp()
    ) + (padding if after is None else after)

    if end - start > MAX_EVIDENCE_SECONDS:
        end = start + MAX_EVIDENCE_SECONDS

    cameras = _other_cameras(
        config, review.camera, None, include_other_cameras, allowed_cameras
    )
    day = datetime.datetime.fromtimestamp(start).strftime("%Y%m%d_%H%M%S")
    return _evidence_response(
        config,
        EvidenceRequest(
            cameras=cameras,
            start=start,
            end=end,
            title=f"{review.camera} {review.severity}",
            review=review,
        ),
        f"evidence_{review.camera}_{day}",
    )


@router.get(
    "/{camera_name}/start/{start_ts}/end/{end_ts}/evidence.zip",
    dependencies=[Depends(require_camera_access)],
    summary="Download an evidence pack for a time range",
    description=(
        "A zip with the clip of each chosen camera, object snapshots, notes, "
        "incident metadata, and a SHA256SUMS file. cameras is a comma "
        "separated list of extra cameras to include."
    ),
)
def range_evidence_pack(
    request: Request,
    camera_name: str,
    start_ts: float,
    end_ts: float,
    cameras: str | None = None,
    include_other_cameras: bool = False,
    title: str = Query("", max_length=100),
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
):
    config: FrigateConfig = request.app.frigate_config

    if camera_name not in config.cameras:
        return _error("Camera not found", 404)

    if end_ts <= start_ts or end_ts - start_ts > MAX_EVIDENCE_SECONDS:
        return _error(
            f"Choose a range of up to {MAX_EVIDENCE_SECONDS // 60} minutes", 400
        )

    camera_list = _other_cameras(
        config, camera_name, cameras, include_other_cameras, allowed_cameras
    )
    day = datetime.datetime.fromtimestamp(start_ts).strftime("%Y%m%d_%H%M%S")
    return _evidence_response(
        config,
        EvidenceRequest(cameras=camera_list, start=start_ts, end=end_ts, title=title),
        f"evidence_{camera_name}_{day}",
    )


# Audio review


@router.get(
    "/{camera_name}/audio/review",
    dependencies=[Depends(require_camera_access)],
    summary="Audio review data for a camera",
    description=(
        "Loudness per time bucket, loud periods above a threshold, and the "
        "review items that include an audio label, for a time range."
    ),
)
def audio_review_data(
    request: Request,
    camera_name: str,
    after: float,
    before: float,
    bucket: int = Query(60, ge=10, le=3600),
    threshold: int = Query(-30, ge=-100, le=0),
):
    if camera_name not in request.app.frigate_config.cameras:
        return _error("Camera not found", 404)

    if before <= after or before - after > MAX_AUDIO_REVIEW_SECONDS:
        return _error("Choose a range of up to two days", 400)

    loud = audio_review.loud_periods(camera_name, after, before, threshold)
    return JSONResponse(
        content={
            "camera": camera_name,
            "after": after,
            "before": before,
            "bucket": bucket,
            "timeline": audio_review.loudness_timeline(
                camera_name, after, before, bucket
            ),
            "loud": [
                {"start_time": p.start, "end_time": p.end, "peak": p.peak} for p in loud
            ],
            "sounds": audio_review.heard_sounds(camera_name, after, before),
        }
    )


@router.get(
    "/{camera_name}/start/{start_ts}/end/{end_ts}/audio.m4a",
    dependencies=[Depends(require_camera_access)],
    summary="Audio only clip",
    description="The recorded audio of a time range as an AAC (m4a) file.",
)
def audio_clip(
    request: Request,
    camera_name: str,
    start_ts: float,
    end_ts: float,
    download: bool = False,
):
    config: FrigateConfig = request.app.frigate_config

    if camera_name not in config.cameras:
        return _error("Camera not found", 404)

    if end_ts <= start_ts or end_ts - start_ts > MAX_AUDIO_SECONDS:
        return _error(f"Choose a range of up to {MAX_AUDIO_SECONDS // 60} minutes", 400)

    os.makedirs(CACHE_DIR, exist_ok=True)
    out_path = os.path.join(
        CACHE_DIR, f"fork_audio_{camera_name}_{os.urandom(4).hex()}.m4a"
    )

    if not render_clip(
        config.ffmpeg, camera_name, start_ts, end_ts, out_path, audio_only=True
    ):
        return _error("No recorded audio for this time range", 404)

    day = datetime.datetime.fromtimestamp(start_ts).strftime("%Y%m%d_%H%M%S")
    return FileResponse(
        out_path,
        media_type="audio/mp4",
        filename=f"{camera_name}_{day}.m4a" if download else None,
        background=BackgroundTask(_unlink, out_path),
    )


# Highlight reels


class HighlightReelBody(BaseModel):
    date: datetime.date = Field(description="The local day to build a reel for")
    severity: list[str] | None = Field(
        default=None, description="alert, detection, or both"
    )
    seconds_per_item: int | None = Field(default=None, ge=2, le=60)


@router.post(
    "/{camera_name}/highlights",
    dependencies=[Depends(require_camera_access)],
    summary="Build a highlight reel",
    description=(
        "Starts building a highlight reel of one camera's review items for a "
        "day. The reel appears on the Exports page when it is done."
    ),
)
def start_highlight_reel(request: Request, camera_name: str, body: HighlightReelBody):
    config: FrigateConfig = request.app.frigate_config

    if camera_name not in config.cameras:
        return _error("Camera not found", 404)

    severity = body.severity

    if severity is not None:
        severity = [s for s in severity if s in ("alert", "detection")]

        if not severity:
            return _error("Severity must be alert or detection", 400)

    reel = reel_request(
        config,
        camera_name,
        body.date,
        config.video_tools.highlights,
        severity=severity,
        seconds_per_item=body.seconds_per_item,
    )

    if (
        not ReviewSegment.select()
        .where(
            ReviewSegment.camera == camera_name,
            ReviewSegment.start_time >= reel.start,
            ReviewSegment.start_time < reel.end,
            ReviewSegment.severity << reel.severity,
        )
        .exists()
    ):
        return _error("No review items on that day", 404)

    def run() -> None:
        try:
            build_reel(config, reel)
        except Exception:
            logger.exception("Failed to build the %s highlight reel", camera_name)

    threading.Thread(target=run, name="highlight_reel", daemon=True).start()
    return JSONResponse(
        content={"success": True, "message": "Building the highlight reel"},
        status_code=202,
    )


# Share links


class ShareLinkBody(BaseModel):
    start_time: float
    end_time: float
    expires_hours: int | None = Field(default=None, ge=1)
    title: str = Field(default="", max_length=100)


def _link_dict(link: ShareLink) -> dict[str, Any]:
    return {
        "id": link.id,
        "camera": link.camera,
        "start_time": link.start_time,
        "end_time": link.end_time,
        "title": link.title,
        "created_by": link.created_by,
        "created_at": link.created_at,
        "expires_at": link.expires_at,
        "views": link.views,
        "path": f"api/share/{link.id}",
    }


@router.post(
    "/{camera_name}/share",
    dependencies=[Depends(require_camera_access)],
    summary="Create a share link",
    description=(
        "Creates an expiring link that plays one clip without a Frigate "
        "login. Anyone with the link can watch the clip until it expires."
    ),
)
def create_share_link(
    request: Request,
    camera_name: str,
    body: ShareLinkBody,
    current_user: dict = Depends(get_current_user),
):
    config: FrigateConfig = request.app.frigate_config

    if camera_name not in config.cameras:
        return _error("Camera not found", 404)

    username = current_user.get("username") if isinstance(current_user, dict) else None

    try:
        link = create_link(
            config,
            camera_name,
            body.start_time,
            body.end_time,
            body.expires_hours,
            body.title,
            username if username != "anonymous" else None,
        )
    except ShareLinkError as err:
        return _error(str(err), 400)

    render_in_background(config, link)
    return JSONResponse(content=_link_dict(link))


@router.get(
    "/share_links",
    dependencies=[Depends(require_role(["admin"]))],
    summary="List active share links",
)
def list_share_links():
    now = datetime.datetime.now().timestamp()
    links = (
        ShareLink.select()
        .where(ShareLink.expires_at > now)
        .order_by(ShareLink.created_at.desc())
    )
    return JSONResponse(content=[_link_dict(link) for link in links])


@router.delete(
    "/share_links/{link_id}",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Revoke a share link",
)
def revoke_share_link(link_id: str):
    if not delete_link(link_id):
        return _error("Share link not found", 404)

    return JSONResponse(content={"success": True})


SHARE_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{title}</title>
<style>
  body {{ margin: 0; background: #0b0b0c; color: #e8e8ea;
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }}
  main {{ max-width: 1100px; margin: 0 auto; padding: 16px; }}
  h1 {{ font-size: 1.2rem; font-weight: 600; margin: 8px 0 4px; }}
  p {{ color: #a0a0a8; font-size: 0.9rem; margin: 4px 0 12px; }}
  video {{ width: 100%; max-height: 80vh; background: #000; border-radius: 8px; }}
  a {{ color: #8ab4f8; }}
</style>
</head>
<body>
<main>
  <h1>{title}</h1>
  <p>Recorded {recorded}. This link stops working {expires}.</p>
  <video controls playsinline preload="metadata" src="{video}"></video>
  <p><a href="{video}?download=true">Download the clip</a></p>
</main>
</body>
</html>
"""

EXPIRED_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>Link expired</title>
<style>body { margin: 0; background: #0b0b0c; color: #e8e8ea;
font-family: system-ui, sans-serif; display: grid; place-items: center;
height: 100vh; }</style></head>
<body><p>This clip link has expired or was removed.</p></body></html>
"""


def _local_time(config: FrigateConfig, ts: float) -> str:
    moment = datetime.datetime.fromtimestamp(float(ts), local_timezone(config))
    return moment.strftime("%b %-d, %Y at %-I:%M %p %Z").strip()


@router.get(
    "/share/{token}",
    dependencies=[Depends(allow_public())],
    summary="Shared clip page",
    description="A public page that plays a shared clip. No login is needed.",
    response_class=HTMLResponse,
)
def share_page(request: Request, token: str):
    link = get_active_link(token)

    if link is None:
        return HTMLResponse(EXPIRED_PAGE, status_code=404)

    config: FrigateConfig = request.app.frigate_config
    title = link.title or f"{link.camera.replace('_', ' ').title()} clip"
    page = SHARE_PAGE.format(
        title=html.escape(title),
        recorded=html.escape(_local_time(config, link.start_time)),
        expires=html.escape(_local_time(config, link.expires_at)),
        video=f"{html.escape(token)}/video.mp4",
    )
    # the page url ends in the token, so this relative link resolves to
    # /api/share/<token>/video.mp4 whatever the base path is
    return HTMLResponse(
        page,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.get(
    "/share/{token}/video.mp4",
    dependencies=[Depends(allow_public())],
    summary="Shared clip video",
    description="The video of a shared clip. No login is needed.",
)
def share_video(request: Request, token: str, download: bool = False):
    link = get_active_link(token)

    if link is None:
        return _error("This link has expired or was removed", 404)

    path = ensure_clip(request.app.frigate_config, link)

    if path is None:
        return _error("The recording for this clip is no longer available", 404)

    # count a view once per page load, not per range request
    if request.headers.get("range", "bytes=0-").startswith("bytes=0-"):
        ShareLink.update(views=ShareLink.views + 1).where(
            ShareLink.id == link.id
        ).execute()

    day = datetime.datetime.fromtimestamp(float(link.start_time)).strftime(
        "%Y%m%d_%H%M%S"
    )
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"{_safe_name(link.camera)}_{day}.mp4" if download else None,
        headers={"Cache-Control": "private, no-store"},
    )
