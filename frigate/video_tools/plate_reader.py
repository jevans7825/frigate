"""Read a plate or other short text from an enhanced frame.

The text is read with Frigate's own license plate recognition models, which
run in the embeddings process, so reading needs LPR turned on. Each lined up
frame of the stack is read on its own as well as the combined picture, and
the reads are put to a vote: one frame might take a smudged 8 for a B, but
most frames won't.
"""

import base64
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from rapidfuzz.distance import Levenshtein

from frigate.comms.embeddings_updater import EmbeddingsRequestEnum

logger = logging.getLogger(__name__)

# frames read per request: more adds time without changing the vote much
MAX_READ_IMAGES = 10
# OCR models are trained on plates about this tall
READ_HEIGHT = 96
# the plate finder cuts the plate out of the picture it is sent, so a wide
# picture (a whole zoomed-in car) must keep its detail; shrinking one to
# 960 px left a readable plate too small to read
MAX_SEND_SIDE = 2048
# the vote weighs each read by its confidence, so weaker reads still count;
# the live LPR threshold (0.9 by default) throws away most reads of a
# recorded plate, which is never as crisp as the plates it was set for
READ_MIN_CONFIDENCE = 0.5
# room kept around a found plate so its edge letters aren't cut off
PLATE_MARGIN = 0.15
# the plate finder shrinks what it is given to 256 px, so in a big picture
# (a zoomed-in car and its street) the plate is looked for in tiles this size
TILE_SIDE = 640
# margin added around an area where no text is found, as a share of its size
READ_PAD = 0.15
# characters the reader often swaps on small plates, folded together when
# comparing a read with a known plate
LOOKALIKES = str.maketrans("01825", "OIBZS")


@dataclass
class Candidate:
    text: str
    # share of the total vote, 0 to 1
    confidence: float
    # how many of the reads gave exactly this text
    votes: int
    # name of the known plate this text matches, if any
    known_name: str | None = None
    # the known plate it matches
    known_plate: str | None = None


def _clean(text: str) -> str:
    return "".join(c for c in text.upper() if c.isalnum())


def vote(reads: list[tuple[str, float]], limit: int = 3) -> list[Candidate]:
    """Combine reads of the same text into the most likely answers.

    Each read counts with its own confidence. Reads of the most common
    length are also combined character by character, which can find the
    right text even when no single frame read all of it correctly.
    """
    cleaned = [(_clean(text), max(score, 0.0)) for text, score in reads]
    cleaned = [(text, score) for text, score in cleaned if text]

    if not cleaned:
        return []

    totals: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)

    for text, score in cleaned:
        totals[text] += score
        counts[text] += 1

    lengths: dict[int, float] = defaultdict(float)

    for text, score in cleaned:
        lengths[len(text)] += score

    length = max(lengths, key=lambda n: lengths[n])
    same_length = [(t, s) for t, s in cleaned if len(t) == length]

    if len(same_length) >= 3:
        letters = []

        for position in range(length):
            weights: dict[str, float] = defaultdict(float)

            for text, score in same_length:
                weights[text[position]] += score

            letters.append(max(weights, key=lambda c: weights[c]))

        merged = "".join(letters)

        if merged not in totals:
            # agreed letter by letter, but read whole by no single frame
            totals[merged] = sum(s for _, s in same_length) / len(same_length)
            counts[merged] = 0

    grand = sum(score for _, score in cleaned) or 1.0
    ranked = sorted(totals, key=lambda t: (totals[t], counts[t]), reverse=True)
    return [
        Candidate(
            text=text,
            confidence=round(min(totals[text] / grand, 1.0), 3),
            votes=counts[text],
        )
        for text in ranked[:limit]
    ]


def plausible_plate(
    text: str, min_length: int = 4, plate_format: str | None = None
) -> bool:
    """Whether a read looks like a plate rather than other text.

    Plates mix letters and digits and are at most 9 characters, so the date
    and time in a camera's overlay, or a word on a sign, don't pass. A
    configured LPR format is used instead when there is one.
    """
    text = _clean(text)

    if plate_format:
        try:
            return re.fullmatch(plate_format, text) is not None
        except re.error:
            logger.warning("Invalid regex in LPR format configuration")

    return (
        min_length <= len(text) <= 9
        and any(c.isalpha() for c in text)
        and any(c.isdigit() for c in text)
    )


def best_plate(
    candidates: list[Candidate],
    min_share: float,
    min_length: int = 4,
    plate_format: str | None = None,
) -> Candidate | None:
    """The first candidate worth saving as the plate, if any.

    A known plate always counts. Anything else must look like a plate, so
    the date in the camera's overlay isn't taken for one.
    """
    for candidate in candidates:
        if candidate.confidence < min_share:
            break

        if candidate.known_name or plausible_plate(
            candidate.text, min_length, plate_format
        ):
            return candidate

    return None


def match_known(
    candidates: list[Candidate],
    known_plates: dict[str, list[str]] | None,
    max_distance: int = 1,
) -> list[Candidate]:
    """Name the candidates that match a known plate.

    Look-alike characters (0/O, 1/I, 8/B, 2/Z, 5/S) count as the same, since
    a blurry plate is where the reader mixes them up.
    """
    if not known_plates:
        return candidates

    for candidate in candidates:
        text = candidate.text.translate(LOOKALIKES)
        best: tuple[int, str, str] | None = None

        for name, plates in known_plates.items():
            for plate in plates:
                clean = _clean(plate)

                if not clean:
                    continue

                distance = Levenshtein.distance(text, clean.translate(LOOKALIKES))

                if distance <= max_distance and (best is None or distance < best[0]):
                    best = (distance, name, clean)

        if best is not None:
            candidate.known_name = best[1]
            candidate.known_plate = best[2]

    return candidates


def encode_images(images: list[np.ndarray]) -> list[str]:
    """JPEG and base64 encode images for the trip to the embeddings process."""
    encoded: list[str] = []

    for image in images[:MAX_READ_IMAGES]:
        # keep the plate big: the boxed area is often a whole bumper, and
        # shrinking that to plate height left letters only a few pixels tall
        side = max(image.shape[:2])

        if side > MAX_SEND_SIDE:
            shrink = MAX_SEND_SIDE / side
            image = cv2.resize(
                image, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA
            )

        ok, data = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 95])

        if ok:
            encoded.append(base64.b64encode(data.tobytes()).decode("ascii"))

    return encoded


def request_reads(
    embeddings: Any, camera: str, images: list[np.ndarray]
) -> list[tuple[str, float]] | None:
    """Ask the embeddings process to read each image.

    Returns None when it couldn't answer, such as when it is busy.
    """
    if embeddings is None:
        return None

    response = embeddings.requestor.send_data(
        EmbeddingsRequestEnum.read_text.value,
        {"camera": camera, "images": encode_images(images)},
    )

    if not isinstance(response, dict) or not response.get("success"):
        return None

    return [(str(text), float(score)) for text, score in response.get("reads", [])]


def find_plate(processor: Any, camera: str, image: np.ndarray) -> np.ndarray | None:
    """Cut the plate out of a boxed area with the plate finder model.

    Returns None when no plate is found, so the whole area is read instead.
    """
    box = processor._detect_license_plate(camera, image)

    if not isinstance(box, (tuple, list)) or len(box) != 4:
        return None

    height, width = image.shape[:2]
    left, top, right, bottom = (int(v) for v in box)
    margin_x = int((right - left) * PLATE_MARGIN)
    margin_y = int((bottom - top) * PLATE_MARGIN)
    left, top = max(0, left - margin_x), max(0, top - margin_y)
    right, bottom = min(width, right + margin_x), min(height, bottom + margin_y)

    if right - left < 8 or bottom - top < 4:
        return None

    plate = image[top:bottom, left:right]

    if plate.shape[0] < READ_HEIGHT:
        grow = READ_HEIGHT / plate.shape[0]
        plate = cv2.resize(plate, None, fx=grow, fy=grow, interpolation=cv2.INTER_CUBIC)

    return plate


def _read_one(
    processor: Any, camera: str, image: np.ndarray, index: int
) -> tuple[str, float] | None:
    texts, confidences, areas = processor._process_license_plate(
        camera, "enhance", image, index, recognition_threshold=READ_MIN_CONFIDENCE
    )

    if not texts:
        return None

    # the biggest text in the picture is the one the user boxed
    best = int(np.argmax(areas)) if areas else 0
    scores = confidences[best] if best < len(confidences) else []
    return texts[best], float(np.mean(scores)) if scores else 0.0


def tiles(image: np.ndarray, side: int = TILE_SIDE) -> list[np.ndarray]:
    """Overlapping tiles covering a picture, so a plate is whole in one."""
    height, width = image.shape[:2]
    step = max(1, side * 2 // 3)

    def starts(length: int) -> list[int]:
        if length <= side:
            return [0]

        points = list(range(0, length - side, step))
        return points + [length - side]

    return [
        image[top : top + side, left : left + side]
        for top in starts(height)
        for left in starts(width)
    ]


def _read_tiles(
    processor: Any, camera: str, image: np.ndarray, index: int
) -> tuple[str, float] | None:
    """Look for the plate tile by tile and read what is found."""
    reads: list[tuple[str, float]] = []

    for tile in tiles(image):
        plate = find_plate(processor, camera, tile)

        if plate is None:
            continue

        read = _read_one(processor, camera, plate, index)

        if read is not None:
            reads.append(read)

    # lettering on signs and badges is found too, so a plate shape wins
    plates = [read for read in reads if plausible_plate(read[0])]
    pool = plates or reads
    return max(pool, key=lambda read: read[1]) if pool else None


def handle_read_text(processor: Any, data: dict[str, Any]) -> dict[str, Any]:
    """Read text from each image, in the embeddings process.

    `processor` is the license plate post processor, whose models and
    pipeline do the reading.
    """
    camera = str(data.get("camera", ""))

    if camera not in processor.config.cameras:
        return {"success": False, "message": "Camera not found"}

    reads: list[tuple[str, float]] = []

    for index, encoded in enumerate(data.get("images", [])[:MAX_READ_IMAGES]):
        image: np.ndarray | None = cv2.imdecode(
            np.frombuffer(base64.b64decode(encoded), np.uint8), cv2.IMREAD_COLOR
        )

        if image is None:
            continue

        # reading just the plate stops grille badges and bumper edges being
        # taken for text; fall back to the whole area if no plate is found
        plate = find_plate(processor, camera, image)
        read = _read_one(processor, camera, plate, index) if plate is not None else None

        if (read is None or not plausible_plate(read[0])) and max(
            image.shape[:2]
        ) > TILE_SIDE * 1.25:
            read = _read_tiles(processor, camera, image, index) or read

        if read is None:
            read = _read_one(processor, camera, image, index)

        if read is None:
            # a box drawn tight around the plate leaves the text finder no
            # edge to find, so give it a margin of the plate's own border
            pad_y = max(1, int(image.shape[0] * READ_PAD))
            pad_x = max(1, int(image.shape[1] * READ_PAD))
            padded = cv2.copyMakeBorder(
                image, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_REPLICATE
            )
            read = _read_one(processor, camera, padded, index)

        if read is not None:
            reads.append(read)

    return {"success": True, "reads": reads}
