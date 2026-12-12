"""Read a plate or other short text from an enhanced frame.

The text is read with Frigate's own license plate recognition models, which
run in the embeddings process, so reading needs LPR turned on. Each lined up
frame of the stack is read on its own as well as the combined picture, and
the reads are put to a vote: one frame might take a smudged 8 for a B, but
most frames won't.
"""

import base64
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from frigate.comms.embeddings_updater import EmbeddingsRequestEnum

logger = logging.getLogger(__name__)

# frames read per request: more adds time without changing the vote much
MAX_READ_IMAGES = 10
# OCR models are trained on plates about this tall
READ_HEIGHT = 96


@dataclass
class Candidate:
    text: str
    # share of the total vote, 0 to 1
    confidence: float
    # how many of the reads gave exactly this text
    votes: int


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


def encode_images(images: list[np.ndarray]) -> list[str]:
    """JPEG and base64 encode images for the trip to the embeddings process."""
    encoded: list[str] = []

    for image in images[:MAX_READ_IMAGES]:
        height = image.shape[0]

        if height > READ_HEIGHT * 2:
            shrink = READ_HEIGHT * 2 / height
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

        texts, confidences, areas = processor._process_license_plate(
            camera, "enhance", image, index
        )

        if not texts:
            continue

        # the biggest text in the picture is the one the user boxed
        best = int(np.argmax(areas)) if areas else 0
        scores = confidences[best] if best < len(confidences) else []
        reads.append((texts[best], float(np.mean(scores)) if scores else 0.0))

    return {"success": True, "reads": reads}
