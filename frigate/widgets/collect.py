"""Gather what the widgets show from the running fork monitors and database."""

import datetime
import logging
import os
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from titlecase import titlecase

from frigate.config import FrigateConfig
from frigate.const import CLIPS_DIR, REPLAY_CAMERA_PREFIX
from frigate.household import get_monitor as get_household
from frigate.models import ReviewSegment, SmartAlert
from frigate.smart_detection import get_monitor as get_smart
from frigate.widgets.entities import WidgetInputs, alert_text

logger = logging.getLogger(__name__)

# left behind and taken alerts older than this drop off the widgets
OPEN_ALERT_WINDOW_S = 24 * 3600

# phones show widget pictures small, so keep the MQTT payload light
ALERT_IMAGE_WIDTH = 640


@dataclass
class LatestAlert:
    info: dict[str, Any]
    image_paths: list[str]


def camera_names(config: FrigateConfig) -> dict[str, str]:
    """Enabled, real cameras and their display names."""
    names = {}

    for camera, camera_config in config.cameras.items():
        if camera.startswith(REPLAY_CAMERA_PREFIX) or not camera_config.enabled:
            continue

        friendly = getattr(camera_config, "friendly_name", None)
        names[camera] = str(friendly or titlecase(camera.replace("_", " ")))

    return names


def zone_names(config: FrigateConfig) -> dict[tuple[str, str], str]:
    names = {}

    for camera, camera_config in config.cameras.items():
        for zone, zone_config in camera_config.zones.items():
            friendly = getattr(zone_config, "friendly_name", None)
            names[(camera, zone)] = str(friendly or titlecase(zone.replace("_", " ")))

    return names


def gather_inputs(
    config: FrigateConfig, now: float, latest: LatestAlert | None
) -> WidgetInputs:
    """Build the widget inputs from whatever features are running."""
    cameras = camera_names(config)
    inputs = WidgetInputs(cameras=cameras, zone_names=zone_names(config))
    household = get_household()

    if household is not None:
        status = household.status()

        if status["camera_offline"]["enabled"]:
            inputs.offline = {
                camera: since
                for camera, since in status["camera_offline"]["offline"].items()
                if camera in cameras
            }

        if status["tamper"]["enabled"]:
            active = status["tamper"]["cameras"]
            inputs.tamper = {
                camera: active.get(camera, {}).get("reasons", [])
                for camera in household._tamper_cameras()
            }

        if status["mail"].get("enabled"):
            inputs.mail = status["mail"]

        if status["bin_night"].get("enabled"):
            inputs.bins = status["bin_night"]

    smart = get_smart()

    if (
        smart is not None
        and config.widgets.zone_occupancy
        and config.smart_detection.occupancy.enabled
    ):
        inputs.occupancy = smart.live_occupancy()

    if smart is not None and config.smart_detection.left_behind.enabled:
        inputs.open_alerts = open_smart_alerts(now)

    if config.widgets.latest_alert:
        inputs.latest_alert = latest.info if latest else {}

    return inputs


def open_smart_alerts(now: float) -> list[dict[str, Any]]:
    """Unacknowledged left behind and taken alerts from the last day, newest first."""
    try:
        alerts = list(
            SmartAlert.select()
            .where(SmartAlert.acknowledged == False)  # noqa: E712
            .where(SmartAlert.time >= now - OPEN_ALERT_WINDOW_S)
            .order_by(SmartAlert.time.desc())
            .limit(50)
        )
    except Exception:
        logger.exception("Failed to read open smart alerts")
        return []

    return [{"camera": a.camera, "kind": a.kind, "label": a.label} for a in alerts]


def latest_alert(config: FrigateConfig) -> LatestAlert | None:
    """The newest review alert, or None if there are none yet."""
    cameras = camera_names(config)

    try:
        segment = (
            ReviewSegment.select()
            .where(ReviewSegment.severity == "alert")
            .where(ReviewSegment.camera << list(cameras))
            .order_by(ReviewSegment.start_time.desc())
            .limit(1)
            .get_or_none()
        )
    except Exception:
        logger.exception("Failed to read the latest alert")
        return None

    if segment is None:
        return None

    data = segment.data or {}
    camera_name = cameras.get(segment.camera, segment.camera)
    zones = [
        zone_names(config).get((segment.camera, zone), zone)
        for zone in data.get("zones", [])
    ]
    info = {
        "id": segment.id,
        "camera": segment.camera,
        "time": _timestamp(segment.start_time),
        "labels": data.get("objects", []),
        "zones": data.get("zones", []),
        "text": alert_text(
            camera_name,
            data.get("objects", []),
            [s for s in data.get("sub_labels", []) if isinstance(s, str)],
            zones,
        ),
    }

    # a full snapshot reads better on a widget than the small review thumbnail
    paths = [
        os.path.join(CLIPS_DIR, f"{segment.camera}-{event_id}.jpg")
        for event_id in data.get("detections", [])
    ]
    paths.append(segment.thumb_path)
    return LatestAlert(info=info, image_paths=paths)


def alert_image(paths: list[str]) -> bytes | None:
    """JPEG bytes for the first readable image, scaled down for a widget."""
    for path in paths:
        if not path or not os.path.isfile(path):
            continue

        image: np.ndarray | None = cv2.imread(path)

        if image is None:
            continue

        height, width = image.shape[:2]

        if width > ALERT_IMAGE_WIDTH:
            image = cv2.resize(
                image,
                (ALERT_IMAGE_WIDTH, int(height * ALERT_IMAGE_WIDTH / width)),
                interpolation=cv2.INTER_AREA,
            )

        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])

        if ok:
            return bytes(encoded.tobytes())

    return None


def _timestamp(value: Any) -> float | None:
    if value is None:
        return None

    if isinstance(value, datetime.datetime):
        return value.timestamp()

    return float(value)
