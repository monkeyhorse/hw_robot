from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mission.patrol import MissionState, PatrolMission
from robotclaw.config import load_scene
from robotclaw.sim_backend import SimBackend

ROOT = Path(__file__).resolve().parents[1]


class DemoMissionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scene = load_scene(ROOT / "configs/scene_home_demo.json", ROOT)
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_uncertain_primary_view_triggers_active_review(self) -> None:
        mission = PatrolMission(
            SimBackend(self.scene.points, self.scene.grid, "anomaly_review"),
            self.scene,
            self.temp.name,
            "active_review_test",
        )
        point = next(point for point in self.scene.points if point.point_id == "living_window")
        result = mission.run((point,))
        self.assertEqual(result.status, MissionState.COMPLETED)
        self.assertIn(MissionState.REVIEWING, mission.state_history)
        event = json.loads((result.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(event["status"], "ABNORMAL")
        self.assertEqual(event["observations"][0]["detection"]["state"], "UNCERTAIN")
        self.assertEqual(event["observations"][1]["detection"]["state"], "ABNORMAL")
        self.assertEqual(len(event["observations"]), 2)
        self.assertTrue((result.run_dir / "evidence" / "01-02-living_window-review.png").is_file())
        report = result.report_path.read_text(encoding="utf-8")
        self.assertIn("参考图像规则基线", report)
        self.assertIn("备用观察位", report)
        self.assertTrue(result.metrics_path.is_file())
        self.assertIn("报告P95延迟", report)

    def test_default_scene_completes_without_abnormal_events(self) -> None:
        mission = PatrolMission(
            SimBackend(self.scene.points, self.scene.grid, "default"),
            self.scene,
            self.temp.name,
            "normal_scene_test",
        )
        result = mission.run()
        statuses = [json.loads(line)["status"] for line in (result.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(statuses, ["NORMAL", "NORMAL", "NORMAL"])
        self.assertNotIn(MissionState.REVIEWING, mission.state_history)


if __name__ == "__main__":
    unittest.main()
