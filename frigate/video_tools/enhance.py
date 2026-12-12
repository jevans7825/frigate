"""Enhance a recorded frame: crop, upscale, denoise, sharpen, and lift contrast.

This is classic image processing, not AI upscaling: it can make plates,
faces, and text easier to read, but it can't add detail the camera never
recorded. Stacking several frames averages out sensor noise, which helps
most on still subjects such as a parked car.
"""

import logging
import subprocess as sp
from dataclasses import dataclass

import cv2
import numpy as np

from frigate.config import FfmpegConfig

logger = logging.getLogger(__name__)

MAX_OUTPUT_SIDE = 4096
MAX_STACK_FRAMES = 9


@dataclass(frozen=True)
class EnhanceOptions:
    # crop box, relative to the frame (0 to 1)
    x: float = 0.0
    y: float = 0.0
    w: float = 1.0
    h: float = 1.0
    scale: float = 2.0
    denoise: bool = True
    sharpen: float = 1.0
    contrast: bool = True
    stack: int = 1


def crop_relative(image: np.ndarray, opts: EnhanceOptions) -> np.ndarray:
    """Crop a box given relative to the frame, at least 8 pixels each way."""
    height, width = image.shape[:2]
    x = min(max(opts.x, 0.0), 1.0)
    y = min(max(opts.y, 0.0), 1.0)
    x1 = int(x * width)
    y1 = int(y * height)
    x2 = max(x1 + 8, int(min(x + max(opts.w, 0.0), 1.0) * width))
    y2 = max(y1 + 8, int(min(y + max(opts.h, 0.0), 1.0) * height))
    return image[y1 : min(y2, height), x1 : min(x2, width)]


def output_scale(shape: tuple[int, ...], scale: float) -> float:
    """The requested scale, lowered so the output stays a sane size."""
    longest = max(shape[0], shape[1])
    scale = min(max(scale, 1.0), 4.0)
    return min(scale, MAX_OUTPUT_SIDE / longest) if longest else 1.0


def enhance(frames: list[np.ndarray], opts: EnhanceOptions) -> np.ndarray:
    """Enhance one frame, or a stack of frames of the same scene."""
    crops = [crop_relative(frame, opts) for frame in frames]
    base_shape = crops[0].shape
    crops = [c for c in crops if c.shape == base_shape]

    if len(crops) > 1:
        image = np.mean(np.stack(crops).astype(np.float32), axis=0)
        image = np.clip(image, 0, 255).astype(np.uint8)
    else:
        image = np.array(crops[0], copy=True)

    if opts.denoise:
        # light settings: strong denoising smears the fine edges of text
        image = cv2.fastNlMeansDenoisingColored(image, None, 4, 4, 7, 21)

    scale = output_scale(image.shape, opts.scale)

    if scale > 1.0:
        image = cv2.resize(
            image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LANCZOS4
        )

    if opts.contrast:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
        lightness, a, b = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        image = cv2.cvtColor(
            cv2.merge((clahe.apply(lightness), a, b)), cv2.COLOR_LAB2BGR
        )

    if opts.sharpen > 0:
        amount = min(opts.sharpen, 3.0)
        blurred = cv2.GaussianBlur(image, (0, 0), sigmaX=1.5)
        image = cv2.addWeighted(image, 1 + amount, blurred, -amount, 0)

    result: np.ndarray = image
    return result


def read_frames(
    ffmpeg: FfmpegConfig, path: str, seek: float, count: int, timeout: int = 30
) -> list[np.ndarray]:
    """Decode `count` consecutive frames starting at `seek` in a segment."""
    count = min(max(count, 1), MAX_STACK_FRAMES)
    base = [
        ffmpeg.ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(seek, 0):.3f}",
        "-i",
        path,
    ]
    probe = base + [
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-c:v",
        "png",
        "pipe:",
    ]

    try:
        first = sp.run(probe, capture_output=True, timeout=timeout)
    except (sp.TimeoutExpired, OSError):
        logger.warning("Unable to read a frame from %s", path)
        return []

    image: np.ndarray | None = cv2.imdecode(
        np.frombuffer(first.stdout, np.uint8), cv2.IMREAD_COLOR
    )

    if image is None:
        return []

    if count == 1:
        return [image]

    height, width = image.shape[:2]
    raw = base + [
        "-frames:v",
        str(count),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "pipe:",
    ]

    try:
        result = sp.run(raw, capture_output=True, timeout=timeout)
    except (sp.TimeoutExpired, OSError):
        return [image]

    frame_size = height * width * 3
    frames: list[np.ndarray] = [
        np.frombuffer(result.stdout[i : i + frame_size], np.uint8).reshape(
            (height, width, 3)
        )
        for i in range(0, len(result.stdout) - frame_size + 1, frame_size)
    ]
    return frames or [image]
