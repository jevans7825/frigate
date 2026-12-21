"""The plates seen, gathered from tracked objects for the Plates page."""

from dataclasses import dataclass, field
from typing import Any


def normalize_plate(plate: Any) -> str:
    """A plate as it is compared and shown: upper case, no spaces."""
    return "".join(str(plate).split()).upper()


@dataclass
class PlateSummary:
    plate: str
    count: int = 0
    first_seen: float = 0.0
    last_seen: float = 0.0
    last_event: str = ""
    # a known plate's name, from the newest sighting that had one
    name: str | None = None
    cameras: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plate": self.plate,
            "count": self.count,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "last_event": self.last_event,
            "name": self.name,
            "cameras": sorted(self.cameras),
        }


def summarize(sightings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per plate, most recently seen first.

    Args:
        sightings: Newest first, each with plate, camera, start_time, id and
            name (the known plate's name, or None)
    """
    plates: dict[str, PlateSummary] = {}

    for sighting in sightings:
        summary = plates.get(sighting["plate"])

        if summary is None:
            summary = plates[sighting["plate"]] = PlateSummary(
                plate=sighting["plate"],
                last_seen=sighting["start_time"],
                last_event=sighting["id"],
                first_seen=sighting["start_time"],
            )

        summary.count += 1
        summary.first_seen = min(summary.first_seen, sighting["start_time"])
        summary.cameras.add(sighting["camera"])

        if summary.name is None and sighting.get("name"):
            summary.name = sighting["name"]

    return [
        s.to_dict()
        for s in sorted(plates.values(), key=lambda s: s.last_seen, reverse=True)
    ]


def matches(sighting: dict[str, Any], query: str) -> bool:
    """Whether a sighting's plate or known name holds the search text."""
    wanted = normalize_plate(query)

    if not wanted:
        return True

    name = normalize_plate(sighting.get("name") or "")
    return wanted in sighting["plate"] or wanted in name
