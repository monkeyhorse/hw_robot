import json,shutil,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from mission.patrol import PatrolMission,MissionState
from perception.base import DetectionResult
from robotclaw.models import InspectionPoint,Pose2D,SceneConfig
from robotclaw.sim_backend import SimBackend
from operator_ui.global_report import write_global_summary

ROOT=Path(__file__).resolve().parents[1]

class RiskResponseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.image=self.root/'frame.png';shutil.copy2(ROOT/'data/sample_images/entry_window.png',self.image)
        self.points=tuple(InspectionPoint(k,'kitchen',target,Pose2D(1,2,0),self.image,detector='test') for k,target in [('gas','gas'),('smoke','smoke'),('window','window')])
        self.scene=SceneConfig('risk_test',self.points)
        self.backend=SimBackend(self.points)
    def tearDown(self):self.temp.cleanup()
    def result(self,state):return DetectionResult(state,'leak' if state=='ABNORMAL' else 'unknown',1,'test_sensor','recorded observation')
    def run_case(self,state,enabled=True):
        detector=Mock();detector.detect.return_value=self.result(state)
        mission=PatrolMission(self.backend,self.scene,self.root,mission_id='mission',stop_on_risk=enabled)
        with patch('mission.patrol.build_detector',return_value=detector):result=mission.run()
        return result
    def test_navigation_startup_pose_preserves_vendor_configuration(self):
        from tools.build_nav2_params import with_spawn_pose
        original={'amcl':{'ros__parameters':{'max_particles':2000}},'controller_server':{'ros__parameters':{'rate':20}}}
        configured=with_spawn_pose(original)
        self.assertTrue(configured['amcl']['ros__parameters']['set_initial_pose'])
        self.assertEqual(configured['amcl']['ros__parameters']['initial_pose']['x'],-3.)
        self.assertEqual(configured['controller_server'],original['controller_server'])
        self.assertNotIn('initial_pose',original['amcl']['ros__parameters'])

    def test_alarm_halts_preserves_evidence_and_marks_pending(self):
        result=self.run_case('ABNORMAL')
        self.assertEqual(result.status,MissionState.HALTED)
        self.assertEqual(result.event_count,1)
        record=json.loads((result.run_dir/'risk_response.json').read_text(encoding='utf-8'))
        self.assertTrue(record['stop_confirmed']);self.assertEqual(record['pending_points'],['smoke','window'])
        events=[json.loads(s) for s in (result.run_dir/'events.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(events[0]['status'],'ABNORMAL')
        self.assertIn('因风险停止',result.report_path.read_text(encoding='utf-8'))
        self.assertEqual(len(self.backend.navigation_records()),1)
        with self.assertRaises(RuntimeError):self.backend.capture_image()
        write_global_summary(self.root,dict(preset={'window':'closed','lamp':'off','occlusion':'none'},policy={'window':'closed','lamp':'off'},revision=1,stop_on_risk=True))
        self.assertIn('未检查 2 项',(self.root/'summary.html').read_text(encoding='utf-8'))
    def test_uncertain_environment_also_halts(self):
        self.assertEqual(self.run_case('UNCERTAIN').status,MissionState.HALTED)
    def test_normal_environment_finishes_all_points(self):
        result=self.run_case('NORMAL')
        self.assertEqual(result.status,MissionState.COMPLETED);self.assertEqual(result.event_count,3)
        self.assertFalse((result.run_dir/'risk_response.json').exists())
    def test_demo_mode_keeps_independent_abnormal_events(self):
        result=self.run_case('ABNORMAL',False)
        self.assertEqual(result.status,MissionState.COMPLETED);self.assertEqual(result.event_count,3)
    def test_failed_stop_never_claims_confirmed_or_completed(self):
        with patch.object(self.backend,'stop',side_effect=RuntimeError('stop failed')):
            with self.assertRaisesRegex(RuntimeError,'stop failed'):self.run_case('ABNORMAL')
        record=json.loads((self.root/'mission/risk_response.json').read_text(encoding='utf-8'))
        self.assertFalse(record['stop_confirmed']);self.assertEqual(record['stop_error'],'stop failed')
        self.assertEqual(len(self.backend.navigation_records()),1)
        self.assertIn('巡检失败',(self.root/'mission/report.html').read_text(encoding='utf-8'))
