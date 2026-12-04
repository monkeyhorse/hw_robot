from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .base import DetectionResult, Detector, read_image


class ReferenceStateDetector(Detector):
    """Transparent nearest-reference baseline, not a trained neural network.

    It compares normalized grayscale and HSV histogram features with labelled
    reference images. It is useful for an executable demo and data-pipeline
    validation; real-world accuracy must be evaluated separately on real data.
    """

    def __init__(
        self,
        expected_state: str,
        references: dict[str, list[str | Path]],
        min_similarity: float = 0.55,
        min_margin: float = 0.025,
    ) -> None:
        if expected_state not in references:
            raise ValueError(f"Expected state {expected_state!r} has no reference images")
        self.expected_state = expected_state
        self.min_similarity = float(min_similarity)
        self.min_margin = float(min_margin)
        self._references: dict[str, list[np.ndarray]] = {}
        for label, paths in references.items():
            if not paths:
                raise ValueError(f"No references supplied for label {label}")
            self._references[label] = [self._feature(read_image(path)) for path in paths]

    @staticmethod
    def _feature(image: np.ndarray) -> np.ndarray:
        resized = cv2.resize(image, (96, 96), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY).astype(np.float32)
        gray = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA)
        gray = (gray - float(gray.mean())) / max(float(gray.std()), 1.0)
        hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
        histogram = cv2.calcHist([hsv], [0, 1], None, [18, 12], [0, 180, 0, 256])
        histogram = cv2.normalize(histogram, histogram, norm_type=cv2.NORM_L1).flatten()
        return np.concatenate((gray.flatten() * 0.8, histogram.astype(np.float32) * 0.2))

    @staticmethod
    def _similarity(a: np.ndarray, b: np.ndarray) -> float:
        denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denominator == 0:
            return 0.0
        return float(np.dot(a, b) / denominator)

    def detect(self, image_path: str | Path) -> DetectionResult:
        return self._detect(image_path)

    def _detect(self, image_path: str | Path) -> DetectionResult:
        import time
        start = time.perf_counter()
        feature = self._feature(read_image(image_path))
        scores = {
            label: max(self._similarity(feature, reference) for reference in references)
            for label, references in self._references.items()
        }
        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        predicted, best_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else -1.0
        margin = best_score - second_score
        confidence = max(0.0, min(1.0, 0.5 + margin / 2))
        metrics = {
            "similarity_scores": {key: round(value, 5) for key, value in scores.items()},
            "best_similarity": round(best_score, 5),
            "margin": round(margin, 5),
            "min_similarity": self.min_similarity,
            "min_margin": self.min_margin,
        }
        if best_score < self.min_similarity or margin < self.min_margin:
            state = "UNCERTAIN"
            reason = "Reference evidence is ambiguous; active review is recommended"
        elif predicted == self.expected_state:
            state = "NORMAL"
            reason = f"Observed state matches expected state {self.expected_state}"
        else:
            state = "ABNORMAL"
            reason = f"Observed state {predicted} differs from expected {self.expected_state}"
        return DetectionResult(
            state=state,
            predicted_label=predicted,
            confidence=round(confidence, 4),
            method="reference_image_baseline",
            reason=reason,
            metrics=metrics,
            processing_ms=round((time.perf_counter() - start) * 1000, 3),
        )
