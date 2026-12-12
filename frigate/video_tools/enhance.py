"""Enhance a recorded frame: crop, upscale, denoise, sharpen, and lift contrast.

The classic pipeline is plain image processing: it can make plates, faces,
and text easier to read, but it can't add detail the camera never recorded.
Stacking several frames spread over a few seconds removes most noise and
compression blocking. The subject is followed from frame to frame, so this
works on a passing car as well as a parked one, and the small sub-pixel
shifts between frames give back a little real detail when they are combined.

The optional AI upscaler (see upscaler.py) is different: it draws plausible
detail, which looks crisper but may not be what was there. Results that used
it are always marked as AI.
"""

import logging
import subprocess as sp
from dataclasses import dataclass, field

import cv2
import numpy as np

from frigate.config import FfmpegConfig
from frigate.video_tools.straighten import straighten
from frigate.video_tools.upscaler import ai_upscale

logger = logging.getLogger(__name__)

MAX_OUTPUT_SIDE = 4096
MAX_STACK_FRAMES = 15
# frames per second sampled for stacking: far enough apart that each one
# carries different noise and compression errors
STACK_SAMPLE_FPS = 4
MIN_ALIGN_CORRELATION = 0.85
# how alike a spot in the next frame must be to count as the same subject
MIN_TRACK_MATCH = 0.5
# frames much blurrier than the rest (motion blur, refocus) are left out
MIN_RELATIVE_SHARPNESS = 0.6
# pixels further than this many deviations from the median are outliers,
# such as a bird or a headlight flare in one frame
CLIP_DEVIATIONS = 2.5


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
    straighten: bool = False
    ai: bool = False


@dataclass
class EnhanceResult:
    image: np.ndarray
    # frames combined into the image, and frames read
    used: int = 1
    total: int = 1
    # whether the AI upscaler drew the image
    ai: bool = False
    # the lined up crops before they were combined, for reading text
    layers: list[np.ndarray] = field(default_factory=list)


def crop_box(shape: tuple[int, ...], opts: EnhanceOptions) -> tuple[int, int, int, int]:
    """The crop box in pixels (x1, y1, x2, y2), at least 8 pixels each way."""
    height, width = shape[:2]
    x = min(max(opts.x, 0.0), 1.0)
    y = min(max(opts.y, 0.0), 1.0)
    x1 = min(int(x * width), max(width - 8, 0))
    y1 = min(int(y * height), max(height - 8, 0))
    x2 = max(x1 + 8, int(min(x + max(opts.w, 0.0), 1.0) * width))
    y2 = max(y1 + 8, int(min(y + max(opts.h, 0.0), 1.0) * height))
    return x1, y1, min(x2, width), min(y2, height)


def crop_relative(image: np.ndarray, opts: EnhanceOptions) -> np.ndarray:
    """Crop a box given relative to the frame, at least 8 pixels each way."""
    x1, y1, x2, y2 = crop_box(image.shape, opts)
    return image[y1:y2, x1:x2]


def output_scale(shape: tuple[int, ...], scale: float) -> float:
    """The requested scale, lowered so the output stays a sane size."""
    longest = max(shape[0], shape[1])
    scale = min(max(scale, 1.0), 4.0)
    return min(scale, MAX_OUTPUT_SIDE / longest) if longest else 1.0


def _gray(image: np.ndarray) -> np.ndarray:
    gray: np.ndarray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return gray


def find_subject(
    frame: np.ndarray, template: np.ndarray, x: int, y: int
) -> tuple[int, int] | None:
    """Find the template in a grayscale frame near (x, y), its last place.

    Returns the new top left corner, or None when nothing nearby looks
    enough like it (the subject left, or something passed in front).
    """
    height, width = template.shape[:2]
    frame_h, frame_w = frame.shape[:2]
    # a car crossing the frame can move its own length between samples
    margin = max(width, height, 16)
    sx1 = max(x - margin, 0)
    sy1 = max(y - margin, 0)
    sx2 = min(x + width + margin, frame_w)
    sy2 = min(y + height + margin, frame_h)
    window = frame[sy1:sy2, sx1:sx2]

    if window.shape[0] < height or window.shape[1] < width:
        return None

    scores = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
    _, best, _, location = cv2.minMaxLoc(scores)

    if not np.isfinite(best) or best < MIN_TRACK_MATCH:
        return None

    return sx1 + location[0], sy1 + location[1]


def track_subject(frames: list[np.ndarray], opts: EnhanceOptions) -> list[np.ndarray]:
    """Crop the subject out of every frame, following it if it moves.

    frames[0] is the frame the box was drawn on. The rest are in time order
    around it, so the subject is followed outward from the middle, one step
    at a time, and a direction stops where it is lost. A box over most of
    the frame, or over a plain area, has nothing to follow, so it stays put.
    """
    reference = frames[0]
    x1, y1, x2, y2 = crop_box(reference.shape, opts)
    template = reference[y1:y2, x1:x2]
    others = [f for f in frames[1:] if f.shape == reference.shape]
    crops = [template]
    frame_h, frame_w = reference.shape[:2]
    width, height = x2 - x1, y2 - y1
    gray_template = _gray(template)
    followable = (width < frame_w * 0.8 or height < frame_h * 0.8) and float(
        gray_template.std()
    ) > 4.0

    if not followable:
        return crops + [f[y1:y2, x1:x2] for f in others]

    middle = len(others) // 2

    for order in (range(middle, len(others)), range(middle - 1, -1, -1)):
        x, y = x1, y1

        for i in order:
            found = find_subject(_gray(others[i]), gray_template, x, y)

            if found is None:
                break

            x, y = found
            crops.append(others[i][y : y + height, x : x + width])

    return crops


def align_to(reference: np.ndarray, image: np.ndarray) -> np.ndarray | None:
    """Warp `image` onto `reference`, or None when they don't line up.

    A shift is found first. Then a full affine warp is tried from there,
    which also covers a subject that grows, shrinks, or turns slightly as it
    moves; it is kept only if it fits at least as well as the shift.
    """
    ref_gray = _gray(reference).astype(np.float32)
    img_gray = _gray(image).astype(np.float32)
    mask = np.full(ref_gray.shape, 255, dtype=np.uint8)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-4)
    warp: np.ndarray = np.eye(2, 3, dtype=np.float32)

    try:
        correlation, warp = cv2.findTransformECC(
            ref_gray, img_gray, warp, cv2.MOTION_TRANSLATION, criteria, mask, 5
        )
    except cv2.error:
        return None

    try:
        affine_correlation, affine = cv2.findTransformECC(
            ref_gray, img_gray, warp.copy(), cv2.MOTION_AFFINE, criteria, mask, 5
        )
    except cv2.error:
        affine_correlation, affine = -1.0, warp

    # an affine warp that drifts far from the shift has latched onto noise
    if (
        affine_correlation >= correlation
        and np.abs(affine[:, :2] - np.eye(2)).max() < 0.2
    ):
        correlation, warp = affine_correlation, affine

    # a low match means the subject changed or something passed in front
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


def sharpness(image: np.ndarray) -> float:
    """How much fine edge detail an image has (variance of the Laplacian)."""
    return float(cv2.Laplacian(_gray(image), cv2.CV_64F).var())


def combine(layers: list[np.ndarray]) -> np.ndarray:
    """Average lined up layers, leaving out pixels that disagree with the rest.

    A plain average removes the most noise, but one frame with a passing
    bird or a flare would smear it into the result. A median ignores those
    but keeps more noise. So each pixel is averaged over the layers that are
    close to its median.
    """
    stack = np.stack(layers).astype(np.float32)
    median = np.median(stack, axis=0)
    deviation = np.abs(stack - median)
    spread = np.median(deviation, axis=0) * 1.4826 + 3.0
    keep = deviation <= CLIP_DEVIATIONS * spread
    total = (stack * keep).sum(axis=0)
    count = np.maximum(keep.sum(axis=0), 1)
    result: np.ndarray = np.clip(np.round(total / count), 0, 255).astype(np.uint8)
    return result


def _resize(image: np.ndarray, scale: float) -> np.ndarray:
    if abs(scale - 1.0) < 1e-3:
        return image

    resized: np.ndarray = cv2.resize(
        image,
        None,
        fx=scale,
        fy=scale,
        interpolation=cv2.INTER_LANCZOS4 if scale > 1 else cv2.INTER_AREA,
    )
    return resized


def enhance_frames(frames: list[np.ndarray], opts: EnhanceOptions) -> EnhanceResult:
    """Enhance one frame, or a stack of frames of the same subject.

    The first frame is the reference: the one the crop box was drawn on.
    With several frames, the subject is cropped from each, upscaled, lined
    up with the reference, and combined. Spaced frames carry different noise
    and compression errors, so combining keeps the real detail and drops
    most of the rest. That is cleaner than a heavy denoise filter, which
    smears the fine edges of letters.
    """
    crops = track_subject(frames, opts)
    base_shape = crops[0].shape
    crops = [c for c in crops if c.shape == base_shape]
    scale = output_scale(base_shape, opts.scale)
    # the AI model upscales by itself, so frames are combined at camera size
    work_scale = 1.0 if opts.ai else scale

    reference = _resize(crops[0], work_scale)
    layers = [reference]

    for crop in crops[1:]:
        aligned = align_to(reference, _resize(crop, work_scale))

        if aligned is not None:
            layers.append(aligned)

    if len(layers) > 2:
        detail = [sharpness(layer) for layer in layers]
        floor = MIN_RELATIVE_SHARPNESS * float(np.median(detail))
        # the reference always stays: it is the moment the user picked
        layers = [layers[0]] + [
            layer for layer, d in zip(layers[1:], detail[1:]) if d >= floor
        ]

    image = combine(layers) if len(layers) > 1 else np.array(reference, copy=True)
    used_ai = False

    if opts.ai:
        drawn = ai_upscale(image)

        if drawn is not None:
            used_ai = True
            image = cv2.resize(
                drawn,
                (round(base_shape[1] * scale), round(base_shape[0] * scale)),
                interpolation=cv2.INTER_AREA,
            )
        else:
            image = _resize(image, scale)

    if opts.denoise and not used_ai and len(layers) < 3:
        # light settings: strong denoising smears the fine edges of text
        image = cv2.fastNlMeansDenoisingColored(image, None, 4, 4, 7, 21)

    if opts.straighten:
        image = straighten(image)

    if opts.contrast:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
        lightness, a, b = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
        image = cv2.cvtColor(
            cv2.merge((clahe.apply(lightness), a, b)), cv2.COLOR_LAB2BGR
        )

    if opts.sharpen > 0:
        # match the blur to the upscale so it sharpens real edges, not the
        # interpolation steps, and keep it gentle to avoid halos; the AI
        # output is already crisp, so it gets less
        amount = min(opts.sharpen, 3.0) * (0.3 if used_ai else 0.7)
        sigma = max(1.0, 0.8 * scale)
        blurred = cv2.GaussianBlur(image, (0, 0), sigmaX=sigma)
        image = cv2.addWeighted(image, 1 + amount, blurred, -amount, 0)

    logger.debug(
        "Enhanced frame with %d of %d frames combined (ai: %s)",
        len(layers),
        len(frames),
        used_ai,
    )
    return EnhanceResult(
        image=image,
        used=len(layers),
        total=len(frames),
        ai=used_ai,
        layers=layers,
    )


def enhance(frames: list[np.ndarray], opts: EnhanceOptions) -> np.ndarray:
    """Enhance one frame, or a stack of frames, and return only the image."""
    return enhance_frames(frames, opts).image


def read_frames(
    ffmpeg: FfmpegConfig, path: str, seek: float, count: int, timeout: int = 30
) -> list[np.ndarray]:
    """Decode the frame at `seek`, plus more frames around it for stacking.

    The first frame returned is always the one at `seek`. Extra frames are
    sampled a quarter second apart, centered on `seek`, in time order.
    Consecutive frames are only 1/fps apart and usually share the same
    compression errors, so stacking them changes almost nothing.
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
