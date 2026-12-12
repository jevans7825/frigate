"""Mail's here: notice when someone reaches the letterbox zone."""

from dataclasses import dataclass
from typing import Any

from frigate.config.household import MailAlertConfig


@dataclass
class MailDelivery:
    camera: str
    zone: str
    event_id: str
    label: str
    time: float


class MailWatcher:
    """Decide from tracked object snapshots when mail has been delivered.

    An object counts once it has stayed in the letterbox zone for min_time.
    After a delivery, another one is only reported once the cooldown passes.
    """

    def __init__(self, config: MailAlertConfig) -> None:
        self.config = config
        # object id -> first time seen in the zone
        self._in_zone_since: dict[str, float] = {}
        self._reported_ids: set[str] = set()
        self.last_delivery: MailDelivery | None = None
        self.collected_at: float | None = None

    @property
    def waiting(self) -> bool:
        """Whether there is a delivery nobody has marked collected."""
        return self.last_delivery is not None and (
            self.collected_at is None or self.collected_at < self.last_delivery.time
        )

    def mark_collected(self, now: float) -> None:
        self.collected_at = now

    def _counts(self, obj: dict[str, Any]) -> bool:
        if obj.get("false_positive", True):
            return False

        if obj.get("label") not in self.config.labels:
            return False

        if self.config.zone not in (obj.get("current_zones") or []):
            return False

        sub_label = obj.get("sub_label")
        name = sub_label[0] if isinstance(sub_label, (list, tuple)) else sub_label

        return not (name and name in self.config.ignore_labels_with_sub_label)

    def update(self, objects: list[dict[str, Any]], now: float) -> MailDelivery | None:
        """Feed the camera's current tracked objects; return a new delivery, if any."""
        present = {obj["id"]: obj for obj in objects if self._counts(obj)}

        # objects that left the zone start their timer again if they return
        for object_id in list(self._in_zone_since):
            if object_id not in present:
                self._in_zone_since.pop(object_id)

        # ids of objects no longer tracked can never come back
        tracked_ids = {obj["id"] for obj in objects}
        self._reported_ids &= tracked_ids

        delivery: MailDelivery | None = None

        for object_id, obj in present.items():
            since = self._in_zone_since.setdefault(object_id, now)

            if object_id in self._reported_ids or now - since < self.config.min_time:
                continue

            in_cooldown = (
                self.last_delivery is not None
                and now - self.last_delivery.time < self.config.cooldown
            )

            # one visit is one delivery, even if the cooldown is short
            self._reported_ids.add(object_id)

            if in_cooldown or delivery is not None:
                continue

            delivery = MailDelivery(
                camera=self.config.camera or "",
                zone=self.config.zone or "",
                event_id=object_id,
                label=obj.get("label", ""),
                time=now,
            )

        if delivery is not None:
            self.last_delivery = delivery

        return delivery
