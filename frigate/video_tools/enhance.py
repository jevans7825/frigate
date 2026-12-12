"""Enhance a recorded frame: crop, upscale, denoise, sharpen, and lift contrast.

This is classic image processing, not AI upscaling: it can make plates,
faces, and text easier to read, but it can't add detail the camera never
recorded. Stacking several frames spread over a few seconds removes most noise and
compression blocking, which helps most on still subjects such as a parked
car.
"""

import logging
import subprocess as sp
from dataclasses import dataclass

import cv2
import numpy as np

from frigate.config import FfmpegConfig

logger = logging.getLogger(__name__)

MAX_OUTPUT_SIDE = 4096
MAX_STACK_FRAMES = 15
# frames per second sampled for stacking: far enough apart that each one
# carries different noise and compression errors
STACK_SAMPLE_FPS = 4
MIN_ALIGN_CORRELATION = 0.85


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


def align_to(reference: np.ndarray, image: np.ndarray) -> np.ndarray | None:
    """Shift `image` onto `reference`, or None when they don't line up.

    Frames a fraction of a second apart move by a pixel or two from camera
    shake and compression. Lining them up before stacking keeps edges sharp
    instead of doubling them.
    """
    ref_gray = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY).astype(np.float32)
    img_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    warp: np.ndarray = np.eye(2, 3, dtype=np.float32)
    mask = np.full(ref_gray.shape, 255, dtype=np.uint8)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-4)

    try:
        correlation, warp = cv2.findTransformECC(
            ref_gray, img_gray, warp, cv2.MOTION_TRANSLATION, criteria, mask, 5
        )
    except cv2.error:
        return None

    # a low match means the subject moved or something passed in front
    if correlation < MIN_ALIGN_CORRELATION:
        return None

    aligned: np.ndarray = cv2.warpAffine(
        image,
        warp,
        (reference.shape[1], reference.shape[0]),
        flags=cv2.INTER_LANCZOS4 | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_REFLECT,
    )
    return aligned


def enhance(frames: list[np.ndarray], opts: EnhanceOptions) -> np.ndarray:
    """Enhance one frame, or a stack of frames of the same scene.

    The first frame is the reference: the one the crop box was drawn on.
    With several frames, each crop is upscaled, aligned to the reference,
    and combined with a per-pixel median. Spaced frames carry different
    noise and compression errors, so the median keeps the real detail and
    drops most of the rest. That is cleaner than a heavy denoise filter,
    which smears the fine edges of letters.
    """
    crops = [crop_relative(frame, opts) for frame in frames]
    base_shape = crops[0].shape
    crops = [c for c in crops if c.shape == base_shape]
    scale = output_scale(base_shape, opts.scale)

    def upscale(image: np.ndarray) -> np.ndarray:
        if scale <= 1.0:
            return image
        resized: np.ndarray = cv2.resize(
            image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LANCZOS4
        )
        return resized

    stacked = 1

    if len(crops) > 1:
        reference = upscale(crops[0])
        layers = [reference]

        for crop in crops[1:]:
            aligned = align_to(reference, upscale(crop))

            if aligned is not None:
                layers.append(aligned)

        stacked = len(layers)
        image = np.median(np.stack(layers), axis=0).astype(np.uint8)
    else:
        image = np.array(crops[0], copy=True)

    if opts.denoise and stacked < 3:
        # light settings: strong denoising smears the fine edges of text
        image = cv2.fastNlMeansDenoisingColored(image, None, 4, 4, 7, 21)

    if len(crops) <= 1:
        image = upscale(image)

    if opts.contrast:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
        lightness, a, b = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
        image = cv2.cvtColor(
            cv2.merge((clahe.apply(lightness), a, b)), cv2.COLOR_LAB2BGR
        )

    if opts.sharpen > 0:
        # match the blur to the upscale so it sharpens real edges, not the
        # interpolation steps, and keep it gentle to avoid halos
        amount = min(opts.sharpen, 3.0) * 0.7
        sigma = max(1.0, 0.8 * scale)
        blurred = cv2.GaussianBlur(image, (0, 0), sigmaX=sigma)
        image = cv2.addWeighted(image, 1 + amount, blurred, -amount, 0)

    logger.debug("Enhanced frame with %d of %d frames stacked", stacked, len(frames))
    result: np.ndarray = image
    return result


def read_frames(
    ffmpeg: FfmpegConfig, path: str, seek: float, count: int, timeout: int = 30
) -> list[np.ndarray]:
    """Decode the frame at `seek`, plus more frames around it for stacking.

    The first frame returned is always the one at `seek`. Extra frames are
    sampled a quarter second apart, centered on `seek`. Consecutive frames
    are only 1/fps apart and usually share the same compression errors, so
    stacking them changes almost nothing.
    """
    count = min(max(count, 1), MAX_STACK_FRAMES)

    def base(start: float) -> list[str]:
        return [
            ffmpeg.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{max(start, 0):.3f}",
            "-i",
            path,
        ]

    probe = base(seek) + [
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
    span = (count - 1) / STACK_SAMPLE_FPS
    raw = base(seek - span / 2) + [
        "-vf",
        f"fps={STACK_SAMPLE_FPS}",
        "-frames:v",
        str(count - 1),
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
    frames: list[np.ndarray] = [image] + [
        np.frombuffer(result.stdout[i : i + frame_size], np.uint8).reshape(
            (height, width, 3)
        )
        for i in range(0, len(result.stdout) - frame_size + 1, frame_size)
    ]
    return frames
