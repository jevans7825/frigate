"""Home Assistant entities for phone widgets and watch tiles.

Everything here is pure: it turns the fork's status into MQTT discovery
configs and state payloads, so it can be tested without a broker.
"""

import datetime
import json
import re
from dataclasses import dataclass, field
from typing import Any

# button presses arrive on <topic_prefix>/widgets/command with these payloads
COMMAND_MAIL_COLLECTED = "mail_collected"
COMMAND_BINS_OUT = "bins_out"
COMMAND_TAMPER_RESET = "tamper_reset"

_TAMPER_TEXT = {"covered": "covered", "moved": "moved", "blurred": "blurry"}


@dataclass
class WidgetInputs:
    """A point in time view of everything the widgets show.

    A field is None when its feature is turned off, so no entity is made.
    """

    cameras: dict[str, str]
    offline: dict[str, float] | None = None
    tamper: dict[str, list[str]] | None = None
    mail: dict[str, Any] | None = None
    bins: dict[str, Any] | None = None
    occupancy: dict[str, dict[str, dict[str, int]]] | None = None
    open_alerts: list[dict[str, Any]] | None = None
    latest_alert: dict[str, Any] | None = None
    zone_names: dict[tuple[str, str], str] = field(default_factory=dict)


@dataclass
class Entity:
    """One Home Assistant entity and the state topic key it reads."""

    component: str
    key: str
    name: str
    extra: dict[str, Any] = field(default_factory=dict)


def slug(value: str) -> str:
    """A string safe for MQTT topics and Home Assistant object ids."""
    return re.sub(r"[^a-z0-9_]+", "_", value.lower()).strip("_")


def build_entities(inputs: WidgetInputs) -> list[Entity]:
    """Entities for whatever features are turned on."""
    entities = [
        Entity(
            "sensor",
            "status",
            "Status",
            {"icon": "mdi:shield-home"},
        ),
    ]

    if inputs.offline is not None:
        entities.append(
            Entity(
                "sensor",
                "cameras_offline",
                "Cameras offline",
                {"icon": "mdi:cctv-off", "state_class": "measurement"},
            )
        )

        for camera, name in inputs.cameras.items():
            entities.append(
                Entity(
                    "binary_sensor",
                    f"{slug(camera)}_online",
                    f"{name} online",
                    {
                        "device_class": "connectivity",
                        "payload_on": "ON",
                        "payload_off": "OFF",
                    },
                )
            )

    if inputs.tamper is not None:
        for camera in inputs.tamper:
            name = inputs.cameras.get(camera, camera)
            entities.append(
                Entity(
                    "sensor",
                    f"{slug(camera)}_tamper",
                    f"{name} tamper",
                    {"icon": "mdi:cctv"},
                )
            )
            entities.append(
                Entity(
                    "button",
                    f"{slug(camera)}_tamper_reset",
                    f"{name} tamper reset",
                    {
                        "icon": "mdi:restore",
                        "payload_press": f"{COMMAND_TAMPER_RESET}:{camera}",
                    },
                )
            )

    if inputs.mail is not None:
        entities.append(
            Entity(
                "binary_sensor",
                "mail",
                "Mail",
                {"icon": "mdi:mailbox", "payload_on": "ON", "payload_off": "OFF"},
            )
        )
        entities.append(
            Entity(
                "button",
                "mail_collected",
                "Mail collected",
                {"icon": "mdi:mailbox-open", "payload_press": COMMAND_MAIL_COLLECTED},
            )
        )

    if inputs.bins is not None:
        entities.append(
            Entity("sensor", "bin_night", "Bin night", {"icon": "mdi:delete-empty"})
        )
        entities.append(
            Entity(
                "button",
                "bins_out",
                "Bins out",
                {"icon": "mdi:delete-circle", "payload_press": COMMAND_BINS_OUT},
            )
        )

    if inputs.occupancy is not None:
        for camera, zones in inputs.occupancy.items():
            for zone in zones:
                label = inputs.zone_names.get((camera, zone), zone)
                entities.append(
                    Entity(
                        "sensor",
                        f"{slug(camera)}_{slug(zone)}_occupancy",
                        f"{label} occupancy",
                        {"icon": "mdi:account-group", "state_class": "measurement"},
                    )
                )

    if inputs.open_alerts is not None:
        entities.append(
            Entity(
                "sensor",
                "open_alerts",
                "Left behind or taken",
                {"icon": "mdi:package-variant", "state_class": "measurement"},
            )
        )

    if inputs.latest_alert is not None:
        entities.append(
            Entity("sensor", "latest_alert", "Latest alert", {"icon": "mdi:bell"})
        )
        entities.append(Entity("camera", "latest_alert_image", "Latest alert image"))

    return entities


def discovery_messages(
    entities: list[Entity],
    *,
    discovery_prefix: str,
    topic_prefix: str,
    node_id: str,
    entity_prefix: str,
    device_name: str,
    frigate_url: str | None,
) -> list[tuple[str, str]]:
    """(topic, payload) pairs that announce the entities to Home Assistant."""
    base = f"{topic_prefix}/widgets"
    device: dict[str, Any] = {
        "identifiers": [f"{node_id}_widgets"],
        "name": device_name,
        "manufacturer": "Frigate",
        "model": "Widgets",
    }

    if frigate_url:
        device["configuration_url"] = frigate_url

    messages = []

    for entity in entities:
        unique_id = f"{node_id}_{entity.key}"
        config: dict[str, Any] = {
            "name": entity.name,
            "unique_id": unique_id,
            # sensor.frigate_status rather than a name derived id that
            # changes when the device is renamed
            "default_entity_id": f"{entity.component}.{entity_prefix}_{entity.key}",
            "device": device,
            "availability_topic": f"{base}/available",
        }

        if entity.component == "button":
            config["command_topic"] = f"{base}/command"
        elif entity.component == "camera":
            config["topic"] = f"{base}/{entity.key}"
        else:
            config["state_topic"] = f"{base}/{entity.key}"
            config["value_template"] = "{{ value_json.state }}"
            config["json_attributes_topic"] = f"{base}/{entity.key}"

        config.update(entity.extra)
        messages.append(
            (
                f"{discovery_prefix}/{entity.component}/{node_id}/{entity.key}/config",
                json.dumps(config, sort_keys=True),
            )
        )

    return messages


def removal_messages(
    entities: list[Entity], *, discovery_prefix: str, node_id: str
) -> list[tuple[str, str]]:
    """Empty retained configs, which make Home Assistant drop the entities."""
    return [
        (f"{discovery_prefix}/{entity.component}/{node_id}/{entity.key}/config", "")
        for entity in entities
    ]


def _when(timestamp: float | None) -> str | None:
    if not timestamp:
        return None

    return datetime.datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)

    return f"{', '.join(names[:-1])} and {names[-1]}"


def status_text(inputs: WidgetInputs) -> tuple[str, list[str]]:
    """One short line for a watch tile or complication, plus its parts."""
    parts: list[str] = []

    if inputs.offline:
        names = [inputs.cameras.get(c, c) for c in sorted(inputs.offline)]
        parts.append(f"{_join(names)} offline")

    if inputs.tamper:
        for camera, reasons in sorted(inputs.tamper.items()):
            if reasons:
                text = _join([_TAMPER_TEXT.get(r, r) for r in reasons])
                parts.append(f"{inputs.cameras.get(camera, camera)} {text}")

    if inputs.mail and inputs.mail.get("state") == "delivered":
        parts.append("Mail's here")

    if inputs.bins and inputs.bins.get("state") == "due":
        parts.append("Bins out tonight")

    if inputs.open_alerts:
        count = len(inputs.open_alerts)
        parts.append(f"{count} item{'s' if count != 1 else ''} moved")

    return ("; ".join(parts) if parts else "All clear"), parts


def build_states(inputs: WidgetInputs, frigate_url: str | None) -> dict[str, str]:
    """State topic key to JSON payload for every non-image entity."""
    states: dict[str, dict[str, Any]] = {}
    text, parts = status_text(inputs)
    # Home Assistant caps sensor states at 255 characters
    states["status"] = {
        "state": text if len(text) <= 255 else f"{text[:252]}...",
        "issues": len(parts),
        "parts": parts,
    }

    if inputs.offline is not None:
        offline = sorted(inputs.offline)
        states["cameras_offline"] = {
            "state": len(offline),
            "cameras": [inputs.cameras.get(c, c) for c in offline],
        }

        for camera in inputs.cameras:
            since = inputs.offline.get(camera)
            states[f"{slug(camera)}_online"] = {
                "state": "OFF" if since is not None else "ON",
                "offline_since": _when(since),
            }

    if inputs.tamper is not None:
        for camera, reasons in inputs.tamper.items():
            states[f"{slug(camera)}_tamper"] = {
                "state": ",".join(reasons) if reasons else "ok",
                "reasons": reasons,
            }

    if inputs.mail is not None:
        states["mail"] = {
            "state": "ON" if inputs.mail.get("state") == "delivered" else "OFF",
            "last_delivery": _when(inputs.mail.get("last_delivery")),
            "collected_at": _when(inputs.mail.get("collected_at")),
            "url": _link(
                frigate_url,
                f"/explore?event_id={inputs.mail['event_id']}"
                if inputs.mail.get("event_id")
                else None,
            ),
        }

    if inputs.bins is not None:
        states["bin_night"] = {
            "state": inputs.bins.get("state", "none"),
            "next_collection": inputs.bins.get("next_collection"),
            "next_bins": inputs.bins.get("next_bins", []),
        }

    if inputs.occupancy is not None:
        for camera, zones in inputs.occupancy.items():
            for zone, labels in zones.items():
                states[f"{slug(camera)}_{slug(zone)}_occupancy"] = {
                    "state": sum(labels.values()),
                    **{label: count for label, count in sorted(labels.items())},
                }

    if inputs.open_alerts is not None:
        newest = inputs.open_alerts[0] if inputs.open_alerts else None
        states["open_alerts"] = {
            "state": len(inputs.open_alerts),
            "latest": (
                f"{newest['label']} {_kind_text(newest['kind'])} at "
                f"{inputs.cameras.get(newest['camera'], newest['camera'])}"
                if newest
                else None
            ),
            "url": _link(frigate_url, "/insights") if newest else None,
        }

    if inputs.latest_alert is not None:
        alert = inputs.latest_alert
        states["latest_alert"] = {
            "state": alert.get("text") or "None yet",
            "camera": alert.get("camera"),
            "labels": alert.get("labels", []),
            "zones": alert.get("zones", []),
            "time": _when(alert.get("time")),
            "review_id": alert.get("id"),
            "url": _link(
                frigate_url, f"/review?id={alert['id']}" if alert.get("id") else None
            ),
        }

    return {key: json.dumps(value, sort_keys=True) for key, value in states.items()}


def _kind_text(kind: str) -> str:
    return "taken" if kind == "taken_away" else "left behind"


def _link(frigate_url: str | None, path: str | None) -> str | None:
    if not frigate_url or not path:
        return None

    return f"{frigate_url.rstrip('/')}{path}"


def alert_text(
    camera_name: str, labels: list[str], sub_labels: list[str], zones: list[str]
) -> str:
    """Short text for the newest alert, like "Alex and car at Driveway"."""
    names = [s for s in sub_labels if s]
    things = names + [
        label.replace("_", " ") for label in labels if label not in ("face",)
    ]
    seen: list[str] = []

    for thing in things:
        if thing not in seen:
            seen.append(thing)

    what = _join(seen[:3]).capitalize() if seen else "Alert"

    if names:
        # a recognized name reads better without a capital forced on it
        what = _join(seen[:3])

    where = camera_name

    if zones:
        where = f"{camera_name} ({zones[0].replace('_', ' ')})"

    return f"{what} at {where}"
