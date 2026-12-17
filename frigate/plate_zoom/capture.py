"""Grabbing close-up frames from a camera's full resolution stream."""

import logging
import os
import subprocess as sp
import tempfile

import cv2
import numpy as np

from frigate.config import CameraConfig, FrigateConfig
from frigate.video_tools.enhance import sharpness

logger = logging.getLogger(__name__)

RESTREAM_URL = "rtsp://127.0.0.1:8554/{}"
# close-up frames are taken this many times a second, so a passing shake or
# a frame caught mid focus doesn't spoil all of them
GRAB_FPS = 3
# connecting and waiting for a key frame can take a few seconds
GRAB_TIMEOUT = 15


def stream_url(config: FrigateConfig, camera: CameraConfig, stream: str | None) -> str:
    """The stream to grab close-ups from.

    A go2rtc restream is preferred, since it doesn't open another connection
    to the camera, which many cameras limit.
    """
    if stream:
        return RESTREAM_URL.format(stream)

    streams = (config.go2rtc.model_dump().get("streams") or {}) if config.go2rtc else {}

    if camera.name in streams:
        return RESTREAM_URL.format(camera.name)

    for role in ("record", "detect"):
        for camera_input in camera.ffmpeg.inputs:
            if role in camera_input.roles:
                return str(camera_input.path)

    return str(camera.ffmpeg.inputs[0].path)


def grab_frames(ffmpeg_path: str, url: str, count: int) -> list[np.ndarray]:
    """Decode a few frames from a live stream, a fraction of a second apart."""
    command = [ffmpeg_path, "-hide_banner", "-loglevel", "error"]

    if url.startswith("rtsp"):
        command += ["-rtsp_transport", "tcp", "-timeout", "5000000"]

    with tempfile.TemporaryDirectory(prefix="plate_zoom_") as folder:
        command += [
            "-i",
            url,
            "-an",
            "-vf",
            f"fps={GRAB_FPS}",
            "-frames:v",
            str(count),
            "-q:v",
            "2",
            os.path.join(folder, "frame_%02d.jpg"),
        ]

        try:
            result = sp.run(command, capture_output=True, timeout=GRAB_TIMEOUT)
        except (sp.TimeoutExpired, OSError):
            logger.warning("Plate zoom could not grab frames in time")
            return []

        if result.returncode != 0:
            # the error can hold the stream address with its password
            logger.warning("Plate zoom could not grab frames from the stream")

        frames = []

        for name in sorted(os.listdir(folder)):
            image = cv2.imread(os.path.join(folder, name))

            if image is not None:
                frames.append(image)

        return frames


def crop_share(
    image: np.ndarray, crop: tuple[float, float, float, float]
) -> np.ndarray:
    """Cut a region given as shares of the frame out of an image."""
    height, width = image.shape[:2]
    left = int(crop[0] * width)
    top = int(crop[1] * height)
    right = max(int(crop[2] * width), left + 1)
    bottom = max(int(crop[3] * height), top + 1)
    return image[top:bottom, left:right]


def sharpest(frames: list[np.ndarray], crop: tuple[float, float, float, float]) -> int:
    """Index of the frame whose car area is sharpest."""
    scores = [sharpness(crop_share(frame, crop)) for frame in frames]
    return int(np.argmax(scores)) if scores else 0
