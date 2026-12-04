import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from mission.collection import execution_gate, parse_collection, pending_points
from mission.patrol import PatrolMission, MissionState
from robotclaw.models import ImageFrame, NavigationResult, Pose2D


class FakeBackend:
    def __init__(self, folder, fail_review=False):
        self.folder, self.fail_review = folder, fail_review
        self.stopped = False
        self.views = []

    def navigate_to(self, point):
        return NavigationResult(True, self.get_pose(), '')

    def navigate_to_review(self, point):
        return NavigationResult(not self.fail_review, self.get_pose(), 'unreachable')

    def get_pose(self):
        return Pose2D(1, 2, 0)

    def image(self, view):
        import cv2
        import numpy as np
        path = self.folder/(view+'.png')
        cv2.imwrite(str(path), np.zeros((8, 8, 3), dtype=np.uint8))
        self.views.append(view)
        return ImageFrame(path, '2026-11-12T00:00:00+08:00', '/test-camera')

    def capture_image(self):
        return self.image('primary')

    def capture_review_image(self):
        return self.image('review')

    def stop(self):
        self.stopped = True

    def navigation_records(self):
        return []

    def check_ready(self):
        return {'scope': 'fake readiness'}

    def close(self):
        self.stop()


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root/'map.yaml').write_text('image: map.pgm')
        self.raw = {'schema': 1, 'mode': 'hardware', 'scene_id': 'test', 'map_file': 'map.yaml',
                    'ros_config': dict(use_sim_time=False, image_topic='/camera', action_name='/navigate_to_pose',
                                       cmd_vel_topic='/cmd_vel', map_frame='map', base_frame='base_link', max_image_age_seconds=3),
                    'points': [dict(point_id='p1', pose=dict(x=1, y=2, yaw=0), review_pose=dict(x=2, y=2, yaw=0))]}

    def test_unfilled_template_and_hardware_gate(self):
        with self.assertRaises(ValueError):
            execution_gate(self.raw)
        template = json.loads((Path(__file__).resolve().parents[1]/'configs/atlas_collection.template.json').read_text(encoding='utf-8'))
        with self.assertRaises(ValueError):
            parse_collection(template, self.root)

    def test_reject_simulation_detector_and_invalid_coordinates(self):
        self.raw['points'][0]['detector'] = 'gazebo_virtual_risk'
        with self.assertRaises(ValueError):
            parse_collection(self.raw, self.root)
        del self.raw['points'][0]['detector']
        self.raw['points'][0]['pose']['x'] = float('nan')
        with self.assertRaises(ValueError):
            parse_collection(self.raw, self.root)

    def test_planned_review_is_collected_not_abnormal(self):
        scene, _, _ = parse_collection(self.raw, self.root)
        backend = FakeBackend(self.root)
        result = PatrolMission(backend, scene, self.root, collect_review=True).run()
        events = [json.loads(x) for x in (result.run_dir/'events.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(result.status, MissionState.COMPLETED)
        self.assertEqual(events[0]['status'], 'COLLECTED')
        self.assertEqual([x['view'] for x in events[0]['observations']], ['primary', 'review'])
        self.assertIsNone(events[0]['observations'][1]['detection'])
        self.assertEqual(pending_points(scene, events), [])

    def test_review_unreachable_preserves_primary_and_reports_failure(self):
        scene, _, _ = parse_collection(self.raw, self.root)
        backend = FakeBackend(self.root, fail_review=True)
        mission = PatrolMission(backend, scene, self.root, mission_id='failed', collect_review=True)
        with self.assertRaises(RuntimeError):
            mission.run()
        self.assertTrue((self.root/'primary.png').exists())
        self.assertTrue((self.root/'failed/report.html').exists())
        self.assertTrue(backend.stopped)
        self.assertEqual(mission.state, MissionState.FAILED)
        self.assertEqual(pending_points(scene, []), ['p1'])

    def test_cancel_before_goal_and_stop_failure(self):
        scene, _, _ = parse_collection(self.raw, self.root)
        backend = FakeBackend(self.root)
        mission = PatrolMission(backend, scene, self.root, mission_id='cancel', cancel_requested=lambda: True)
        with self.assertRaises(RuntimeError):
            mission.run()
        self.assertEqual(mission.state, MissionState.CANCELLED)
        self.assertEqual(backend.views, [])
        def fail():
            raise TimeoutError('stop timeout')
        backend.stop = fail
        mission = PatrolMission(backend, scene, self.root, mission_id='stop-failed', cancel_requested=lambda: True)
        with self.assertRaisesRegex(RuntimeError, 'stop failed'):
            mission.run()
        self.assertEqual(mission.state, MissionState.FAILED)

    def test_cli_offline_validation_never_constructs_ros_backend(self):
        from scripts.run_collection import main
        path = self.root/'collection.json'
        path.write_text(json.dumps(self.raw))
        with patch('scripts.run_collection.Ros2Nav2Backend', side_effect=AssertionError('must not connect')):
            self.assertEqual(main(['--config', str(path)]), 0)

    def test_cli_executes_collection_and_writes_complete_summary(self):
        import types
        from scripts.run_collection import main
        self.raw['confirmed'] = dict.fromkeys(('physical_stop', 'vendor_navigation', 'localization', 'sensors', 'map_and_poses'), True)
        self.raw['collect_review'] = True
        path = self.root/'collection.json'
        path.write_text(json.dumps(self.raw))
        def factory(points, folder, config):
            folder.mkdir(parents=True)
            return FakeBackend(folder)
        ros = types.SimpleNamespace(init=lambda: None, ok=lambda: True, shutdown=lambda: None)
        with patch.dict('sys.modules', {'rclpy': ros}), patch('scripts.run_collection.Ros2Nav2Backend', side_effect=factory):
            self.assertEqual(main(['--config', str(path), '--execute', '--runs-dir', str(self.root/'runs')]), 0)
        summary = json.loads(next((self.root/'runs').glob('*/summary.json')).read_text(encoding='utf-8'))
        self.assertEqual(summary['status'], 'COMPLETED')
        self.assertEqual(summary['pending_points'], [])
        self.assertEqual(summary['risk_assessment'], 'NOT_EVALUATED')
        self.assertFalse(summary['physical_stop_verified_by_runtime'])
