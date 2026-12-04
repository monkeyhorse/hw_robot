"""Run one configured patrol point using Gazebo/Nav2 camera and navigation."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mission.patrol import PatrolMission
from robotclaw.config import load_scene
from robotclaw.ros2_nav2_backend import Ros2Nav2Backend, Ros2Nav2Config


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True,
                        help="Scene with map-frame poses and detector references")
    parser.add_argument("--point", required=True)
    parser.add_argument("--ros-config", type=Path, required=True)
    parser.add_argument("--runs-dir", type=Path, default=ROOT / "runs")
    args = parser.parse_args()
    scene = load_scene(args.scene, ROOT)
    points = tuple(p for p in scene.points if p.point_id == args.point)
    if len(points) != 1:
        parser.error(f"Unknown point: {args.point}")
    config = Ros2Nav2Config(**json.loads(args.ros_config.read_text(encoding="utf-8")))

    import rclpy
    rclpy.init()
    backend = None
    try:
        backend = Ros2Nav2Backend(scene.points, args.runs_dir / "ros_camera", config)
        result = PatrolMission(backend, scene, args.runs_dir).run(points)
        print(f"Patrol completed: {result.report_path}")
        return 0
    finally:
        if backend is not None:
            backend.close()
        rclpy.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
