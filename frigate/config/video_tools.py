"""Configuration for video and clip tools: share links and highlight reels."""

import datetime

from pydantic import Field, field_validator

from .base import FrigateBaseModel

__all__ = [
    "HighlightReelConfig",
    "ShareLinksConfig",
    "VideoToolsConfig",
]


class ShareLinksConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Enable shareable clip links",
        description="Allow signed in users to create expiring links that play a clip without a Frigate login.",
    )
    default_expiry_hours: int = Field(
        default=24,
        ge=1,
        title="Default link lifetime",
        description="Hours a new share link stays valid when no lifetime is chosen.",
    )
    max_expiry_hours: int = Field(
        default=168,
        ge=1,
        title="Longest link lifetime",
        description="The longest lifetime, in hours, a share link may be given.",
    )
    max_clip_seconds: int = Field(
        default=600,
        ge=5,
        title="Longest shared clip",
        description="The longest clip, in seconds, a share link may cover.",
    )


class HighlightReelConfig(FrigateBaseModel):
    auto: bool = Field(
        default=False,
        title="Build daily highlight reels",
        description="Build a highlight reel of the previous day for each camera, every day at the set time. Reels appear on the Exports page.",
    )
    time: str = Field(
        default="00:30",
        title="Daily build time",
        description="Local time (HH:MM, 24 hour) to build the previous day's reels.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Cameras to build daily reels for. Leave empty for every camera that records.",
    )
    severity: list[str] = Field(
        default_factory=lambda: ["alert"],
        title="Review severities",
        description="Which review items go in a reel: alert, detection, or both.",
    )
    seconds_per_item: int = Field(
        default=8,
        ge=2,
        le=60,
        title="Seconds per item",
        description="How many seconds of each review item go in the reel.",
    )
    pre_roll: int = Field(
        default=2,
        ge=0,
        le=30,
        title="Seconds before each item",
        description="Seconds of video kept from before each review item starts.",
    )
    max_items: int = Field(
        default=60,
        ge=1,
        le=500,
        title="Most items per reel",
        description="The most review items a single reel may hold.",
    )

    @field_validator("time")
    @classmethod
    def validate_time(cls, value: str) -> str:
        try:
            parsed = datetime.datetime.strptime(value.strip(), "%H:%M")
        except ValueError as err:
            raise ValueError(
                f"Time must be HH:MM in 24 hour format, got {value}"
            ) from err

        return parsed.strftime("%H:%M")

    @field_validator("severity")
    @classmethod
    def validate_severity(cls, value: list[str]) -> list[str]:
        allowed = {"alert", "detection"}
        clean = [v.strip().lower() for v in value]

        for item in clean:
            if item not in allowed:
                raise ValueError(f"Severity must be alert or detection, got {item}")

        return clean or ["alert"]


class VideoToolsConfig(FrigateBaseModel):
    share_links: ShareLinksConfig = Field(
        default_factory=ShareLinksConfig,
        title="Share links",
        description="Expiring links that let someone without a Frigate login watch one clip.",
    )
    highlights: HighlightReelConfig = Field(
        default_factory=HighlightReelConfig,
        title="Highlight reels",
        description="Short videos stitched from a day's review items.",
    )
