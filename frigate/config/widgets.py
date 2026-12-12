"""Configuration for phone widgets and watch tiles (fork addition).

Widgets and tiles are drawn by the Home Assistant companion app. Frigate only
announces Home Assistant entities over MQTT and keeps their states current.
"""

from pydantic import Field

from .base import FrigateBaseModel

__all__ = ["WidgetsConfig"]


class WidgetsConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable widget entities",
        description="Announce Home Assistant entities over MQTT for phone widgets and watch tiles. Needs MQTT.",
    )
    discovery_prefix: str = Field(
        default="homeassistant",
        title="Discovery prefix",
        description="Home Assistant MQTT discovery prefix. Only change it if Home Assistant uses a different one.",
    )
    device_name: str = Field(
        default="Frigate widgets",
        title="Device name",
        description="Name of the Home Assistant device that holds the widget entities.",
    )
    frigate_url: str | None = Field(
        default=None,
        title="Frigate URL",
        description="Address of the Frigate UI as the phone sees it, for example http://192.168.1.70:5000. Widgets link here when tapped.",
    )
    update_interval: int = Field(
        default=5,
        ge=1,
        le=300,
        title="Update interval",
        description="Seconds between state updates. A state is only sent when it changes.",
    )
    latest_alert: bool = Field(
        default=True,
        title="Latest alert",
        description="Publish the newest review alert as a sensor and a camera image for picture widgets.",
    )
    zone_occupancy: bool = Field(
        default=True,
        title="Zone occupancy",
        description="Publish a count sensor for each zone that smart detection counts.",
    )
