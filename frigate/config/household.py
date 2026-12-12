"""Configuration for household helpers: camera health, tamper, mail, and bins."""

import datetime
from enum import Enum
from typing import Self

from pydantic import Field, field_validator, model_validator

from .base import FrigateBaseModel

__all__ = [
    "BinCollectionConfig",
    "BinNightConfig",
    "CameraOfflineConfig",
    "HouseholdConfig",
    "MailAlertConfig",
    "TamperConfig",
    "WeekdayEnum",
]


class WeekdayEnum(str, Enum):
    monday = "monday"
    tuesday = "tuesday"
    wednesday = "wednesday"
    thursday = "thursday"
    friday = "friday"
    saturday = "saturday"
    sunday = "sunday"

    @property
    def index(self) -> int:
        """Weekday number as used by datetime.weekday(), Monday is 0."""
        return list(WeekdayEnum).index(self)


def _parse_clock(value: str) -> str:
    """Validate an HH:MM clock time and return it normalized."""
    try:
        parsed = datetime.datetime.strptime(value.strip(), "%H:%M")
    except ValueError as err:
        raise ValueError(f"Time must be HH:MM in 24 hour format, got {value}") from err

    return parsed.strftime("%H:%M")


class CameraOfflineConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Enable camera offline alerts",
        description="Raise a notice, MQTT state, and push notification when a camera stops sending frames.",
    )
    timeout: int = Field(
        default=60,
        ge=10,
        title="Offline timeout",
        description="Seconds a camera must send no frames before it is reported offline.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Cameras to watch. Leave empty to watch every enabled camera.",
    )


class TamperConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable tamper alerts",
        description="Alert when a camera looks covered, has been moved, or is out of focus.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Cameras to check. Leave empty to check every enabled camera.",
    )
    check_interval: int = Field(
        default=30,
        ge=5,
        title="Check interval",
        description="Seconds between tamper checks for each camera.",
    )
    confirm_checks: int = Field(
        default=3,
        ge=1,
        title="Confirm checks",
        description="Consecutive failed checks needed before an alert, so a passing truck or headlights do not trigger one.",
    )
    covered_threshold: float = Field(
        default=8.0,
        ge=0.0,
        title="Covered threshold",
        description="A frame whose brightness spread (standard deviation, 0 to 255) is below this looks covered or blacked out.",
    )
    moved_threshold: float = Field(
        default=0.45,
        gt=0.0,
        le=1.0,
        title="Moved threshold",
        description="Edge similarity to the reference view (0 to 1) below which the camera looks moved.",
    )
    blur_ratio: float = Field(
        default=0.35,
        gt=0.0,
        le=1.0,
        title="Blur ratio",
        description="Sharpness compared to the reference view below which the camera looks out of focus.",
    )
    reference_age: int = Field(
        default=24,
        ge=1,
        title="Reference age",
        description="Hours after which a healthy view replaces the stored reference, so slow changes like seasons and lighting do not cause alerts.",
    )


class MailAlertConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable mail alerts",
        description="Notify when someone reaches the letterbox zone.",
    )
    camera: str | None = Field(
        default=None,
        title="Camera",
        description="Camera that can see the letterbox.",
    )
    zone: str | None = Field(
        default=None,
        title="Letterbox zone",
        description="Zone on that camera drawn around the letterbox.",
    )
    labels: list[str] = Field(
        default_factory=lambda: ["person"],
        title="Labels",
        description="Object labels that count as a delivery, such as person or a courier logo label.",
    )
    min_time: float = Field(
        default=2.0,
        ge=0.0,
        title="Minimum time",
        description="Seconds an object must stay in the zone before it counts as a delivery.",
    )
    cooldown: int = Field(
        default=1800,
        ge=0,
        title="Cooldown",
        description="Seconds after a delivery before another one can be reported.",
    )
    ignore_labels_with_sub_label: list[str] = Field(
        default_factory=list,
        title="Ignore recognized people",
        description="Recognized names (sub labels) that never count as a delivery, such as household members.",
    )

    @model_validator(mode="after")
    def check_camera_and_zone(self) -> Self:
        if self.enabled and (not self.camera or not self.zone):
            raise ValueError("Mail alerts need both camera and zone when enabled")

        return self


class BinCollectionConfig(FrigateBaseModel):
    name: str = Field(
        title="Bin name",
        description="Name shown in the reminder, such as Recycling.",
    )
    weekday: WeekdayEnum = Field(
        title="Collection day",
        description="Day of the week the bin is collected.",
    )
    every_weeks: int = Field(
        default=1,
        ge=1,
        le=8,
        title="Every N weeks",
        description="Collect every this many weeks. Use 2 for fortnightly.",
    )
    start_date: datetime.date | None = Field(
        default=None,
        title="First collection",
        description="A known collection date, needed when every_weeks is more than 1 to know which week is on.",
    )

    @model_validator(mode="after")
    def check_start_date(self) -> Self:
        if self.every_weeks > 1 and self.start_date is None:
            raise ValueError(
                f"Bin {self.name} needs start_date when every_weeks is more than 1"
            )

        if self.start_date is not None and self.start_date.weekday() != (
            self.weekday.index
        ):
            raise ValueError(
                f"Bin {self.name} start_date is not a {self.weekday.value}"
            )

        return self


class BinNightConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable bin night reminders",
        description="Remind the household the evening before bins are collected.",
    )
    camera: str | None = Field(
        default=None,
        title="Camera",
        description="Camera that can see the kerb. Reminders go to people with notifications on for it, with its snapshot.",
    )
    reminder_time: str = Field(
        default="19:00",
        title="Reminder time",
        description="Time on the evening before collection to send the reminder, HH:MM.",
    )
    repeat_minutes: int = Field(
        default=60,
        ge=0,
        title="Repeat",
        description="Minutes between repeat reminders until marked done; 0 sends one reminder.",
    )
    repeat_until: str = Field(
        default="22:00",
        title="Repeat until",
        description="Last time on bin night to repeat the reminder, HH:MM.",
    )
    bins: list[BinCollectionConfig] = Field(
        default_factory=list,
        title="Bins",
        description="Bins and their collection schedule.",
    )

    @field_validator("reminder_time", "repeat_until")
    @classmethod
    def validate_clock(cls, value: str) -> str:
        return _parse_clock(value)

    @model_validator(mode="after")
    def check_bins(self) -> Self:
        if self.enabled and not self.bins:
            raise ValueError("Bin night reminders need at least one bin when enabled")

        if self.enabled and not self.camera:
            raise ValueError("Bin night reminders need a camera when enabled")

        return self


class HouseholdConfig(FrigateBaseModel):
    camera_offline: CameraOfflineConfig = Field(
        default_factory=CameraOfflineConfig,
        title="Camera offline alerts",
        description="Alerts when a camera stops sending video.",
    )
    tamper: TamperConfig = Field(
        default_factory=TamperConfig,
        title="Tamper alerts",
        description="Alerts when a camera is covered, moved, or out of focus.",
    )
    mail: MailAlertConfig = Field(
        default_factory=MailAlertConfig,
        title="Mail alerts",
        description="Mail's here alert when someone reaches the letterbox.",
    )
    bin_night: BinNightConfig = Field(
        default_factory=BinNightConfig,
        title="Bin night",
        description="Reminders to put the bins out.",
    )
