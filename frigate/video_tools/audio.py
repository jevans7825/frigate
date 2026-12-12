"""Audio review: a loudness timeline and the sounds Frigate heard (fork addition).

Loudness comes from the average dBFS that the recording maintainer stores on
each recording segment. Heard sounds come from review items whose data has
audio labels (for example speech, bark, or glass breaking).
"""

from dataclasses import dataclass
from typing import Any

from frigate.models import Recordings, ReviewSegment
from frigate.video_tools.clips import ts

# dBFS runs from about -90 (silence) to 0 (full scale); a segment the
# maintainer saw no audio for stores 0, which means "no level", not "loud"
NO_LEVEL = 0


@dataclass(frozen=True)
class LoudPeriod:
    start: float
    end: float
    peak: int


def loudness_timeline(
    camera: str, after: float, before: float, bucket_seconds: int
) -> list[dict[str, Any]]:
    """Loudest level in each time bucket, for a bar chart."""
    rows = (
        Recordings.select(Recordings.start_time, Recordings.end_time, Recordings.dBFS)
        .where(
            Recordings.camera == camera,
            Recordings.start_time < before,
            Recordings.end_time > after,
            Recordings.dBFS.is_null(False),
            Recordings.dBFS != NO_LEVEL,
        )
        .order_by(Recordings.start_time.asc())
    )
    buckets: dict[int, int] = {}

    for row in rows:
        key = int((ts(row.start_time) - after) // bucket_seconds)
        buckets[key] = max(buckets.get(key, -120), int(row.dBFS or NO_LEVEL))

    return [
        {"time": after + key * bucket_seconds, "dBFS": level}
        for key, level in sorted(buckets.items())
    ]


def loud_periods(
    camera: str, after: float, before: float, threshold: int, gap: float = 15.0
) -> list[LoudPeriod]:
    """Spans where the level was at or above the threshold, merged across gaps."""
    rows = (
        Recordings.select(Recordings.start_time, Recordings.end_time, Recordings.dBFS)
        .where(
            Recordings.camera == camera,
            Recordings.start_time < before,
            Recordings.end_time > after,
            Recordings.dBFS.is_null(False),
            Recordings.dBFS != NO_LEVEL,
            Recordings.dBFS >= threshold,
        )
        .order_by(Recordings.start_time.asc())
    )
    periods: list[LoudPeriod] = []

    for row in rows:
        start, end, level = (
            ts(row.start_time),
            ts(row.end_time),
            int(row.dBFS or NO_LEVEL),
        )

        if periods and start - periods[-1].end <= gap:
            last = periods[-1]
            periods[-1] = LoudPeriod(
                last.start, max(end, last.end), max(level, last.peak)
            )
        else:
            periods.append(LoudPeriod(start, end, level))

    return periods


def heard_sounds(camera: str, after: float, before: float) -> list[dict[str, Any]]:
    """Review items on a camera that include an audio label."""
    items = (
        ReviewSegment.select()
        .where(
            ReviewSegment.camera == camera,
            ReviewSegment.start_time < before,
            (ReviewSegment.end_time.is_null()) | (ReviewSegment.end_time > after),
        )
        .order_by(ReviewSegment.start_time.desc())
    )
    sounds = []

    for item in items:
        labels = (item.data or {}).get("audio") or []

        if not labels:
            continue

        sounds.append(
            {
                "id": item.id,
                "camera": item.camera,
                "start_time": item.start_time,
                "end_time": item.end_time,
                "severity": item.severity,
                "labels": labels,
                "objects": (item.data or {}).get("objects", []),
            }
        )

    return sounds
