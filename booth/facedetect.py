"""Face-based rotation check (OpenCV YuNet), from image_formatter.py.

Runs the face detector on the photo turned 0, 90, 180 and 270 degrees and
suggests the turn where faces are found most confidently. YuNet only knows
upright faces, so its confidence collapses for sideways ones.

Rules that keep it from "correcting" landscapes, objects and pets:
  1. Some turn must find at least one face with confidence >= FACE_MIN_CONF.
  2. The best turn must beat the upright score by FACE_ROT_MIN_ADVANTAGE.
  3. If upright is best, there is no suggestion.

The model (MIT licence, ~230 KB) ships in assets/models, so nothing is
downloaded and it works offline.
"""
from __future__ import annotations

import os
import sys
import threading

from PIL import Image

FACE_MIN_CONF = 0.80           # a face must be at least this confident to count
FACE_ROT_MIN_ADVANTAGE = 1.50  # best turn must beat upright by 50%
FACE_DETECT_MAX_DIM = 1024     # photos are shrunk to this before looking for faces
MODEL_NAME = "face_detection_yunet_2023mar.onnx"

# Clockwise turn -> Pillow transpose (Pillow's ROTATE_90 is anticlockwise).
CW_TRANSPOSE = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                270: Image.Transpose.ROTATE_90}


def model_path() -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "assets", "models", MODEL_NAME)


def turn(img: Image.Image, deg: int | None) -> Image.Image:
    """Rotate clockwise by a quarter-turn multiple, losslessly."""
    return img.transpose(CW_TRANSPOSE[deg]) if deg in CW_TRANSPOSE else img


def decide(scores: dict[int, float]) -> int | None:
    """Pick the clockwise turn that makes the photo upright, or None."""
    if not scores or max(scores.values()) <= 0.0:
        return None                                   # rule 1: no face anywhere
    best = max(scores, key=lambda d: scores[d])
    if best == 0:
        return None                                   # rule 3: already upright
    upright = scores.get(0, 0.0)
    if upright > 0 and scores[best] < upright * FACE_ROT_MIN_ADVANTAGE:
        return None                                   # rule 2: not clearly better
    return best


class RotationDetector:
    """Thread-safe: one detector shared by all workers (detection is serialised)."""

    def __init__(self, path: str | None = None):
        self.path = path or model_path()
        self._detector = None
        self._size: tuple[int, int] | None = None
        self._lock = threading.Lock()
        self.error: str | None = None

    def load(self) -> bool:
        with self._lock:
            if self._detector is not None:
                return True
            if self.error is not None:
                return False
            try:
                os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
                import cv2
                try:
                    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
                except Exception:
                    pass
                if not os.path.exists(self.path):
                    raise FileNotFoundError(f"face model missing: {self.path}")
                self._detector = cv2.FaceDetectorYN.create(self.path, "", (320, 320), FACE_MIN_CONF, 0.3, 5000)
                self._size = (320, 320)
                return True
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"
                return False

    def _faces(self, rgb: Image.Image) -> list[float]:
        import numpy as np
        arr = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])  # RGB -> BGR
        h, w = arr.shape[:2]
        with self._lock:  # setInputSize + detect must not interleave between threads
            if self._size != (w, h):
                self._detector.setInputSize((w, h))
                self._size = (w, h)
            try:
                _ret, faces = self._detector.detect(arr)
            except Exception:
                return []
        if faces is None:
            return []
        return [float(f[-1]) for f in faces if float(f[-1]) >= FACE_MIN_CONF]

    def scores(self, img: Image.Image) -> tuple[dict[int, float], dict[int, int]]:
        """Sum of face confidences and face count for each clockwise turn."""
        small = img.convert("RGB") if img.mode != "RGB" else img.copy()
        small.thumbnail((FACE_DETECT_MAX_DIM, FACE_DETECT_MAX_DIM), Image.BILINEAR)  # shrink once, then turn
        sums, counts = {}, {}
        for deg in (0, 90, 180, 270):
            confs = self._faces(turn(small, deg))
            sums[deg], counts[deg] = sum(confs), len(confs)
        return sums, counts

    def detect(self, img: Image.Image) -> tuple[int | None, int]:
        """(clockwise turn to make it upright or None, faces found that way)."""
        if not self.load():
            return None, 0
        sums, counts = self.scores(img)
        best = decide(sums)
        return best, (counts[best] if best else 0)
