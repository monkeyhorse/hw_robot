from __future__ import annotations

import json
import math
from pathlib import Path

from .models import InspectionPoint, Pose2D, SceneConfig

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _finite_float(value: object, field: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return number


def _resolve(path_value: str, root: Path) -> Path:
    path = Path(path_value)
    return (path if path.is_absolute() else root / path).resolve()


def _load_pose(raw: dict) -> Pose2D:
    return Pose2D(
        x=_finite_float(raw["x"], "pose.x"),
        y=_finite_float(raw["y"], "pose.y"),
        yaw=_finite_float(raw["yaw"], "pose.yaw"),
    )


def load_scene(path: str | Path, project_root: str | Path = PROJECT_ROOT) -> SceneConfig:
    """Load and validate a JSON scene; legacy single-image scenes remain valid."""

    scene_path = Path(path)
    with scene_path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    scene_id = str(raw["scene_id"]).strip()
    if not scene_id:
        raise ValueError("scene_id cannot be empty")
    root = Path(project_root)
    points: list[InspectionPoint] = []
    seen_ids: set[str] = set()
    for item in raw.get("points", []):
        point_id = str(item["point_id"]).strip()
        if not point_id or point_id in seen_ids:
            raise ValueError(f"Missing or duplicate point_id: {point_id!r}")
        seen_ids.add(point_id)
        review_pose = _load_pose(item["review_pose"]) if item.get("review_pose") else None
        review_image = item.get("review_sample_image")
        scenario_images: dict[str, dict[str, Path]] = {}
        for scenario, views in item.get("scenario_images", {}).items():
            scenario_images[scenario] = {
                view: _resolve(image, root) for view, image in views.items()
            }
        detector_config = dict(item.get("detector_config", {}))
        if "references" in detector_config:
            detector_config["references"] = {
                label: [_resolve(image, root) for image in images]
                for label, images in detector_config["references"].items()
            }
        points.append(
            InspectionPoint(
                point_id=point_id,
                room=str(item["room"]).strip(),
                target_type=str(item["target_type"]).strip(),
                pose=_load_pose(item["pose"]),
                sample_image=_resolve(item["sample_image"], root),
                detector=str(item.get("detector", "")).strip(),
                expected_state=str(item.get("expected_state", "")).strip(),
                review_pose=review_pose,
                review_sample_image=_resolve(review_image, root) if review_image else None,
                detector_config=detector_config,
                scenario_images=scenario_images,
            )
        )
    if not points:
        raise ValueError("Scene must contain at least one inspection point")
    return SceneConfig(scene_id=scene_id, points=tuple(points), grid=dict(raw.get("grid", {})))
