from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from navigation.astar import AStarPlanner
from navigation.grid_map import GridMap
from robotclaw.config import load_scene


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate scene files, references, images and grid paths")
    parser.add_argument("--config", type=Path, default=ROOT / "configs/scene_home_demo.json")
    args = parser.parse_args()
    scene = load_scene(args.config, ROOT)
    checked_images = 0
    for point in scene.points:
        for scenario in scene.scenarios:
            for view in ("primary", "review"):
                try:
                    image = point.image_for(scenario, view)
                except ValueError:
                    if view == "review" and not point.has_review:
                        continue
                    if scenario != "default":
                        continue
                    raise
                if not image.is_file() or image.stat().st_size == 0:
                    raise ValueError(f"Missing image: {image}")
                checked_images += 1
        for paths in point.detector_config.get("references", {}).values():
            for image in paths:
                if not image.is_file():
                    raise ValueError(f"Missing reference: {image}")
                checked_images += 1
    checked_paths = 0
    if scene.grid:
        planner = AStarPlanner(GridMap.from_config(scene.grid))
        start = tuple(scene.grid["start"])
        for point in scene.points:
            goal = (round(point.pose.x), round(point.pose.y))
            path = planner.find_path(start, goal)
            checked_paths += 1
            start = goal
    summary = {
        "scene_id": scene.scene_id,
        "points": len(scene.points),
        "scenarios": list(scene.scenarios),
        "checked_images": checked_images,
        "checked_paths": checked_paths,
        "status": "ok",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
