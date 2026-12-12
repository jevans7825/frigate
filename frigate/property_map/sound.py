"""Sound locator: place a sound on the map from how loud it was at each camera.

Sound gets quieter with distance, by about 6 dB each time the distance
doubles. When several cameras hear the same sound, the spot on the map whose
distances best explain the differences in loudness is where it most likely
came from. Microphones differ, so each camera can be given a level offset on
the map. With one camera the sound is only placed in front of it.
"""

import math
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from frigate.config.property_map import SoundLocatorConfig
from frigate.property_map.geometry import diagonal, heading
from frigate.property_map.layout import Layout

# grid cells across the longer side of the map when searching for the source
GRID = 80

# readings kept per camera, in seconds
KEEP_READINGS_S = 30


@dataclass
class Reading:
    time: float
    dbfs: float
    labels: list[str]


@dataclass
class Sound:
    id: str
    label: str
    start: float
    end: float
    # camera to its loudest level, with its offset applied
    levels: dict[str, float] = field(default_factory=dict)
    x: float | None = None
    y: float | None = None
    radius: float | None = None

    @property
    def loudest(self) -> str:
        return max(self.levels, key=lambda camera: self.levels[camera])

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "start_time": self.start,
            "end_time": self.end,
            "levels": {
                camera: round(level, 1) for camera, level in self.levels.items()
            },
            "loudest_camera": self.loudest,
            "x": self.x,
            "y": self.y,
            "radius": self.radius,
        }


def locate(
    levels: dict[str, float], layout: Layout
) -> tuple[float, float, float] | None:
    """The likeliest map point for a sound and how far off it may be.

    Args:
        levels: Camera to the sound's level there in dB, offsets applied
        layout: The map, for where each camera is

    Returns:
        x, y, and a radius in map units, or None if no camera is placed
    """
    placed = {
        camera: layout.cameras[camera] for camera in levels if camera in layout.cameras
    }

    if not placed:
        return None

    loudest = max(placed, key=lambda camera: levels[camera])
    anchor = placed[loudest]

    if len(placed) == 1:
        dx, dy = heading(anchor.direction)
        reach = anchor.range * 0.3
        return anchor.x + dx * reach, anchor.y + dy * reach, anchor.range * 0.6

    size = max(layout.width, layout.height)
    step = size / GRID
    xs = np.arange(step / 2, layout.width, step)
    ys = np.arange(step / 2, layout.height, step)
    gx, gy = np.meshgrid(xs, ys)
    floor = diagonal(layout) * 0.01
    names = list(placed)
    measured = np.array([levels[name] for name in names])

    # predicted level drop at each grid point, for each camera
    drops = np.stack(
        [
            20
            * np.log10(np.maximum(np.hypot(gx - placed[n].x, gy - placed[n].y), floor))
            for n in names
        ]
    )
    # the unknown source loudness is the one that best fits at each point
    source = np.mean(measured[:, None, None] + drops, axis=0)
    cost = np.mean((measured[:, None, None] - (source - drops)) ** 2, axis=0)

    # it should be within earshot of the camera that heard it loudest
    to_loudest = np.hypot(gx - anchor.x, gy - anchor.y)
    cost += np.where(to_loudest > anchor.range * 1.5, 25.0, 0.0)

    best = np.unravel_index(int(np.argmin(cost)), cost.shape)
    x = float(gx[best])
    y = float(gy[best])
    close = cost <= cost[best] + 3.0
    spread = math.sqrt(float(np.mean((gx[close] - x) ** 2 + (gy[close] - y) ** 2)))

    return round(x, 1), round(y, 1), round(max(spread, step), 1)


class SoundLocator:
    """Gathers what each camera heard into sounds. Not thread safe; lock outside."""

    def __init__(self, config: SoundLocatorConfig, layout: Layout) -> None:
        self.config = config
        self.layout = layout
        self._readings: dict[str, deque[Reading]] = {}
        self._open: list[Sound] = []

    def set_layout(self, layout: Layout) -> None:
        self.layout = layout

        for sound in self._open:
            self._place(sound)

    def _offset(self, camera: str) -> float:
        placement = self.layout.cameras.get(camera)
        return placement.audio_offset if placement else 0.0

    def hear(self, camera: str, time: float, dbfs: float, labels: list[str]) -> None:
        """Take one audio reading from a camera."""
        if not self.config.enabled:
            return

        readings = self._readings.setdefault(camera, deque())
        readings.append(Reading(time, dbfs, labels))

        while readings and time - readings[0].time > KEEP_READINGS_S:
            readings.popleft()

        # a quieter camera may report just after the one that named the sound
        window = self.config.window

        for heard in self._open:
            if heard.start - window <= time <= heard.end + window:
                level = dbfs + self._offset(camera)
                heard.levels[camera] = max(heard.levels.get(camera, level), level)
                self._place(heard)

        for label in labels:
            sound = next(
                (
                    s
                    for s in self._open
                    if s.label == label and time - s.end <= self.config.merge_gap
                ),
                None,
            )

            if sound is None:
                sound = Sound(
                    id=f"{time:.0f}-{uuid.uuid4().hex[:8]}",
                    label=label,
                    start=time,
                    end=time,
                )
                self._open.append(sound)

            sound.end = max(sound.end, time)
            self._gather(sound, time)
            self._place(sound)

    def _gather(self, sound: Sound, time: float) -> None:
        """Take every camera's loudest level within the window around a moment."""
        window = self.config.window

        for camera, readings in self._readings.items():
            near = [r.dbfs for r in readings if abs(r.time - time) <= window]

            if near:
                level = max(near) + self._offset(camera)
                sound.levels[camera] = max(sound.levels.get(camera, level), level)

    def _place(self, sound: Sound) -> None:
        if not sound.levels:
            return

        found = locate(sound.levels, self.layout)

        if found is not None:
            sound.x, sound.y, sound.radius = found

    def finish(self, now: float) -> list[Sound]:
        """Sounds not heard again within the merge gap, now complete."""
        done = [s for s in self._open if now - s.end > self.config.merge_gap]

        for sound in done:
            # late readings from other cameras may have arrived since
            self._gather(sound, sound.start)
            self._place(sound)

        self._open = [s for s in self._open if s not in done]
        return done

    def active(self) -> list[Sound]:
        return list(self._open)

    def levels_now(self, now: float) -> dict[str, float]:
        """Each camera's most recent level within the last few seconds."""
        return {
            camera: readings[-1].dbfs
            for camera, readings in self._readings.items()
            if readings and now - readings[-1].time <= 3
        }
