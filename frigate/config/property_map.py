"""Configuration for the property map features (fork addition).

Where each camera sits on the map is drawn in the UI and kept in the database,
so only the tracking and sound settings live here.
"""

from pydantic import Field

from .base import FrigateBaseModel

__all__ = [
    "CrossCameraConfig",
    "PropertyMapConfig",
    "SoundLocatorConfig",
]


class CrossCameraConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Cross-camera tracking",
        description="Link an object that leaves one camera to the same kind of object showing up on another, so it can be followed across cameras.",
    )
    labels: list[str] = Field(
        default_factory=lambda: ["person"],
        title="Labels to track",
        description="Object labels followed from camera to camera.",
    )
    max_gap: int = Field(
        default=30,
        ge=1,
        le=600,
        title="Longest gap",
        description="Seconds an object may be out of view between two cameras and still be linked.",
    )
    max_speed: float = Field(
        default=4.0,
        gt=0,
        title="Fastest speed",
        description="Fastest believable speed in meters per second between cameras. Used only when the map has a scale.",
    )
    min_score: float = Field(
        default=0.5,
        ge=0,
        le=1,
        title="Lowest link score",
        description="Links scored below this, from 0 to 1, are not made.",
    )
    retain_days: int = Field(
        default=30,
        ge=1,
        title="Days of history",
        description="Days of cross-camera links to keep.",
    )


class SoundLocatorConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Sound locator",
        description="Place each sound the cameras hear on the property map, from how loud it was at each camera.",
    )
    window: float = Field(
        default=2.0,
        gt=0,
        le=10,
        title="Listening window",
        description="Seconds around a sound in which other cameras' loudness is compared.",
    )
    merge_gap: float = Field(
        default=10.0,
        ge=1,
        le=120,
        title="Merge gap",
        description="Repeats of the same sound closer together than this many seconds count as one sound.",
    )
    retain_days: int = Field(
        default=30,
        ge=1,
        title="Days of history",
        description="Days of located sounds to keep.",
    )


class PropertyMapConfig(FrigateBaseModel):
    cross_camera: CrossCameraConfig = Field(
        default_factory=CrossCameraConfig,
        title="Cross-camera tracking",
        description="Follow a person from one camera to the next.",
    )
    sound_locator: SoundLocatorConfig = Field(
        default_factory=SoundLocatorConfig,
        title="Sound locator",
        description="Show where on the property a sound came from.",
    )
