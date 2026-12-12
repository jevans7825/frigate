"""Camera offline tracking and tamper analysis.

Everything here is plain logic over numbers and frames, so it can be tested
without cameras. The monitor feeds it samples and acts on what it returns.
"""

from dataclasses import dataclass, field
from enum import Enum

import cv2
import numpy as np

# frames are shrunk to this width before analysis; tamper signs are coarse
ANALYSIS_WIDTH = 320

# a frame whose color channels differ by less than this on average is an
# infrared (night) view, which keeps its own reference
IR_CHANNEL_DIFF = 4.0

# edges this many pixels apart still count as the same edge, so small
# vibration or a slightly different crop does not look like a move
EDGE_TOLERANCE_PX = 3

# a reference with fewer edge pixels than this fraction gives no move signal
MIN_EDGE_FRACTION = 0.005


@dataclass
class OfflineChange:
    camera: str
    offline: bool
    # seconds the camera has been without frames, or was offline for
    duration: float


class OfflineTracker:
    """Find cameras that have sent no frames for longer than a timeout."""

    def __init__(self, timeout: float) -> None:
        self.timeout = timeout
        self._zero_since: dict[str, float] = {}
        self._offline_since: dict[str, float] = {}

    def is_offline(self, camera: str) -> bool:
        return camera in self._offline_since

    def offline_cameras(self) -> dict[str, float]:
        """Cameras reported offline and since when."""
        return dict(self._offline_since)

    def forget(self, camera: str) -> None:
        """Stop tracking a camera, for example when it is disabled."""
        self._zero_since.pop(camera, None)
        self._offline_since.pop(camera, None)

    def update(self, camera: str, fps: float, now: float) -> OfflineChange | None:
        """Record a camera's fps sample and return a change of state, if any."""
        if fps > 0:
            self._zero_since.pop(camera, None)
            since = self._offline_since.pop(camera, None)

            if since is not None:
                return OfflineChange(camera, False, now - since)

            return None

        since = self._zero_since.setdefault(camera, now)

        if camera not in self._offline_since and now - since >= self.timeout:
            self._offline_since[camera] = since
            return OfflineChange(camera, True, now - since)

        return None


class TamperReason(str, Enum):
    covered = "covered"
    moved = "moved"
    blurred = "blurred"


@dataclass
class FrameSignature:
    """The parts of a frame that tamper checks compare."""

    gray: np.ndarray
    edges: np.ndarray
    brightness_std: float
    sharpness: float
    infrared: bool


def is_infrared(frame_bgr: np.ndarray) -> bool:
    """Whether a frame is a grayscale (infrared night) image."""
    small = frame_bgr[::8, ::8].astype(np.int16)
    diff = np.abs(small[:, :, 0] - small[:, :, 1]) + np.abs(
        small[:, :, 1] - small[:, :, 2]
    )
    return float(diff.mean()) < IR_CHANNEL_DIFF


def frame_signature(frame_bgr: np.ndarray) -> FrameSignature:
    """Shrink a BGR frame and measure brightness spread, sharpness, and edges."""
    height, width = frame_bgr.shape[:2]
    scale = ANALYSIS_WIDTH / width
    small = cv2.resize(
        frame_bgr,
        (ANALYSIS_WIDTH, max(1, int(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)

    return FrameSignature(
        gray=gray,
        edges=edges,
        brightness_std=float(gray.std()),
        sharpness=float(cv2.Laplacian(gray, cv2.CV_64F).var()),
        infrared=is_infrared(small),
    )


def edge_similarity(reference: np.ndarray, current: np.ndarray) -> float | None:
    """How much of the reference's edge structure the current view keeps, 0 to 1.

    Each side's edges are matched against the other's widened edges, and the
    lower of the two scores is used. A view that loses its edges (moved away)
    and a view that gains new ones (pointed somewhere else) both score low.

    Returns:
        The similarity, or None if the reference has too few edges to judge
    """
    if reference.shape != current.shape:
        current = cv2.resize(
            current,
            (reference.shape[1], reference.shape[0]),
            interpolation=cv2.INTER_NEAREST,
        )

    ref_count = int(np.count_nonzero(reference))
    cur_count = int(np.count_nonzero(current))

    if ref_count < reference.size * MIN_EDGE_FRACTION:
        return None

    if cur_count == 0:
        return 0.0

    kernel = np.ones((EDGE_TOLERANCE_PX * 2 + 1,) * 2, np.uint8)
    ref_wide = cv2.dilate(reference, kernel)
    cur_wide = cv2.dilate(current, kernel)

    kept = np.count_nonzero(np.logical_and(reference, cur_wide)) / ref_count
    matched = np.count_nonzero(np.logical_and(current, ref_wide)) / cur_count
    return float(min(kept, matched))


@dataclass
class TamperThresholds:
    covered_std: float
    moved_similarity: float
    blur_ratio: float


@dataclass
class TamperCheck:
    reasons: list[TamperReason]
    brightness_std: float
    similarity: float | None
    sharpness_ratio: float | None


def check_tamper(
    current: FrameSignature,
    reference: FrameSignature | None,
    previous_std: float | None,
    thresholds: TamperThresholds,
    covered_active: bool,
) -> TamperCheck:
    """Compare a frame to its reference and list the signs of tampering.

    Args:
        current: The frame being checked
        reference: A known good view in the same mode (day or infrared)
        previous_std: Brightness spread at the previous check
        thresholds: Limits from the tamper config
        covered_active: Whether the camera already looks covered, so the
            sudden-change rule below does not clear it while it stays dark

    A flat, featureless frame only counts as covered when it turned flat
    suddenly. Dusk darkens a view over many checks, while a hand, a bag, or
    spray paint does it between two checks.
    """
    reasons: list[TamperReason] = []
    flat = current.brightness_std < thresholds.covered_std
    sudden = previous_std is not None and previous_std >= thresholds.covered_std * 2

    if flat and (sudden or covered_active):
        # a covered lens has no edges or detail, so the other checks mean nothing
        return TamperCheck([TamperReason.covered], current.brightness_std, None, None)

    if reference is None or flat:
        return TamperCheck([], current.brightness_std, None, None)

    similarity = edge_similarity(reference.edges, current.edges)
    sharpness_ratio = (
        current.sharpness / reference.sharpness if reference.sharpness > 0 else None
    )

    # a smeared or fogged lens loses its edges too, so a collapse in sharpness
    # is reported as out of focus rather than as a move
    if sharpness_ratio is not None and sharpness_ratio < thresholds.blur_ratio:
        reasons.append(TamperReason.blurred)
    elif similarity is not None and similarity < thresholds.moved_similarity:
        reasons.append(TamperReason.moved)

    return TamperCheck(reasons, current.brightness_std, similarity, sharpness_ratio)


@dataclass
class CameraTamperState:
    """What the monitor remembers about one camera between checks."""

    references: dict[bool, FrameSignature] = field(default_factory=dict)
    reference_times: dict[bool, float] = field(default_factory=dict)
    previous_std: float | None = None
    # reason -> consecutive checks that showed it
    streaks: dict[TamperReason, int] = field(default_factory=dict)
    # reasons that passed confirm_checks and were alerted
    active: set[TamperReason] = field(default_factory=set)
    last_check: float = 0.0
    last_result: TamperCheck | None = None

    def record(
        self, result: TamperCheck, confirm_checks: int
    ) -> tuple[set[TamperReason], set[TamperReason]]:
        """Count a check result and return (newly raised, newly cleared) reasons."""
        raised: set[TamperReason] = set()
        cleared: set[TamperReason] = set()

        for reason in TamperReason:
            if reason in result.reasons:
                self.streaks[reason] = self.streaks.get(reason, 0) + 1

                if reason not in self.active and self.streaks[reason] >= confirm_checks:
                    self.active.add(reason)
                    raised.add(reason)
            else:
                self.streaks.pop(reason, None)

                if reason in self.active:
                    self.active.discard(reason)
                    cleared.add(reason)

        self.previous_std = result.brightness_std
        self.last_result = result
        return raised, cleared
