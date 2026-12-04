from __future__ import annotations

from datetime import datetime
from pathlib import Path

from navigation.astar import AStarPlanner
from navigation.grid_map import GridMap
from .backend import RobotBackend
from .models import ImageFrame, InspectionPoint, NavigationResult, Pose2D, SceneConfig


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class SimBackend(RobotBackend):
    """File-backed camera and real A* grid-navigation simulation.

    Images are explicit synthetic/test assets. No physical-navigation or real-world
    perception claim is implied by this backend.
    """

    def __init__(
        self,
        points: tuple[InspectionPoint, ...],
        grid: dict | None = None,
        scenario: str = "default",
        legacy_scene: SceneConfig | None = None,
    ) -> None:
        # Accept the previous SimBackend(scene.points) API and an optional scene.
        if legacy_scene is not None and not grid:
            grid = legacy_scene.grid
        self._points = {point.point_id: point for point in points}
        self._scenario = scenario
        self._pose = Pose2D(0.0, 0.0, 0.0)
        self._current_point_id: str | None = None
        self._view = "primary"
        self._stopped = False
        self._grid = GridMap.from_config(grid) if grid else None
        self._planner = AStarPlanner(self._grid) if self._grid else None
        self._grid_config = grid or {}
        self._records: list[dict] = []
        if self._grid and "start" in self._grid_config:
            x, y = self._grid_config["start"]
            self._pose = Pose2D(float(x), float(y), 0.0)

    def _ensure_active(self) -> None:
        if self._stopped:
            raise RuntimeError("Simulation backend has been stopped")

    @staticmethod
    def _cell(pose: Pose2D) -> tuple[int, int]:
        return round(pose.x), round(pose.y)

    def _navigate(self, point: InspectionPoint, review: bool) -> NavigationResult:
        self._ensure_active()
        pose = point.review_pose if review else point.pose
        if pose is None:
            raise ValueError(f"No review pose configured for {point.point_id}")
        if not self._planner:
            self._pose = pose
            self._current_point_id = point.point_id
            self._view = "review" if review else "primary"
            result = NavigationResult(True, pose, f"Arrived at {point.point_id} in simulation")
            self._records.append({"point_id": point.point_id, "view": self._view, "success": True, "replans": 0})
            return result

        start = self._cell(self._pose)
        goal = self._cell(pose)
        path = self._planner.find_path(start, goal)
        traversed = [start]
        replans = 0
        recovery = ""
        scenario_config = self._grid_config.get("scenarios", {}).get(self._scenario, {})
        dynamic = list(scenario_config.get("dynamic_obstacles", []))
        active_obstacles: set[tuple[int, int]] = set()
        triggered: set[int] = set()
        index = 1
        while index < len(path):
            newly_active = False
            for obstacle_index, obstacle in enumerate(dynamic):
                if obstacle_index not in triggered and len(traversed) >= int(obstacle["trigger_step"]):
                    cell = tuple(obstacle["cell"])
                    active_obstacles.add(cell)
                    triggered.add(obstacle_index)
                    newly_active = True
            if newly_active:
                replans += 1
                path = self._planner.find_path(start, goal, active_obstacles)
                recovery = f"Detected {len(active_obstacles)} blocked cell(s); recomputed A* path"
                index = 1
                continue
            current = path[index]
            if current in active_obstacles:
                # Also handles a newly injected obstacle on the precomputed route.
                replans += 1
                path = self._planner.find_path(start, goal, active_obstacles)
                recovery = "Route blocked; recomputed A* path"
                index = 1
                continue
            start = current
            traversed.append(current)
            index += 1

        self._pose = pose
        self._current_point_id = point.point_id
        self._view = "review" if review else "primary"
        path_poses = tuple(Pose2D(float(x), float(y), pose.yaw) for x, y in traversed)
        result = NavigationResult(
            True,
            pose,
            recovery or "A* route completed",
            path=path_poses,
            replans=replans,
            recovery=recovery,
        )
        self._records.append(
            {
                "point_id": point.point_id,
                "view": self._view,
                "success": True,
                "start": list(path[0]),
                "goal": list(goal),
                "path": [list(cell) for cell in traversed],
                "replans": replans,
                "recovery": recovery,
            }
        )
        return result

    def navigate_to(self, point_id: str) -> NavigationResult:
        try:
            point = self._points[point_id]
        except KeyError as exc:
            raise KeyError(f"Unknown inspection point: {point_id}") from exc
        return self._navigate(point, review=False)

    def navigate_to_review(self, point_id: str) -> NavigationResult:
        try:
            point = self._points[point_id]
        except KeyError as exc:
            raise KeyError(f"Unknown inspection point: {point_id}") from exc
        return self._navigate(point, review=True)

    def get_pose(self) -> Pose2D:
        return self._pose

    def _capture(self, view: str) -> ImageFrame:
        self._ensure_active()
        if self._current_point_id is None:
            raise RuntimeError("Navigate to an inspection point before capturing")
        point = self._points[self._current_point_id]
        image_path = Path(point.image_for(self._scenario, view))
        if not image_path.is_file() or image_path.stat().st_size == 0:
            raise FileNotFoundError(f"Sample image is missing or empty: {image_path}")
        source = f"synthetic_{view}_camera" if self._grid else "simulated_camera"
        return ImageFrame(image_path, _now_iso(), source)

    def capture_image(self) -> ImageFrame:
        return self._capture("primary")

    def capture_review_image(self) -> ImageFrame:
        return self._capture("review")

    def stop(self) -> None:
        self._stopped = True

    def navigation_records(self) -> list[dict]:
        return list(self._records)
