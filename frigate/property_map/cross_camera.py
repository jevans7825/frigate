"""Cross-camera tracking: link an object on one camera to the same one on another.

Frigate tracks each object within one camera. This links those tracks across
cameras by when and where an object left one view and showed up in the next,
using the camera layout on the property map, plus the recognized name when
face recognition gave both sightings one. It does not compare how people
look, so two people crossing between the same cameras at once can be mixed up.
"""

import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from frigate.config.property_map import CrossCameraConfig
from frigate.property_map.geometry import (
    Point,
    box_foot,
    diagonal,
    distance,
    frame_to_map,
    homography,
)
from frigate.property_map.layout import Layout

# seconds a new sighting keeps looking for where it came from; the object it
# came from is often still held by the other camera's tracker for a few
# seconds after it walked out of view
RELINK_S = 10

# how many object ids are remembered for hand offs after they end
MAX_REMEMBERED = 5000

# two scores closer than this are too close to tell apart
AMBIGUOUS = 0.1


@dataclass
class Sighting:
    """One object tracked on one camera."""

    camera: str
    object_id: str
    label: str
    identity: str
    first_seen: float
    last_seen: float
    first_pos: Point | None = None
    last_pos: Point | None = None
    sub_label: str | None = None
    ended: bool = False
    # cameras this sighting has already been followed on to
    linked_to: set[str] = field(default_factory=set)
    # set once the sighting is linked back to where it came from
    linked_from: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "camera": self.camera,
            "object_id": self.object_id,
            "label": self.label,
            "sub_label": self.sub_label,
            "identity": self.identity,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "position": list(self.last_pos) if self.last_pos else None,
        }


@dataclass
class Link:
    """An object followed from one camera to another."""

    identity: str
    label: str
    from_camera: str
    from_object: str
    to_camera: str
    to_object: str
    gap: float
    score: float
    reasons: list[str]
    time: float


@dataclass
class _Candidate:
    sighting: Sighting
    score: float
    gap: float
    reasons: list[str]


def _new_identity() -> str:
    return uuid.uuid4().hex[:12]


class CrossCameraTracker:
    """Follows objects from camera to camera. Not thread safe; lock outside."""

    def __init__(self, config: CrossCameraConfig, layout: Layout) -> None:
        self.config = config
        self.layout = layout
        self._matrices: dict[str, np.ndarray | None] = {}
        self._active: dict[str, dict[str, Sighting]] = {}
        self._ended: list[Sighting] = []
        self._identities: OrderedDict[str, str] = OrderedDict()
        self.set_layout(layout)

    def set_layout(self, layout: Layout) -> None:
        self.layout = layout
        self._matrices = {
            name: homography(placement) for name, placement in layout.cameras.items()
        }

    # ---- positions -------------------------------------------------------

    def position(
        self, camera: str, box: list[int], width: int, height: int
    ) -> Point | None:
        """Where an object stands on the map, or None if the camera isn't placed."""
        placement = self.layout.cameras.get(camera)

        if placement is None or len(box) != 4:
            return None

        return frame_to_map(
            placement, box_foot(box, width, height), self._matrices.get(camera)
        )

    # ---- tracking --------------------------------------------------------

    def update(
        self,
        camera: str,
        objects: list[dict[str, Any]],
        width: int,
        height: int,
        now: float,
    ) -> None:
        """Take a camera's tracked objects right now.

        Objects no longer listed have ended and can be linked to for a while.
        """
        labels = self.config.labels
        current = self._active.setdefault(camera, {})
        seen: set[str] = set()

        for obj in objects:
            label = obj.get("label")

            if (
                obj.get("false_positive")
                or not label
                or (labels and label not in labels)
            ):
                continue

            object_id = str(obj["id"])
            seen.add(object_id)
            pos = self.position(camera, obj.get("box") or [], width, height)
            sub_label = obj.get("sub_label")
            sighting = current.get(object_id)

            if sighting is None:
                sighting = Sighting(
                    camera=camera,
                    object_id=object_id,
                    label=label,
                    identity=_new_identity(),
                    first_seen=now,
                    last_seen=now,
                    first_pos=pos,
                    last_pos=pos,
                    sub_label=sub_label,
                )
                current[object_id] = sighting
                self._remember(object_id, sighting.identity)
                continue

            sighting.last_seen = now

            if pos is not None:
                sighting.last_pos = pos
                sighting.first_pos = sighting.first_pos or pos

            if sub_label:
                sighting.sub_label = sub_label

        for object_id in [oid for oid in current if oid not in seen]:
            sighting = current.pop(object_id)
            sighting.ended = True
            self._ended.append(sighting)

    def forget_camera(self, camera: str) -> None:
        """End every sighting on a camera, such as when its frames go stale."""
        for sighting in self._active.pop(camera, {}).values():
            sighting.ended = True
            self._ended.append(sighting)

    def link(self, now: float) -> list[Link]:
        """Link new sightings to where they came from. Call after each round of updates."""
        if not self.config.enabled:
            return []

        links: list[Link] = []
        active = [s for camera in self._active.values() for s in camera.values()]

        # oldest first, so the first to show up claims a shared source
        for sighting in sorted(active, key=lambda s: s.first_seen):
            if sighting.linked_from:
                continue

            new = now - sighting.first_seen <= RELINK_S
            candidates = [
                candidate
                for source in self._ended + active
                # a sighting is linked when it starts, or, when it started
                # while the other camera still held the object (overlapping
                # views), as soon as that camera lets go of it
                if (new or (source.ended and now - source.last_seen <= RELINK_S))
                and (candidate := self._score(sighting, source)) is not None
            ]

            if not candidates:
                continue

            candidates.sort(key=lambda c: c.score, reverse=True)
            best = candidates[0]

            if len(candidates) == 1:
                best.reasons.append("only_candidate")
            elif candidates[1].score > best.score - AMBIGUOUS:
                best.score *= 0.85
                best.reasons.append("ambiguous")

            if best.score < self.config.min_score:
                continue

            source = best.sighting
            source.linked_to.add(sighting.camera)
            sighting.linked_from = source.object_id
            sighting.identity = source.identity
            self._remember(sighting.object_id, source.identity)
            links.append(
                Link(
                    identity=source.identity,
                    label=sighting.label,
                    from_camera=source.camera,
                    from_object=source.object_id,
                    to_camera=sighting.camera,
                    to_object=sighting.object_id,
                    gap=round(best.gap, 2),
                    score=round(best.score, 3),
                    reasons=best.reasons,
                    time=sighting.first_seen,
                )
            )

        self._prune(now)
        return links

    def _score(self, new: Sighting, source: Sighting) -> _Candidate | None:
        """How likely the new sighting is the source object, or None if it can't be."""
        if (
            source.camera == new.camera
            or source.label != new.label
            or source.identity == new.identity
            or new.camera in source.linked_to
            or source.first_seen > new.first_seen
        ):
            return None

        reasons: list[str] = []
        same_name = bool(new.sub_label and new.sub_label == source.sub_label)

        if new.sub_label and source.sub_label and not same_name:
            return None

        if same_name:
            reasons.append("name")

        gap = max(0.0, new.first_seen - source.last_seen)

        if source.ended and gap > self.config.max_gap:
            return None

        if not same_name and not self.layout.linked(source.camera, new.camera):
            return None

        time_score = 1.0 - gap / self.config.max_gap
        space_score = 0.5
        mpu = self.layout.meters_per_unit
        apart: float | None = None

        if source.last_pos is not None and new.first_pos is not None:
            apart = distance(source.last_pos, new.first_pos)

            if mpu:
                meters = apart * mpu
                reach = self.config.max_speed * max(gap, 1.0)

                if meters > reach and not same_name:
                    return None

                space_score = max(0.0, 1.0 - 0.7 * meters / reach)
            else:
                space_score = max(0.0, 1.0 - 2.0 * apart / diagonal(self.layout))

            if space_score >= 0.7:
                reasons.append("nearby")

        if not source.ended:
            # still held by the other camera: only a near match, where the two
            # views overlap, is likely the same object rather than a second one;
            # otherwise wait for the other camera to let go of it
            overlap = 3.0 / mpu if mpu else diagonal(self.layout) * 0.04

            if apart is None or apart > overlap:
                return None

            reasons.append("overlap")

        if gap <= self.config.max_gap / 3:
            reasons.append("quick")

        score = 0.5 * time_score + 0.5 * space_score

        if same_name:
            score = max(score, 0.95)

        return _Candidate(source, score, gap, reasons)

    def _prune(self, now: float) -> None:
        keep_for = self.config.max_gap + RELINK_S
        self._ended = [s for s in self._ended if now - s.last_seen <= keep_for]

    def _remember(self, object_id: str, identity: str) -> None:
        self._identities[object_id] = identity
        self._identities.move_to_end(object_id)

        while len(self._identities) > MAX_REMEMBERED:
            self._identities.popitem(last=False)

    # ---- queries ---------------------------------------------------------

    def identity_of(self, object_id: str) -> str | None:
        return self._identities.get(object_id)

    def active(self) -> list[Sighting]:
        return [s for camera in self._active.values() for s in camera.values()]

    def handoff(self, object_id: str) -> Sighting | None:
        """Where an object went: the newest live sighting of it on another track."""
        identity = self._identities.get(object_id)

        if identity is None:
            return None

        found = [
            s
            for s in self.active()
            if s.identity == identity and s.object_id != object_id
        ]

        return max(found, key=lambda s: s.first_seen) if found else None
