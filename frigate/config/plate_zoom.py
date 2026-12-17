"""Configuration for plate zoom (fork addition).

Plate zoom uses a PTZ camera's optical zoom to take a close-up of a car that
stops in view, so its plate can be read, then sends the camera back home.
"""

from enum import Enum

from pydantic import Field

from frigate.util.env import EnvString

from .base import FrigateBaseModel

__all__ = [
    "PlateZoomCameraConfig",
    "PlateZoomConfig",
    "PlateZoomModeEnum",
    "RecordingReadConfig",
    "ReolinkApiConfig",
]


class PlateZoomModeEnum(str, Enum):
    absolute = "absolute"
    relative = "relative"


class ReolinkApiConfig(FrigateBaseModel):
    host: EnvString = Field(
        title="Host",
        description="The camera's address, such as 192.168.1.20.",
    )
    user: EnvString = Field(
        default="admin",
        title="User",
        description="User name for the camera.",
    )
    password: EnvString = Field(
        default="",
        title="Password",
        description="Password for the camera. Can use {FRIGATE_*} environment variables.",
    )
    channel: int = Field(
        default=0,
        ge=0,
        title="Channel",
        description="Camera channel, 0 for a camera on its own.",
    )
    aim: bool = Field(
        default=True,
        title="Aim at cars",
        description="Pan and tilt onto a car before zooming. The camera can't report where it points, so plate zoom first learns how far timed moves shift the picture, by making a few short moves from home.",
    )
    aim_speed: int = Field(
        default=8,
        ge=1,
        le=64,
        title="Aim speed",
        description="Pan and tilt speed for aiming, 1 to 64. Slower aims more finely.",
    )


class PlateZoomCameraConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Enable",
        description="Zoom in on stopped cars on this camera.",
    )
    labels: list[str] = Field(
        default_factory=lambda: ["car"],
        title="Labels",
        description="Object labels to zoom in on.",
    )
    zones: list[str] = Field(
        default_factory=list,
        title="Zones",
        description="Only zoom in on objects in one of these zones, such as a street zone. Leave empty for anywhere in view.",
    )
    stopped_seconds: float = Field(
        default=5.0,
        ge=1.0,
        le=600.0,
        title="Stopped for",
        description="Seconds a car must stay put before the camera zooms in on it.",
    )
    return_preset: str | None = Field(
        default=None,
        title="Home preset",
        description="ONVIF preset the camera returns to after each close-up. Defaults to the autotracking return preset, which is 'home' unless changed.",
    )
    zoom_mode: PlateZoomModeEnum = Field(
        default=PlateZoomModeEnum.absolute,
        title="Zoom mode",
        description="How zoom is sent to the camera: absolute (the camera's own zoom scale, most cameras) or relative (zoom together with the pan and tilt move).",
    )
    optical_zoom: float = Field(
        default=4.0,
        ge=1.0,
        le=60.0,
        title="Optical zoom",
        description="The camera's most optical zoom, such as 4 for a 4x lens. Used to work out how far to zoom.",
    )
    max_zoom: float = Field(
        default=1.0,
        gt=0.0,
        le=1.0,
        title="Most zoom",
        description="Share of the camera's zoom range to use at most, from 0 to 1.",
    )
    min_car_width: float = Field(
        default=0.015,
        ge=0.0,
        le=1.0,
        title="Smallest car",
        description="Cars narrower than this share of the frame width are left alone. Raise it to only zoom in on cars that stop close by: far-off cars are too small to aim at reliably, and their plates rarely come out.",
    )
    target_width: float = Field(
        default=0.5,
        gt=0.05,
        le=1.0,
        title="Close-up size",
        description="How wide the car should be in the close-up, as a share of the frame width.",
    )
    settle_seconds: float = Field(
        default=1.5,
        ge=0.0,
        le=10.0,
        title="Settle time",
        description="Seconds to wait after the camera stops moving, for focus and exposure to catch up.",
    )
    frames: int = Field(
        default=4,
        ge=1,
        le=10,
        title="Frames",
        description="Close-up frames to grab. The sharpest is kept and all are read for the plate vote.",
    )
    stream: str | None = Field(
        default=None,
        title="Stream",
        description="go2rtc stream to grab the close-up from. Defaults to a go2rtc stream with the camera's name, then the camera's record input.",
    )
    reolink: ReolinkApiConfig | None = Field(
        default=None,
        title="Reolink API",
        description="Move the camera with Reolink's own HTTP API instead of ONVIF. For Reolink PTZ cameras whose ONVIF has no PTZ, such as the RLC-423. It can only zoom on the frame center.",
    )
    cooldown: int = Field(
        default=120,
        ge=10,
        le=86400,
        title="Cooldown",
        description="Seconds between two close-ups on this camera.",
    )
    max_per_hour: int = Field(
        default=10,
        ge=1,
        le=120,
        title="Most per hour",
        description="The most close-ups on this camera in one hour, so a busy street doesn't keep the camera zoomed in.",
    )
    repeat_minutes: int = Field(
        default=60,
        ge=0,
        le=1440,
        title="Same spot wait",
        description="Minutes before a car in the same spot is zoomed in on again. Stops a parked car being zoomed in on each time it is tracked again.",
    )
    no_plate_minutes: int = Field(
        default=360,
        ge=0,
        le=10080,
        title="Wait after no plate",
        description="Minutes before a spot whose close-up showed no plate is tried again. A car parked side-on shows no plate however often it is zoomed in on.",
    )
    hold_labels: list[str] = Field(
        default_factory=lambda: ["person"],
        title="Hold for",
        description="Don't zoom in while one of these objects is moving in view, so the normal view keeps watching them.",
    )
    manual_hold: int = Field(
        default=300,
        ge=0,
        le=3600,
        title="Manual hold",
        description="Seconds to wait after someone moves the camera by hand before zooming in again.",
    )


class RecordingReadConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Read plates from recordings",
        description="After a car leaves, read its plate from the full resolution recording. The detect stream is often too small to read a plate that is clear in the recording.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Cameras to read recorded plates on. Leave empty for every camera with license plate recognition on.",
    )
    labels: list[str] = Field(
        default_factory=lambda: ["car", "motorcycle"],
        title="Objects",
        description="Objects whose plates are read.",
    )
    zones: list[str] = Field(
        default_factory=list,
        title="Zones",
        description="Only read objects that entered one of these zones. Leave empty for anywhere in view.",
    )
    min_car_width: float = Field(
        default=0.08,
        ge=0.0,
        le=1.0,
        title="Smallest car",
        description="Share of the frame width a car must cover to be read. Cars further away rarely show a readable plate.",
    )
    frames: int = Field(
        default=5,
        ge=1,
        le=9,
        title="Frames",
        description="Frames read around the car's best moment and voted on.",
    )
    max_per_hour: int = Field(
        default=30,
        ge=1,
        le=600,
        title="Reads per hour",
        description="Most reads per camera in an hour.",
    )


class PlateZoomConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable plate zoom",
        description="Zoom PTZ cameras in on stopped cars to take a close-up of the plate.",
    )
    cameras: dict[str, PlateZoomCameraConfig] = Field(
        default_factory=dict,
        title="Cameras",
        description="PTZ cameras that zoom in on stopped cars, with their settings.",
    )
    read_plate: bool = Field(
        default=True,
        title="Read plate",
        description="Read the plate in each close-up with the license plate recognition models. Needs license plate recognition turned on.",
    )
    min_confidence: float = Field(
        default=0.6,
        ge=0.0,
        le=1.0,
        title="Plate confidence",
        description="Least vote share a read needs before it is set as the tracked object's plate.",
    )
    recording_read: RecordingReadConfig = Field(
        default_factory=RecordingReadConfig,
        title="Read plates from recordings",
        description="Read the plates of cars that came close from the full resolution recording, after they leave.",
    )
    keep_days: int = Field(
        default=30,
        ge=1,
        le=365,
        title="Keep for",
        description="Days to keep close-ups.",
    )
