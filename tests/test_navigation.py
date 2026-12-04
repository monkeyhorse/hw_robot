from __future__ import annotations

import unittest

from navigation.astar import AStarPlanner
from navigation.grid_map import GridMap
from robotclaw.config import load_scene
from robotclaw.sim_backend import SimBackend


class NavigationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.grid = GridMap((
            ".......",
            ".#####.",
            ".......",
        ))

    def test_astar_finds_shortest_path(self) -> None:
        path = AStarPlanner(self.grid).find_path((0, 0), (6, 2))
        self.assertEqual(len(path), 9)
        self.assertEqual(path[0], (0, 0))
        self.assertEqual(path[-1], (6, 2))

    def test_extra_obstacles_are_avoided(self) -> None:
        planner = AStarPlanner(self.grid)
        path = planner.find_path((0, 0), (6, 0), {(3, 0)})
        self.assertNotIn((3, 0), path)
        self.assertGreater(len(path), 7)

    def test_blocked_goal_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Goal cell is blocked"):
            AStarPlanner(self.grid).find_path((0, 0), (1, 1))

    def test_dynamic_obstacle_triggers_real_replan(self) -> None:
        scene = load_scene("configs/scene_home_demo.json")
        backend = SimBackend(scene.points, scene.grid, "obstacle_recovery")
        result = backend.navigate_to("living_window")
        self.assertTrue(result.success)
        self.assertEqual(result.replans, 1)
        self.assertIn("recomputed A* path", result.recovery)
        cells = [(round(pose.x), round(pose.y)) for pose in result.path]
        self.assertNotIn((3, 6), cells)
        self.assertEqual(cells[-1], (3, 2))


if __name__ == "__main__":
    unittest.main()
