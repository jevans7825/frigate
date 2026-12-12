"""Visitor log and pet finder, built from tracked object history."""

from dataclasses import dataclass, field
from typing import Any

from frigate.config.smart_detection import PetConfig, VisitorLogConfig

DEFAULT_PETS = [
    PetConfig(name="Cat", label="cat"),
    PetConfig(name="Dog", label="dog"),
]


@dataclass
class Visit:
    start: float
    end: float
    ongoing: bool
    cameras: list[str] = field(default_factory=list)
    zones: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    event_ids: list[str] = field(default_factory=list)
    # the sighting shown for the visit, its longest one with a snapshot
    cover_event_id: str = ""
    _cover_length: float = -1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "duration": round(self.end - self.start, 1),
            "ongoing": self.ongoing,
            "cameras": self.cameras,
            "zones": self.zones,
            "names": self.names,
            "known": bool(self.names),
            "event_ids": self.event_ids,
            "cover_event_id": self.cover_event_id,
        }


def _add(items: list[str], values: list[str]) -> None:
    for value in values:
        if value and value not in items:
            items.append(value)


def event_sub_label(event: dict[str, Any]) -> str | None:
    """The recognized name on an event, if any."""
    sub_label = event.get("sub_label")

    if isinstance(sub_label, (list, tuple)):
        sub_label = sub_label[0] if sub_label else None

    return str(sub_label) if sub_label else None


def build_visits(
    events: list[dict[str, Any]], config: VisitorLogConfig, now: float
) -> list[Visit]:
    """Group person sightings into visits, newest first.

    Sightings on any watched camera that start within merge_gap seconds of
    the visit so far count as the same visit, so someone walking from the
    driveway to the door is one visitor.

    Args:
        events: Person events with id, camera, start_time, end_time, zones,
            sub_label and has_snapshot
        config: The visitor log settings
        now: The current time, used as the end of ongoing sightings
    """
    candidates = [
        event
        for event in events
        if (not config.cameras or event["camera"] in config.cameras)
        and (
            not config.zones
            or any(zone in config.zones for zone in event.get("zones") or [])
        )
    ]
    candidates.sort(key=lambda event: event["start_time"])
    visits: list[Visit] = []
    current: Visit | None = None

    for event in candidates:
        start = float(event["start_time"])
        ongoing = event.get("end_time") is None
        end = now if ongoing else float(event["end_time"])

        if current is None or start > current.end + config.merge_gap:
            current = Visit(start=start, end=end, ongoing=ongoing)
            visits.append(current)
        else:
            current.end = max(current.end, end)
            current.ongoing = current.ongoing or ongoing

        _add(current.cameras, [event["camera"]])
        _add(current.zones, list(event.get("zones") or []))
        name = event_sub_label(event)
        _add(current.names, [name] if name else [])
        current.event_ids.append(event["id"])
        length = end - start

        if event.get("has_snapshot", True) and length > current._cover_length:
            current._cover_length = length
            current.cover_event_id = event["id"]

    for visit in visits:
        if not visit.cover_event_id:
            visit.cover_event_id = visit.event_ids[0]

    kept = [
        visit
        for visit in visits
        if visit.ongoing or visit.end - visit.start >= config.min_duration
    ]
    kept.reverse()
    return kept


def pet_matches(pet: PetConfig, label: str | None, sub_label: str | None) -> bool:
    """Whether a tracked object is this pet."""
    if label != pet.label:
        return False

    return pet.sub_label is None or sub_label == pet.sub_label


def summarize_pet(
    pet: PetConfig,
    events: list[dict[str, Any]],
    live: list[dict[str, Any]],
    now: float,
) -> dict[str, Any]:
    """Where a pet is now, where it was last seen, and its recent sightings.

    Args:
        pet: The pet
        events: Its sightings, newest first, with id, camera, start_time,
            end_time and zones
        live: Objects matching it right now, each with camera and current_zones
        now: The current time
    """
    last = events[0] if events else None
    day_ago = now - 86400
    per_camera: dict[str, int] = {}

    for event in events:
        if float(event["start_time"]) >= day_ago:
            per_camera[event["camera"]] = per_camera.get(event["camera"], 0) + 1

    return {
        "name": pet.name,
        "label": pet.label,
        "sub_label": pet.sub_label,
        "visible_now": [
            {"camera": obj["camera"], "zones": obj.get("current_zones") or []}
            for obj in live
        ],
        "last_seen": {
            "camera": last["camera"],
            "zones": last.get("zones") or [],
            "time": now if last.get("end_time") is None else last["end_time"],
            "event_id": last["id"],
        }
        if last
        else None,
        "today_by_camera": per_camera,
        "recent": [
            {
                "event_id": event["id"],
                "camera": event["camera"],
                "zones": event.get("zones") or [],
                "start_time": event["start_time"],
                "end_time": event.get("end_time"),
            }
            for event in events[:12]
        ],
    }
