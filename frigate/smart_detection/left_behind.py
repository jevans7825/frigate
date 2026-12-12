"""Left behind and taken away detection from tracked object state."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from frigate.config.smart_detection import LeftBehindConfig

# objects seen this soon after startup were already there, so they are not
# reported as left behind
BASELINE_S = 60

# a new object of the same label this much over the old box is the same
# object picked up again by the tracker
REACQUIRE_IOU = 0.3


class AlertKind(str, Enum):
    left_behind = "left_behind"
    taken_away = "taken_away"


@dataclass
class ObjectAlert:
    kind: AlertKind
    camera: str
    object_id: str
    label: str
    box: list[int]
    zones: list[str]
    time: float


@dataclass
class _Watched:
    object_id: str
    label: str
    box: list[int]
    zones: list[str]
    first_seen: float
    last_seen: float
    still_since: float | None = None
    # sat still long enough that its disappearance counts as taken away
    settled: bool = False
    baseline: bool = False
    left_alerted: bool = False


@dataclass
class _Missing:
    watched: _Watched
    since: float


@dataclass
class _CameraState:
    watched: dict[str, _Watched] = field(default_factory=dict)
    missing: list[_Missing] = field(default_factory=list)
    # objects first seen before this time were already there
    baseline_until: float = 0.0


def box_iou(a: list[int], b: list[int]) -> float:
    """Intersection over union of two (x1, y1, x2, y2) boxes."""
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    area_a = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    area_b = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


class LeftBehindWatcher:
    """Watch tracked objects for things left in view or taken away."""

    def __init__(self, config: LeftBehindConfig, started_at: float) -> None:
        self.config = config
        self.started_at = started_at
        self.cameras: dict[str, _CameraState] = {}

    def _watched_label(self, label: str) -> bool:
        return label in self.config.left_labels or label in self.config.taken_labels

    def _in_zones(self, zones: list[str]) -> bool:
        if not self.config.zones:
            return True

        return any(zone in self.config.zones for zone in zones)

    def update(
        self, camera: str, objects: list[dict[str, Any]], now: float
    ) -> list[ObjectAlert]:
        """Update a camera's watched objects and return any new alerts.

        Only call this with a fresh frame. A stale frame (detection off or the
        camera stalled) would make every object look like it was taken away.

        Args:
            camera: The camera name
            objects: Its tracked objects with id, label, box, stationary,
                current_zones and false_positive
            now: The frame time
        """
        state = self.cameras.setdefault(
            camera, _CameraState(baseline_until=self.started_at + BASELINE_S)
        )
        alerts: list[ObjectAlert] = []
        seen: set[str] = set()

        for obj in objects:
            label = obj.get("label") or ""

            if obj.get("false_positive") or not self._watched_label(label):
                continue

            object_id = str(obj["id"])
            seen.add(object_id)
            zones = list(obj.get("current_zones") or [])
            box = [int(v) for v in obj.get("box") or [0, 0, 0, 0]]
            watched = state.watched.get(object_id)

            if watched is None:
                watched = _Watched(
                    object_id=object_id,
                    label=label,
                    box=box,
                    zones=zones,
                    first_seen=now,
                    last_seen=now,
                    baseline=now < state.baseline_until,
                )
                state.watched[object_id] = watched

            watched.last_seen = now
            watched.box = box
            watched.zones = zones

            if not obj.get("stationary"):
                watched.still_since = None
                continue

            if watched.still_since is None:
                watched.still_since = now

            still_for = now - watched.still_since

            if (
                label in self.config.taken_labels
                and still_for >= self.config.taken_min_present
                and self._in_zones(zones)
            ):
                watched.settled = True

            if (
                label in self.config.left_labels
                and not watched.left_alerted
                and not watched.baseline
                and still_for >= self.config.left_after
                and self._in_zones(zones)
            ):
                watched.left_alerted = True
                alerts.append(self._alert(AlertKind.left_behind, camera, watched, now))

        # objects the tracker dropped
        for object_id in list(state.watched.keys()):
            if object_id in seen:
                continue

            gone = state.watched.pop(object_id)

            if gone.settled:
                state.missing.append(_Missing(gone, now))

        alerts.extend(self._check_missing(camera, state, objects, now))
        return alerts

    def _check_missing(
        self,
        camera: str,
        state: _CameraState,
        objects: list[dict[str, Any]],
        now: float,
    ) -> list[ObjectAlert]:
        alerts: list[ObjectAlert] = []
        still_missing: list[_Missing] = []

        for missing in state.missing:
            watched = missing.watched
            back = any(
                obj.get("label") == watched.label
                and not obj.get("false_positive")
                and box_iou(watched.box, list(obj.get("box") or [0, 0, 0, 0]))
                >= REACQUIRE_IOU
                for obj in objects
            )

            if back:
                continue

            if now - missing.since >= self.config.taken_confirm:
                alerts.append(self._alert(AlertKind.taken_away, camera, watched, now))
                continue

            still_missing.append(missing)

        state.missing = still_missing
        return alerts

    def pause(self, camera: str, now: float) -> None:
        """Start a camera over after its frames went stale.

        Tracked objects get new ids once detection resumes, so what is in view
        then is treated as already there instead of as new or missing.
        """
        self.cameras[camera] = _CameraState(baseline_until=now + BASELINE_S)

    def _alert(
        self, kind: AlertKind, camera: str, watched: _Watched, now: float
    ) -> ObjectAlert:
        return ObjectAlert(
            kind=kind,
            camera=camera,
            object_id=watched.object_id,
            label=watched.label,
            box=watched.box,
            zones=watched.zones,
            time=now,
        )
