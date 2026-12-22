"""Aiming a PTZ camera that can't say where it points.

Some cameras only take "move left at this speed" and "stop". Plate zoom
learns how far the picture shifts for each direction by making a few short
moves at home and measuring the shift between frames. It then times its
moves to bring a car to the middle of the picture.
"""

import json
import logging
import os
from dataclasses import asdict, dataclass

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# a measured shift below this share of the frame means the camera didn't move
MIN_SHIFT = 0.01
# phase correlation answers weaker than this are guesses
MIN_RESPONSE = 0.05
# features looked for in each frame, and the matches that must agree
FEATURES = 1500
MIN_MATCHES = 15
# moves shorter than this aren't worth sending
MIN_MOVE_S = 0.03
# moves longer than this would overshoot anything still in view
MAX_MOVE_S = 6.0
# the most a stop can seem to come early, from the stop command's own delay
MAX_EARLY_STOP_S = 0.5


@dataclass
class AxisRate:
    """How the picture shifts while one move direction runs.

    The shift after a move of t seconds is rate * (t - lag): the camera
    starts moving a little after the command, and lag covers that.
    """

    # picture shift per second, as (x, y) shares of the frame
    rate: tuple[float, float]
    lag: float


@dataclass
class Calibration:
    # the move that pans, as if measured with "Left"; None if it never moved
    pan: AxisRate | None
    # the move that tilts, as if measured with "Up"; None if it never moved
    tilt: AxisRate | None
    speed: int


def to_gray(frame: np.ndarray) -> np.ndarray:
    """A small grayscale copy, as float32, for phase correlation."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    height, width = gray.shape[:2]
    scale = 640 / max(width, 1)

    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    return gray.astype(np.float32)


def _feature_transform(a: np.ndarray, b: np.ndarray) -> np.ndarray | None:
    """The turn, scale and slide taking frame a to frame b, from features.

    Copes with the picture turning as well as sliding, which is what panning
    a camera that looks steeply down does.
    """
    orb = cv2.ORB_create(nfeatures=FEATURES)  # type: ignore[attr-defined]
    a8 = a.astype(np.uint8)
    b8 = b.astype(np.uint8)
    keys_a, desc_a = orb.detectAndCompute(a8, None)
    keys_b, desc_b = orb.detectAndCompute(b8, None)

    if desc_a is None or desc_b is None:
        return None

    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(desc_a, desc_b)

    if len(matches) < MIN_MATCHES:
        return None

    src = np.array([keys_a[m.queryIdx].pt for m in matches], dtype=np.float32)
    dst = np.array([keys_b[m.trainIdx].pt for m in matches], dtype=np.float32)
    # moving cars and people disagree with the camera's own move, and
    # RANSAC leaves them out
    transform, inliers = cv2.estimateAffinePartial2D(
        src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0
    )

    if transform is None or inliers is None or int(inliers.sum()) < MIN_MATCHES:
        return None

    result: np.ndarray = transform
    return result


def track_point(
    before: np.ndarray, after: np.ndarray, point: tuple[float, float]
) -> tuple[float, float] | None:
    """Where a point of the before frame is in the after frame.

    Points are shares of the frame. Returns None when the frames can't be
    matched, such as after a move too big to overlap.
    """
    a = to_gray(before)
    b = to_gray(after)

    if a.shape != b.shape:
        return None

    transform = _feature_transform(a, b)

    if transform is None:
        return None

    height, width = a.shape[:2]
    moved = transform @ np.array([point[0] * width, point[1] * height, 1.0])
    return float(moved[0]) / width, float(moved[1]) / height


def _feature_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float] | None:
    """How far the frame center moved, from matched features."""
    transform = _feature_transform(a, b)

    if transform is None:
        return None

    height, width = a.shape[:2]
    center = np.array([width / 2, height / 2, 1.0])
    moved = transform @ center
    return (
        float(moved[0] - center[0]) / width,
        float(moved[1] - center[1]) / height,
    )


def measure_shift(before: np.ndarray, after: np.ndarray) -> tuple[float, float] | None:
    """How far the picture moved between two frames, as shares of the frame.

    Matched features are tried first, since they cope with the picture
    turning; phase correlation covers scenes with too little detail.
    Returns None when the frames don't line up well enough to say.
    """
    a = to_gray(before)
    b = to_gray(after)

    if a.shape != b.shape:
        return None

    shift = _feature_shift(a, b)

    if shift is not None:
        return shift

    window = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
    (dx, dy), response = cv2.phaseCorrelate(a, b, window)

    if response < MIN_RESPONSE:
        return None

    return dx / a.shape[1], dy / a.shape[0]


def fit_rate(samples: list[tuple[float, tuple[float, float]]]) -> AxisRate | None:
    """Fit a rate and lag from (seconds, shift) samples of one direction."""
    if len(samples) < 2:
        return None

    (t1, s1), (t2, s2) = samples[0], samples[-1]

    if t2 == t1:
        return None

    rate = ((s2[0] - s1[0]) / (t2 - t1), (s2[1] - s1[1]) / (t2 - t1))
    speed_sq = rate[0] ** 2 + rate[1] ** 2

    if speed_sq <= 0 or np.hypot(*s2) < MIN_SHIFT:
        return None

    # how far into the first move the camera seems to have started; below
    # zero when the stop command arrives later than the start command did
    along = (s1[0] * rate[0] + s1[1] * rate[1]) / speed_sq
    lag = min(max(t1 - along, -MAX_EARLY_STOP_S), t1)
    return AxisRate(rate=(round(rate[0], 5), round(rate[1], 5)), lag=round(lag, 4))


def limit_moves(
    calibration: Calibration, moves: list[tuple[str, float]], most: float
) -> list[tuple[str, float]]:
    """Shorten moves so the picture is expected to shift at most this far.

    Keeps each step of a checked aim small enough that the frames before
    and after it still overlap, even if the camera is faster than learned.
    """
    expected = 0.0

    for op, seconds in moves:
        axis = calibration.pan if op in ("Left", "Right") else calibration.tilt

        if axis is not None:
            run = max(seconds - axis.lag, 0.0)
            expected = max(expected, float(np.hypot(*axis.rate)) * run)

    if expected <= most:
        return moves

    scale = most / expected
    limited = []

    for op, seconds in moves:
        axis = calibration.pan if op in ("Left", "Right") else calibration.tilt
        lag = axis.lag if axis is not None else 0.0
        duration = max(seconds - lag, 0.0) * scale + lag

        if duration >= MIN_MOVE_S:
            limited.append((op, round(duration, 3)))

    return limited


def plan_moves(
    calibration: Calibration, shift: tuple[float, float]
) -> list[tuple[str, float]]:
    """The timed moves that shift the picture by (x, y) shares of the frame.

    Pan and tilt are worked out together, so a camera mounted at an angle,
    whose pan also shifts the picture up or down, still lands on target.
    With only one direction calibrated, it gets as close as that one allows.

    Returns:
        (direction, seconds) pairs, such as [("Right", 0.4), ("Up", 1.2)]
    """
    pan, tilt = calibration.pan, calibration.tilt
    target = np.array(shift, dtype=np.float64)

    if pan is not None and tilt is not None:
        matrix = np.array(
            [[pan.rate[0], tilt.rate[0]], [pan.rate[1], tilt.rate[1]]],
            dtype=np.float64,
        )

        if abs(np.linalg.det(matrix)) < 1e-9:
            return []

        pan_s, tilt_s = np.linalg.solve(matrix, target)
    else:
        pan_s = tilt_s = 0.0

        for axis in (pan, tilt):
            if axis is None:
                continue

            rate = np.array(axis.rate, dtype=np.float64)
            seconds = float(rate @ target) / max(float(rate @ rate), 1e-12)

            if axis is pan:
                pan_s = seconds
            else:
                tilt_s = seconds

    moves = []

    for seconds, forward, back, axis in (
        (pan_s, "Left", "Right", pan),
        (tilt_s, "Up", "Down", tilt),
    ):
        if axis is None or abs(seconds) < MIN_MOVE_S:
            continue

        duration = min(abs(float(seconds)) + axis.lag, MAX_MOVE_S)

        if duration < MIN_MOVE_S:
            continue

        moves.append((forward if seconds > 0 else back, round(duration, 3)))

    return moves


# how far a correction learned during one aim may stray from the calibration
MIN_GAIN = 0.2
MAX_GAIN = 8.0


def scaled(calibration: Calibration, gains: tuple[float, float]) -> Calibration:
    """The calibration with its pan and tilt rates multiplied by gains."""

    def scale(axis: AxisRate | None, gain: float) -> AxisRate | None:
        if axis is None:
            return None

        return AxisRate(rate=(axis.rate[0] * gain, axis.rate[1] * gain), lag=axis.lag)

    return Calibration(
        pan=scale(calibration.pan, gains[0]),
        tilt=scale(calibration.tilt, gains[1]),
        speed=calibration.speed,
    )


def _move_shifts(
    calibration: Calibration, moves: list[tuple[str, float]]
) -> tuple[np.ndarray, np.ndarray]:
    """The picture shift each axis is expected to give for these moves."""
    shifts = [np.zeros(2), np.zeros(2)]

    for op, seconds in moves:
        index = 0 if op in ("Left", "Right") else 1
        axis = calibration.pan if index == 0 else calibration.tilt

        if axis is None:
            continue

        sign = 1.0 if op in ("Left", "Up") else -1.0
        run = max(seconds - axis.lag, 0.0)
        shifts[index] = shifts[index] + sign * run * np.array(axis.rate)

    return shifts[0], shifts[1]


def corrected_gains(
    calibration: Calibration,
    gains: tuple[float, float],
    moves: list[tuple[str, float]],
    observed: tuple[float, float],
) -> tuple[float, float]:
    """Pan and tilt gains that explain the shift a step really gave.

    The calibration is learned at home, where a camera looking steeply down
    turns the picture more than it slides it when panning. Tilted up toward
    a car on the street the same pan slides the picture several times as
    far, so each step of an aim relearns how far a second moves it.
    """
    current = scaled(calibration, gains)
    pan_shift, tilt_shift = _move_shifts(current, moves)
    seen = np.array(observed, dtype=np.float64)
    pan_on = float(np.hypot(*pan_shift)) > 1e-6
    tilt_on = float(np.hypot(*tilt_shift)) > 1e-6
    factors = [1.0, 1.0]

    if pan_on and tilt_on:
        matrix = np.column_stack([pan_shift, tilt_shift])

        if abs(np.linalg.det(matrix)) < 1e-9:
            return gains

        factors = [float(v) for v in np.linalg.solve(matrix, seen)]
    elif pan_on or tilt_on:
        shift = pan_shift if pan_on else tilt_shift
        factor = float(shift @ seen) / float(shift @ shift)
        factors[0 if pan_on else 1] = factor
    else:
        return gains

    new = []

    for gain, factor in zip(gains, factors):
        # a move that seemed to go backwards is a bad match, not a learned rate
        if factor <= 0:
            new.append(gain)
        else:
            new.append(min(max(gain * factor, MIN_GAIN), MAX_GAIN))

    return new[0], new[1]


def _axis(data: dict | None) -> AxisRate | None:
    if data is None:
        return None

    rate = data["rate"]
    return AxisRate(rate=(float(rate[0]), float(rate[1])), lag=float(data["lag"]))


def load_calibration(path: str) -> Calibration | None:
    """A saved calibration, or None if there isn't a usable one."""
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("Plate zoom ignored an unreadable calibration in %s", path)
        return None

    try:
        calibration = Calibration(
            pan=_axis(data.get("pan")),
            tilt=_axis(data.get("tilt")),
            speed=int(data["speed"]),
        )
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        logger.warning("Plate zoom ignored an unreadable calibration in %s", path)
        return None

    if calibration.pan is None and calibration.tilt is None:
        return None

    return calibration


def save_calibration(path: str, calibration: Calibration) -> None:
    """Keep a calibration for the next start."""
    os.makedirs(os.path.dirname(path), exist_ok=True)

    with open(path, "w") as f:
        json.dump(asdict(calibration), f, indent=2)
