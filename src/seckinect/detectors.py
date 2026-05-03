"""Local motion, sound, and lightweight vision detectors."""

from __future__ import annotations

from dataclasses import dataclass
import time

import cv2
import numpy as np


@dataclass
class DetectionResult:
    """Normalized detector output used by the recording loop."""

    triggered: bool
    score: float
    label: str
    details: str = ""


class MotionDetector:
    """Frame-difference motion detector with contour area filtering."""

    def __init__(self, threshold: int, min_area: int):
        self.threshold = threshold
        self.min_area = min_area
        self._background: np.ndarray | None = None

    def analyze(self, frame: np.ndarray) -> DetectionResult:
        """Return a trigger when enough foreground area changed."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (21, 21), 0)

        if self._background is None:
            self._background = gray
            return DetectionResult(False, 0.0, "motion")

        diff = cv2.absdiff(self._background, gray)
        _, thresh = cv2.threshold(diff, self.threshold, 255, cv2.THRESH_BINARY)
        thresh = cv2.dilate(thresh, None, iterations=2)
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        changed_area = sum(cv2.contourArea(contour) for contour in contours)
        # Slowly adapt to lighting changes without losing real movement.
        self._background = cv2.addWeighted(self._background, 0.95, gray, 0.05, 0)
        return DetectionResult(changed_area >= self.min_area, float(changed_area), "motion")


class SoundDetector:
    """RMS sound detector for microphone callbacks."""

    def __init__(self, threshold: float):
        self.threshold = threshold

    def analyze(self, samples: np.ndarray) -> DetectionResult:
        if samples.size == 0:
            return DetectionResult(False, 0.0, "sound")
        rms = float(np.sqrt(np.mean(np.square(samples.astype(np.float32)))))
        return DetectionResult(rms >= self.threshold, rms, "sound")


class PersonDetector:
    """Built-in OpenCV HOG people detector.

    This is deliberately optional because it is CPU-heavy on small machines.
    Users can still run motion/sound detection without any model downloads.
    """

    def __init__(self):
        self._hog = cv2.HOGDescriptor()
        self._hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        self._last_run = 0.0
        self.interval_seconds = 1.0

    def analyze(self, frame: np.ndarray) -> DetectionResult:
        now = time.time()
        if now - self._last_run < self.interval_seconds:
            return DetectionResult(False, 0.0, "person", "skipped")
        self._last_run = now

        # Downscale for a predictable CPU budget, then run the classical model.
        height, width = frame.shape[:2]
        scale = min(1.0, 640.0 / max(width, height))
        resized = cv2.resize(frame, (int(width * scale), int(height * scale))) if scale < 1 else frame
        boxes, weights = self._hog.detectMultiScale(resized, winStride=(8, 8), padding=(8, 8), scale=1.05)
        score = float(max(weights) if len(weights) else 0.0)
        return DetectionResult(len(boxes) > 0, score, "person", f"{len(boxes)} candidate(s)")
