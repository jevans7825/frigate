"""Zone occupancy: live object counts per zone and their history."""

from dataclasses import dataclass, field
from typing import Any

# (camera, zone, label)
CountKey = tuple[str, str, str]


@dataclass
class OccupancyRow:
    """One history step for one zone and label, ready to store."""

    camera: str
    zone: str
    label: str
    bucket: float
    max_count: int
    avg_count: float


@dataclass
class _Bucket:
    start: float
    samples: int = 0
    sums: dict[CountKey, int] = field(default_factory=dict)
    maxes: dict[CountKey, int] = field(default_factory=dict)


def count_zones(
    camera: str, objects: list[dict[str, Any]], labels: list[str]
) -> dict[CountKey, int]:
    """Count a camera's tracked objects in each zone they are in.

    Args:
        camera: The camera the objects are on
        objects: Tracked objects with label, current_zones and false_positive
        labels: Labels to count, or empty to count every label

    Returns:
        Non-zero counts keyed by (camera, zone, label)
    """
    counts: dict[CountKey, int] = {}

    for obj in objects:
        label = obj.get("label")

        if not label or obj.get("false_positive"):
            continue

        if labels and label not in labels:
            continue

        for zone in obj.get("current_zones") or []:
            key = (camera, zone, label)
            counts[key] = counts.get(key, 0) + 1

    return counts


class OccupancySampler:
    """Turn per second counts into history steps of max and average counts.

    Only non-zero counts are stored, so a step with no row for a zone and
    label means the zone held none of that label.
    """

    def __init__(self, bucket_seconds: int) -> None:
        self.bucket_seconds = bucket_seconds
        self.current: dict[CountKey, int] = {}
        self._bucket: _Bucket | None = None

    def bucket_start(self, now: float) -> float:
        return now - (now % self.bucket_seconds)

    def sample(self, counts: dict[CountKey, int], now: float) -> list[OccupancyRow]:
        """Record one sample of every camera's counts.

        Args:
            counts: Every non-zero count right now
            now: The sample time

        Returns:
            The rows of the step that just ended, if this sample began a new one
        """
        self.current = counts
        start = self.bucket_start(now)
        finished: list[OccupancyRow] = []

        if self._bucket is not None and self._bucket.start != start:
            finished = self.flush()

        if self._bucket is None:
            self._bucket = _Bucket(start)

        bucket = self._bucket
        bucket.samples += 1

        for key, count in counts.items():
            bucket.sums[key] = bucket.sums.get(key, 0) + count
            bucket.maxes[key] = max(bucket.maxes.get(key, 0), count)

        return finished

    def flush(self) -> list[OccupancyRow]:
        """End the current step and return its rows."""
        rows = self.partial()
        self._bucket = None
        return rows

    def partial(self) -> list[OccupancyRow]:
        """Rows for the step in progress, without ending it."""
        bucket = self._bucket

        if bucket is None or bucket.samples == 0:
            return []

        return [
            OccupancyRow(
                camera=key[0],
                zone=key[1],
                label=key[2],
                bucket=bucket.start,
                max_count=bucket.maxes[key],
                avg_count=round(bucket.sums[key] / bucket.samples, 2),
            )
            for key in bucket.sums
        ]


def fill_history(
    rows: list[dict[str, Any]], start: float, end: float, bucket_seconds: int
) -> list[dict[str, Any]]:
    """Give every step between start and end a point, zero where none was stored.

    Args:
        rows: Stored rows with bucket, max_count and avg_count, summed over labels
        start: The first time to cover
        end: The last time to cover
        bucket_seconds: The length of a step

    Returns:
        One point per step, oldest first
    """
    by_bucket = {float(row["bucket"]): row for row in rows}
    first = start - (start % bucket_seconds)
    points: list[dict[str, Any]] = []
    bucket = first

    while bucket <= end:
        row = by_bucket.get(bucket)
        points.append(
            {
                "time": bucket,
                "max": int(row["max_count"]) if row else 0,
                "avg": float(row["avg_count"]) if row else 0.0,
            }
        )
        bucket += bucket_seconds

    return points
