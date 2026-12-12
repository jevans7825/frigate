"""Straighten a tilted plate or sign so it reads level.

A plate seen from the side is a slanted four-sided shape. When its outline
can be found, it is warped back to a flat rectangle. Otherwise the picture
is turned so the strongest near-level edges (the plate's top and bottom, or
a line of text) run straight across.
"""

import logging

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# the outline must fill this much of the picture to count as the plate
MIN_OUTLINE_AREA = 0.15
MAX_OUTLINE_AREA = 0.97
# leave small tilts alone: turning blurs a little, and big tilts are more
# likely a wrong line than a plate
MIN_TILT = 1.5
MAX_TILT = 30.0


def order_corners(points: np.ndarray) -> np.ndarray:
    """Sort four corners as top left, top right, bottom right, bottom left."""
    points = points.reshape(4, 2).astype(np.float32)
    sums = points.sum(axis=1)
    diffs = np.diff(points, axis=1).ravel()
    return np.array(
        [
            points[np.argmin(sums)],
            points[np.argmin(diffs)],
            points[np.argmax(sums)],
            points[np.argmax(diffs)],
        ],
        dtype=np.float32,
    )


def find_outline(image: np.ndarray) -> np.ndarray | None:
    """The four corners of the largest plate-like shape, or None."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 7, 40, 40)
    edges = cv2.Canny(gray, 40, 120)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    area = float(image.shape[0] * image.shape[1])

    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:10]:
        share = cv2.contourArea(contour) / area

        if share < MIN_OUTLINE_AREA:
            break

        if share > MAX_OUTLINE_AREA:
            continue

        approx = cv2.approxPolyDP(contour, 0.03 * cv2.arcLength(contour, True), True)

        if len(approx) == 4 and cv2.isContourConvex(approx):
            return order_corners(approx)

    return None


def tilt_angle(image: np.ndarray) -> float | None:
    """The tilt of the strongest near-level edges in degrees, or None."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    width = image.shape[1]
    lines: np.ndarray | None = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 180,
        threshold=max(20, width // 6),
        minLineLength=max(10, width // 3),
        maxLineGap=max(3, width // 40),
    )

    if lines is None:
        return None

    angles: list[float] = []
    weights: list[float] = []

    for x1, y1, x2, y2 in lines[:, 0]:
        angle = float(np.degrees(np.arctan2(y2 - y1, x2 - x1)))

        if angle > 90:
            angle -= 180
        elif angle < -90:
            angle += 180

        if abs(angle) <= MAX_TILT + 5:
            angles.append(angle)
            weights.append(float(np.hypot(x2 - x1, y2 - y1)))

    if not angles:
        return None

    # weighted median: one long edge outweighs a few short stray ones
    order = np.argsort(angles)
    cumulative = np.cumsum(np.array(weights)[order])
    middle = int(np.searchsorted(cumulative, cumulative[-1] / 2))
    return float(np.array(angles)[order][middle])


def straighten(image: np.ndarray) -> np.ndarray:
    """Return the image with a tilted plate or sign made level."""
    corners = find_outline(image)

    if corners is not None:
        top = np.linalg.norm(corners[1] - corners[0])
        bottom = np.linalg.norm(corners[2] - corners[3])
        left = np.linalg.norm(corners[3] - corners[0])
        right = np.linalg.norm(corners[2] - corners[1])
        width = int(round(max(top, bottom)))
        height = int(round(max(left, right)))

        if width >= 8 and height >= 8:
            target = np.array(
                [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]],
                dtype=np.float32,
            )
            matrix = cv2.getPerspectiveTransform(corners, target)
            flat: np.ndarray = cv2.warpPerspective(
                image, matrix, (width, height), flags=cv2.INTER_CUBIC
            )
            logger.debug("Straightened a plate outline to %dx%d", width, height)
            return flat

    angle = tilt_angle(image)

    if angle is None or not MIN_TILT <= abs(angle) <= MAX_TILT:
        return image

    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    turned: np.ndarray = cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    logger.debug("Turned the picture by %.1f degrees", angle)
    return turned
