"""Configuration for the smarter detection features (fork addition)."""

from pydantic import Field, field_validator

from .base import FrigateBaseModel

__all__ = [
    "LeftBehindConfig",
    "OccupancyConfig",
    "PetConfig",
    "SmartDetectionConfig",
    "VirtualPtzConfig",
    "VisitorLogConfig",
]


class OccupancyConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Record zone occupancy",
        description="Count the objects in each zone and keep a history of the counts for graphs.",
    )
    labels: list[str] = Field(
        default_factory=lambda: ["person", "car", "dog", "cat"],
        title="Labels to count",
        description="Object labels counted in each zone. Leave empty to count every label.",
    )
    bucket_minutes: int = Field(
        default=5,
        ge=1,
        le=60,
        title="History step",
        description="Minutes covered by each point of the occupancy history.",
    )
    retain_days: int = Field(
        default=30,
        ge=1,
        title="Days of history",
        description="Days of occupancy history to keep.",
    )


class LeftBehindConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Left behind and taken away alerts",
        description="Alert when an object is left in view, or when an object that was sitting still disappears.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Cameras to watch. Leave empty for every camera.",
    )
    zones: list[str] = Field(
        default_factory=list,
        title="Zones",
        description="Only watch objects inside these zones. Leave empty to watch the whole frame.",
    )
    left_labels: list[str] = Field(
        default_factory=lambda: ["package", "backpack", "suitcase", "handbag"],
        title="Left behind labels",
        description="Labels that raise a left behind alert when they sit still in view.",
    )
    left_after: int = Field(
        default=300,
        ge=10,
        title="Left behind after",
        description="Seconds an object must sit still before it counts as left behind.",
    )
    taken_labels: list[str] = Field(
        default_factory=lambda: ["package", "bicycle", "motorcycle"],
        title="Taken away labels",
        description="Labels that raise a taken away alert when they disappear after sitting still.",
    )
    taken_min_present: int = Field(
        default=600,
        ge=10,
        title="Present for at least",
        description="Seconds an object must have been sitting still before its disappearance counts as taken away.",
    )
    taken_confirm: int = Field(
        default=20,
        ge=1,
        title="Confirm for",
        description="Seconds an object must stay gone before a taken away alert is sent.",
    )
    notify: bool = Field(
        default=True,
        title="Send notifications",
        description="Send a push notification for each alert.",
    )


class VisitorLogConfig(FrigateBaseModel):
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Cameras that see visitors, such as the front door. Leave empty for every camera.",
    )
    zones: list[str] = Field(
        default_factory=list,
        title="Zones",
        description="Only count people who entered one of these zones, such as a porch. Leave empty to count anyone in view.",
    )
    merge_gap: int = Field(
        default=120,
        ge=0,
        title="Merge gap",
        description="Sightings closer together than this many seconds count as one visit.",
    )
    min_duration: float = Field(
        default=2.0,
        ge=0,
        title="Shortest visit",
        description="Visits shorter than this many seconds are left out, which hides people walking past.",
    )


class PetConfig(FrigateBaseModel):
    name: str = Field(
        title="Name",
        description="The pet's name, shown on the pet finder.",
    )
    label: str = Field(
        default="dog",
        title="Label",
        description="The object label the pet is detected as, such as 'dog' or 'cat'.",
    )
    sub_label: str | None = Field(
        default=None,
        title="Sub label",
        description="The sub label that names this pet, from an object classification model. Leave empty to match any object with the label.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Cameras to look on. Leave empty for every camera.",
    )


class VirtualPtzConfig(FrigateBaseModel):
    labels: list[str] = Field(
        default_factory=lambda: ["person"],
        title="Labels to follow",
        description="Object labels the live view follows when Follow is on.",
    )
    max_zoom: float = Field(
        default=3.0,
        ge=1.0,
        le=8.0,
        title="Most zoom",
        description="The furthest the live view zooms in when following an object.",
    )


class SmartDetectionConfig(FrigateBaseModel):
    occupancy: OccupancyConfig = Field(
        default_factory=OccupancyConfig,
        title="Zone occupancy",
        description="Live object counts per zone, with a history graph.",
    )
    left_behind: LeftBehindConfig = Field(
        default_factory=LeftBehindConfig,
        title="Left behind and taken away",
        description="Alerts for objects left in view or taken away.",
    )
    visitor_log: VisitorLogConfig = Field(
        default_factory=VisitorLogConfig,
        title="Visitor log",
        description="A daily log of people who came by, built from tracked objects.",
    )
    pets: list[PetConfig] = Field(
        default_factory=list,
        title="Pets",
        description="Pets to show on the pet finder. Leave empty to show any cat or dog.",
    )
    virtual_ptz: VirtualPtzConfig = Field(
        default_factory=VirtualPtzConfig,
        title="Virtual PTZ",
        description="Live view zoom that follows an object on a fixed camera.",
    )
    shared_devices: list[str] = Field(
        default_factory=list,
        title="Shared detection devices",
        description="Devices, such as 'edgetpu:usb', that more than one model may list. One detection process holds every model on the device and runs each camera's frames through that camera's model.",
    )

    @field_validator("pets")
    @classmethod
    def unique_pet_names(cls, pets: list[PetConfig]) -> list[PetConfig]:
        names = [pet.name for pet in pets]

        if len(names) != len(set(names)):
            raise ValueError("Each pet needs a different name")

        return pets


def check_shared_devices(
    shared: list[str], model_devices: dict[str, list[str]]
) -> None:
    """Check that models listing a shared device list nothing else.

    A shared device serves every model that lists it from one queue, so a
    model that also lists another device would have that other device pick up
    frames meant for other models.

    Args:
        shared: The configured shared device strings
        model_devices: Model scene to its raw device strings

    Raises:
        ValueError: If a model mixes a shared device with other devices
    """
    for scene, devices in model_devices.items():
        listed = set(devices)

        if listed & set(shared) and len(listed) > 1:
            raise ValueError(
                f"Model '{scene}' lists the shared device {', '.join(sorted(listed & set(shared)))} "
                "with other devices. A model on a shared device must list only that device."
            )
