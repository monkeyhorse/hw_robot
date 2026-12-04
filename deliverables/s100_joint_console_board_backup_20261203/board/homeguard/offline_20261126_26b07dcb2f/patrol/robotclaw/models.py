from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Pose2D:
    """Robot pose in the scene map, independent of ROS message types."""

    x: float
    y: float
    yaw: float


@dataclass(frozen=True)
class ImageFrame:
    """A captured image and its provenance."""

    path: Path
    captured_at: str
    source: str


@dataclass(frozen=True)
class NavigationResult:
    success: bool
    pose: Pose2D
    message: str
    path: tuple[Pose2D, ...] = ()
    replans: int = 0
    recovery: str = ""


@dataclass(frozen=True)
class InspectionPoint:
    point_id: str
    room: str
    target_type: str
    pose: Pose2D
    sample_image: Path
    detector: str = ""
    expected_state: str = ""
    review_pose: Pose2D | None = None
    review_sample_image: Path | None = None
    detector_config: dict[str, Any] = field(default_factory=dict)
    scenario_images: dict[str, dict[str, Path]] = field(default_factory=dict)

    def image_for(self, scenario: str, view: str = "primary") -> Path:
        if scenario in self.scenario_images:
            images = self.scenario_images[scenario]
            if view in images:
                return images[view]
        if view == "review" and self.review_sample_image is not None:
            return self.review_sample_image
        if view == "primary":
            return self.sample_image
        raise ValueError(f"No {view} image for {self.point_id} in scenario {scenario}")

    @property
    def has_review(self) -> bool:
        return self.review_pose is not None


@dataclass(frozen=True)
class SceneConfig:
    scene_id: str
    points: tuple[InspectionPoint, ...]
    grid: dict[str, Any] = field(default_factory=dict)

    @property
    def scenarios(self) -> tuple[str, ...]:
        names = {"default"}
        names.update(self.grid.get("scenarios", {}))
        for point in self.points:
            names.update(point.scenario_images)
        return tuple(sorted(names))
