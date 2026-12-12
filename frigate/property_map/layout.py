"""The property map layout: where each camera sits and what it sees.

The layout is drawn in the UI and kept in the database, so it can change
without a restart. Points are in map units, the pixels of the map image.
"""

import logging
import time

from pydantic import BaseModel, Field, field_validator

from frigate.models import PropertyMap

logger = logging.getLogger(__name__)

LAYOUT_ID = "default"

# the blank map used before an image is uploaded
DEFAULT_WIDTH = 1000
DEFAULT_HEIGHT = 700


class CalibrationPair(BaseModel):
    """A spot on the ground seen in the camera's frame and found on the map."""

    # x and y as fractions of the frame
    frame: tuple[float, float]
    # x and y in map units
    map: tuple[float, float]


class CameraPlacement(BaseModel):
    x: float
    y: float
    # degrees clockwise from the top of the map
    direction: float = 0.0
    fov: float = Field(default=90.0, ge=5.0, le=360.0)
    range: float = Field(default=200.0, gt=0)
    calibration: list[CalibrationPair] = Field(default_factory=list)
    # added to the camera's loudness so microphones that hear quieter or
    # louder than the rest can be evened out
    audio_offset: float = Field(default=0.0, ge=-40.0, le=40.0)

    @field_validator("direction")
    @classmethod
    def wrap_direction(cls, value: float) -> float:
        return value % 360


class Layout(BaseModel):
    width: int = Field(default=DEFAULT_WIDTH, ge=50, le=20000)
    height: int = Field(default=DEFAULT_HEIGHT, ge=50, le=20000)
    # meters per map unit, if the map has been given a scale
    meters_per_unit: float | None = Field(default=None, gt=0)
    cameras: dict[str, CameraPlacement] = Field(default_factory=dict)
    # lines that block a camera's view, such as house walls and fences
    walls: list[list[tuple[float, float]]] = Field(default_factory=list)
    # the outline of the property, for the share of it that is covered
    boundary: list[tuple[float, float]] = Field(default_factory=list)
    # pairs of cameras a person can walk between; empty means any pair
    links: list[tuple[str, str]] = Field(default_factory=list)

    def linked(self, a: str, b: str) -> bool:
        """Whether a person can walk from camera a to camera b."""
        if not self.links:
            return True

        return any({a, b} == {x, y} for x, y in self.links)

    def without_cameras(self, hidden: set[str]) -> "Layout":
        """A copy without the given cameras, for users who can't see them."""
        return self.model_copy(
            update={
                "cameras": {
                    name: placement
                    for name, placement in self.cameras.items()
                    if name not in hidden
                },
                "links": [
                    (a, b) for a, b in self.links if a not in hidden and b not in hidden
                ],
            }
        )


def load_layout() -> tuple[Layout, str]:
    """The saved layout and its image path, or an empty layout."""
    try:
        row = PropertyMap.get_or_none(PropertyMap.id == LAYOUT_ID)
    except Exception:
        logger.exception("Failed to read the property map")
        return Layout(), ""

    if row is None:
        return Layout(), ""

    try:
        return Layout.model_validate(row.layout or {}), row.image or ""
    except ValueError:
        logger.warning("The saved property map is not valid, starting empty")
        return Layout(), row.image or ""


def save_layout(layout: Layout, image: str | None = None) -> None:
    """Store the layout, and the image path when given."""
    values = {
        "layout": layout.model_dump(mode="json"),
        "updated_at": time.time(),
    }

    if image is not None:
        values["image"] = image

    updated = PropertyMap.update(**values).where(PropertyMap.id == LAYOUT_ID).execute()

    if not updated:
        PropertyMap.create(id=LAYOUT_ID, image=image or "", **values)
