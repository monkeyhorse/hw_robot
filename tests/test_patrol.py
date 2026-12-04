from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from mission.patrol import MissionState, PatrolMission
from robotclaw.config import load_scene
from robotclaw.models import InspectionPoint, Pose2D, SceneConfig
from robotclaw.sim_backend import SimBackend

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_IMAGE = PROJECT_ROOT / "data" / "sample_images" / "entry_window.png"


class PatrolMissionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.image = self.root / "sample.png"
        shutil.copy2(SAMPLE_IMAGE, self.image)
        self.point = InspectionPoint(
            point_id="test_window",
            room="test_room",
            target_type="window",
            pose=Pose2D(1.0, 2.0, 0.5),
            sample_image=self.image,
        )
        self.scene = SceneConfig("test_scene", (self.point,))

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_complete_mission_writes_log_and_self_contained_report(self) -> None:
        mission = PatrolMission(
            SimBackend(self.scene.points),
            self.scene,
            self.root / "runs",
            mission_id="test_mission",
        )
        result = mission.run()

        self.assertEqual(result.status, MissionState.COMPLETED)
        self.assertEqual(result.event_count, 1)
        self.assertTrue(result.report_path.is_file())
        report = result.report_path.read_text(encoding="utf-8")
        self.assertIn("巡检完成", report)
        self.assertIn("test_window", report)
        self.assertIn("尚未执行异常识别", report)
        self.assertTrue((result.run_dir / "evidence" / "01-01-test_window-primary.png").is_file())

        lines = (result.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        event = json.loads(lines[0])
        self.assertEqual(event["status"], "COLLECTED")
        self.assertEqual(event["image_source"], "simulated_camera")
        self.assertEqual(event["robot_pose"], {"x": 1.0, "y": 2.0, "yaw": 0.5})
        self.assertEqual(
            mission.state_history,
            [
                MissionState.IDLE,
                MissionState.NAVIGATING,
                MissionState.OBSERVING,
                MissionState.RECORDING,
                MissionState.REPORTING,
                MissionState.COMPLETED,
            ],
        )

    def test_missing_image_fails_safely_and_writes_failure_report(self) -> None:
        self.image.unlink()
        mission = PatrolMission(
            SimBackend(self.scene.points),
            self.scene,
            self.root / "runs",
            mission_id="failed_mission",
        )
        with self.assertRaisesRegex(RuntimeError, "OBSERVING"):
            mission.run()
        self.assertEqual(mission.state, MissionState.FAILED)
        report = (self.root / "runs" / "failed_mission" / "report.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("巡检失败", report)
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            mission.backend.capture_image()

    def test_unknown_point_is_rejected(self) -> None:
        backend = SimBackend(self.scene.points)
        with self.assertRaisesRegex(KeyError, "Unknown inspection point"):
            backend.navigate_to("missing")

    def test_default_scene_loads(self) -> None:
        scene = load_scene(PROJECT_ROOT / "configs" / "scene_home.json", PROJECT_ROOT)
        self.assertEqual(scene.scene_id, "home_minimal_v1")
        self.assertEqual(len(scene.points), 1)
        self.assertTrue(scene.points[0].sample_image.is_file())


if __name__ == "__main__":
    unittest.main()
