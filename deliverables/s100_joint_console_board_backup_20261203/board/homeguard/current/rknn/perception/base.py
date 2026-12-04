from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np


@dataclass(frozen=True)
class DetectionResult:
    state: str
    predicted_label: str
    confidence: float
    method: str
    reason: str
    metrics: dict[str, Any] = field(default_factory=dict)
    processing_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Detector(ABC):
    @abstractmethod
    def detect(self, image_path: str | Path) -> DetectionResult:
        """Inspect an actual image file and return a structured result."""


def read_image(path: str | Path) -> np.ndarray:
    """Unicode-safe OpenCV image loading for Windows and Linux."""
    image_path = Path(path)
    data = np.fromfile(str(image_path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"OpenCV cannot decode image: {image_path}")
    return image
