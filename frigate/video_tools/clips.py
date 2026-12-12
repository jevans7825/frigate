"""Render recorded video into standalone files with ffmpeg (fork addition)."""

import datetime
import logging
import os
import subprocess as sp
import tempfile
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from frigate.config import FfmpegConfig, FrigateConfig
from frigate.const import CACHE_DIR, STREAM_TYPE_MAIN, STREAM_TYPE_SUB
from frigate.models import Recordings
from frigate.util.recording_coverage import recording_overlap

logger = logging.getLogger(__name__)

# rendering a clip only remuxes, so even long clips finish quickly; the
# timeout stops a stuck ffmpeg from holding a worker thread forever
RENDER_TIMEOUT = 600


def local_timezone(config: FrigateConfig) -> datetime.tzinfo:
    """The UI timezone if one is set, otherwise the server's local zone."""
    if config.ui.timezone:
        try:
            return ZoneInfo(config.ui.timezone)
        except ZoneInfoNotFoundError:
            logger.warning("Unknown timezone %s, using local time", config.ui.timezone)

    return datetime.datetime.now().astimezone().tzinfo or datetime.UTC


def ts(value: Any) -> float:
    """A peewee DateTimeField value as a float timestamp.

    Frigate stores these fields as epoch floats, but the type stubs say
    datetime, so reads go through here.
    """
    return float(value)


@dataclass(frozen=True)
class Window:
    """A wall clock time range on one camera."""

    camera: str
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass(frozen=True)
class PlaylistEntry:
    """One concat demuxer entry: a segment file with optional trim points."""

    path: str
    inpoint: float | None
    outpoint: float | None


def find_segments(camera: str, start: float, end: float) -> list[Recordings]:
    """Recording segments that overlap a range, from one stream only.

    The main stream is preferred. The sub stream is used only when the main
    stream has nothing for the range, because one concat must never mix
    streams with different resolutions.
    """
    for stream_type in (STREAM_TYPE_MAIN, STREAM_TYPE_SUB):
        rows = list(
            Recordings.select(
                Recordings.path,
                Recordings.start_time,
                Recordings.end_time,
                Recordings.stream_type,
            )
            .where(recording_overlap(start, end))
            .where(Recordings.camera == camera)
            .where(Recordings.stream_type == stream_type)
            .order_by(Recordings.start_time.asc())
        )

        if rows:
            return rows

    return []


def playlist_entries(
    segments: list[Recordings], start: float, end: float
) -> list[PlaylistEntry]:
    """Concat entries that cover [start, end] from the given segments."""
    entries: list[PlaylistEntry] = []

    for segment in segments:
        seg_start = ts(segment.start_time)
        seg_end = ts(segment.end_time)

        if seg_end <= start or seg_start >= end:
            continue

        inpoint = round(start - seg_start, 3) if seg_start < start else None
        outpoint = round(end - seg_start, 3) if seg_end > end else None
        entries.append(PlaylistEntry(segment.path, inpoint, outpoint))

    return entries


def write_playlist(entries: list[PlaylistEntry]) -> str:
    """Write a concat demuxer playlist to the cache and return its path."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="fork_clip_", suffix=".txt", dir=CACHE_DIR)

    with os.fdopen(fd, "w") as playlist:
        for entry in entries:
            # concat playlists quote paths with single quotes
            escaped = entry.path.replace("'", "'\\''")
            playlist.write(f"file '{escaped}'\n")

            if entry.inpoint is not None:
                playlist.write(f"inpoint {entry.inpoint}\n")

            if entry.outpoint is not None:
                playlist.write(f"outpoint {entry.outpoint}\n")

    return path


def build_ffmpeg_command(
    ffmpeg: FfmpegConfig, playlist_path: str, out_path: str, audio_only: bool
) -> list[str]:
    """The ffmpeg command that turns a concat playlist into one file."""
    cmd = [
        ffmpeg.ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-protocol_whitelist",
        "pipe,file",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        playlist_path,
    ]

    if audio_only:
        # camera audio is often pcm or g711, which mp4 audio files can't
        # hold, so audio is always encoded to aac
        cmd += ["-vn", "-c:a", "aac", "-b:a", "96k"]
    else:
        cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]

    cmd += ["-movflags", "+faststart", "-f", "mp4", out_path]
    return cmd


def render_entries(
    ffmpeg: FfmpegConfig,
    entries: list[PlaylistEntry],
    out_path: str,
    audio_only: bool = False,
) -> bool:
    """Render concat entries into one mp4 file. Returns True on success."""
    if not entries:
        return False

    playlist_path = write_playlist(entries)
    tmp_path = f"{out_path}.part"

    try:
        cmd = build_ffmpeg_command(ffmpeg, playlist_path, tmp_path, audio_only)

        try:
            process = sp.run(cmd, capture_output=True, timeout=RENDER_TIMEOUT)
        except sp.TimeoutExpired:
            logger.error("Timed out rendering %s", out_path)
            return False
        except OSError:
            logger.exception("Unable to run ffmpeg to render %s", out_path)
            return False

        if process.returncode != 0 or not os.path.exists(tmp_path):
            logger.error(
                "Failed to render %s: %s",
                out_path,
                process.stderr.decode(errors="ignore").strip()[-1000:],
            )
            return False

        os.replace(tmp_path, out_path)
        return True
    finally:
        for path in (playlist_path, tmp_path):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass


def render_clip(
    ffmpeg: FfmpegConfig,
    camera: str,
    start: float,
    end: float,
    out_path: str,
    audio_only: bool = False,
) -> bool:
    """Render one camera's recordings for [start, end] into an mp4 file."""
    segments = find_segments(camera, start, end)
    return render_entries(
        ffmpeg, playlist_entries(segments, start, end), out_path, audio_only
    )


def render_windows(
    ffmpeg: FfmpegConfig, camera: str, windows: list[Window], out_path: str
) -> bool:
    """Render several time windows of one camera back to back into one mp4."""
    if not windows:
        return False

    # one lookup for the whole span keeps every window on the same stream
    segments = find_segments(camera, windows[0].start, windows[-1].end)
    entries: list[PlaylistEntry] = []

    for window in windows:
        entries.extend(playlist_entries(segments, window.start, window.end))

    return render_entries(ffmpeg, entries, out_path)


def merge_windows(windows: list[Window], gap: float = 1.0) -> list[Window]:
    """Sort windows and merge ones on the same camera that overlap or touch."""
    merged: list[Window] = []

    for window in sorted(windows, key=lambda w: (w.start, w.camera)):
        if window.duration <= 0:
            continue

        if (
            merged
            and merged[-1].camera == window.camera
            and window.start <= merged[-1].end + gap
        ):
            last = merged[-1]
            merged[-1] = Window(last.camera, last.start, max(last.end, window.end))
        else:
            merged.append(window)

    return merged
