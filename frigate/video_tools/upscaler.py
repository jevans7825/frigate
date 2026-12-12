"""AI upscaling with a small Real-ESRGAN model, run on the CPU.

The model (weights/realesr-general-x4v3.onnx, see weights/README.md) makes
pictures four times larger and draws in plausible detail. That looks much
crisper than plain resizing, but the detail is a guess: it may not be what
the camera saw. Callers mark results that used it as AI.
"""

import logging
import os
import threading
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

MODEL_PATH = os.path.join(
    os.path.dirname(__file__), "weights", "realesr-general-x4v3.onnx"
)
MODEL_SCALE = 4
# bigger inputs are shrunk first: they gain little and the run time grows
# with the area (about a second for 480 by 480 on a modern CPU core)
MAX_INPUT_SIDE = 480
# leave most cores to detection and recording
THREADS = 2

_lock = threading.Lock()
_session: Any = None


def ai_available() -> bool:
    """Whether the AI model is installed."""
    return os.path.exists(MODEL_PATH)


def _load() -> Any:
    global _session

    if _session is None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = THREADS
        options.inter_op_num_threads = 1
        _session = ort.InferenceSession(
            MODEL_PATH, sess_options=options, providers=["CPUExecutionProvider"]
        )

    return _session


def ai_upscale(image: np.ndarray) -> np.ndarray | None:
    """Upscale a BGR image four times with the AI model.

    Returns None when the model isn't installed or fails, so callers can
    fall back to plain resizing.
    """
    if not ai_available():
        return None

    longest = max(image.shape[0], image.shape[1])

    if longest > MAX_INPUT_SIDE:
        shrink = MAX_INPUT_SIDE / longest
        image = cv2.resize(
            image, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA
        )

    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[np.newaxis])

    # one run at a time: each already uses several threads
    with _lock:
        try:
            session = _load()
            output = session.run(None, {"input": tensor})[0]
        except Exception:
            # onnxruntime raises its own exception types, none shared
            logger.exception("AI upscaling failed")
            return None

    result = np.clip(output[0].transpose(1, 2, 0), 0.0, 1.0)
    bgr: np.ndarray = cv2.cvtColor(
        (result * 255.0).round().astype(np.uint8), cv2.COLOR_RGB2BGR
    )
    return bgr
