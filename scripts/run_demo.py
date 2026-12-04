from __future__ import annotations

import argparse
import logging
import sys
import webbrowser
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mission.patrol import PatrolMission
from robotclaw.config import load_scene
from robotclaw.sim_backend import SimBackend


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run configurable home patrol with A* and perception")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs" / "scene_home_demo.json")
    parser.add_argument("--runs-dir", type=Path, default=PROJECT_ROOT / "runs")
    parser.add_argument("--scenario", default="default", help="default, anomaly_review or obstacle_recovery")
    parser.add_argument("--point", help="Run only one configured inspection point")
    parser.add_argument("--mission-id", help="Optional reproducible mission identifier")
    parser.add_argument("--open", action="store_true", help="Open the generated HTML report")
    parser.add_argument("--list-scenarios", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    scene = load_scene(args.config, PROJECT_ROOT)
    if args.list_scenarios:
        print("Available scenarios:", ", ".join(scene.scenarios))
        return 0
    if args.scenario not in scene.scenarios:
        raise SystemExit(f"Unknown scenario {args.scenario}; choose from {scene.scenarios}")
    points = scene.points
    if args.point:
        points = tuple(point for point in points if point.point_id == args.point)
        if not points:
            raise SystemExit(f"Point {args.point!r} is not defined in {args.config}")
    mission = PatrolMission(
        backend=SimBackend(scene.points, scene.grid, args.scenario),
        scene=scene,
        runs_root=args.runs_dir,
        mission_id=args.mission_id,
    )
    result = mission.run(points)
    print("\nPatrol completed successfully")
    print(f"Mission ID: {result.mission_id}")
    print(f"Events: {result.event_count}")
    print(f"HTML report: {result.report_path}")
    print(f"Report metrics: {result.metrics_path}")
    if args.open:
        webbrowser.open(result.report_path.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
