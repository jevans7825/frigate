"""Expiring public links to one recorded clip (fork addition).

A link's id is a random token, so knowing the link is what grants access.
The clip is rendered to its own file when the link is made, so it plays
even after the recordings it came from expire, and it is deleted when the
link expires or is revoked.
"""

import datetime
import logging
import os
import secrets
import threading

from frigate.config import FrigateConfig
from frigate.const import CLIPS_DIR
from frigate.models import ShareLink
from frigate.video_tools.clips import render_clip, ts

logger = logging.getLogger(__name__)

SHARE_DIR = os.path.join(CLIPS_DIR, "share")
TOKEN_BYTES = 24

# a render per link at a time; a second viewer waits for the first render
_render_locks: dict[str, threading.Lock] = {}
_render_locks_guard = threading.Lock()


class ShareLinkError(ValueError):
    """A share link request that breaks a configured limit."""


def clip_path(link_id: str) -> str:
    """Where a link's rendered clip lives."""
    return os.path.join(SHARE_DIR, f"{link_id}.mp4")


def new_token() -> str:
    """A url safe random token for a new link."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def is_valid_token(token: str) -> bool:
    """Cheap shape check so junk never reaches the database."""
    return 16 <= len(token) <= 64 and all(c.isalnum() or c in "-_" for c in token)


def create_link(
    config: FrigateConfig,
    camera: str,
    start: float,
    end: float,
    expires_hours: int | None,
    title: str,
    created_by: str | None,
    now: float | None = None,
) -> ShareLink:
    """Validate and store a new share link. Raises ShareLinkError on bad input."""
    settings = config.video_tools.share_links

    if not settings.enabled:
        raise ShareLinkError("Share links are turned off")

    if end <= start:
        raise ShareLinkError("The clip must end after it starts")

    if end - start > settings.max_clip_seconds:
        raise ShareLinkError(
            f"Shared clips can be at most {settings.max_clip_seconds} seconds"
        )

    hours = expires_hours or settings.default_expiry_hours

    if hours < 1 or hours > settings.max_expiry_hours:
        raise ShareLinkError(
            f"Links can last between 1 and {settings.max_expiry_hours} hours"
        )

    now = now if now is not None else datetime.datetime.now().timestamp()
    link = ShareLink.create(
        id=new_token(),
        camera=camera,
        start_time=start,
        end_time=end,
        title=title.strip()[:100],
        created_by=created_by,
        created_at=now,
        expires_at=now + hours * 3600,
        views=0,
    )
    return link


def get_active_link(token: str, now: float | None = None) -> ShareLink | None:
    """The link for a token, or None if it is unknown or expired."""
    if not is_valid_token(token):
        return None

    now = now if now is not None else datetime.datetime.now().timestamp()
    link: ShareLink | None = (
        ShareLink.select()
        .where(ShareLink.id == token, ShareLink.expires_at > now)
        .first()
    )
    return link


def ensure_clip(config: FrigateConfig, link: ShareLink) -> str | None:
    """Render the link's clip if it isn't on disk yet. Returns its path."""
    path = clip_path(link.id)

    with _render_locks_guard:
        lock = _render_locks.setdefault(link.id, threading.Lock())

    with lock:
        if os.path.exists(path):
            return path

        os.makedirs(SHARE_DIR, exist_ok=True)

        if not render_clip(
            config.ffmpeg,
            link.camera,
            ts(link.start_time),
            ts(link.end_time),
            path,
        ):
            return None

    return path


def render_in_background(config: FrigateConfig, link: ShareLink) -> None:
    """Start rendering a new link's clip so the first viewer doesn't wait."""
    threading.Thread(
        target=ensure_clip,
        args=(config, link),
        name=f"share_render_{link.id[:6]}",
        daemon=True,
    ).start()


def delete_link(link_id: str) -> bool:
    """Remove a link and its clip. Returns False if there was no such link."""
    deleted = int(ShareLink.delete().where(ShareLink.id == link_id).execute())
    _remove_clip(link_id)
    return deleted > 0


def cleanup_expired(now: float | None = None) -> int:
    """Delete expired links and their clips. Returns how many were removed."""
    now = now if now is not None else datetime.datetime.now().timestamp()
    expired = [
        link.id
        for link in ShareLink.select(ShareLink.id).where(ShareLink.expires_at <= now)
    ]

    for link_id in expired:
        delete_link(link_id)

    # clips whose row is gone, for example after a crash mid delete
    if os.path.isdir(SHARE_DIR):
        known = {link.id for link in ShareLink.select(ShareLink.id)}

        for name in os.listdir(SHARE_DIR):
            stem = name.split(".")[0]

            if stem not in known:
                _remove_clip(stem, name)

    return len(expired)


def _remove_clip(link_id: str, file_name: str | None = None) -> None:
    path = os.path.join(SHARE_DIR, file_name) if file_name else clip_path(link_id)

    try:
        os.unlink(path)
    except FileNotFoundError:
        pass

    with _render_locks_guard:
        _render_locks.pop(link_id, None)
