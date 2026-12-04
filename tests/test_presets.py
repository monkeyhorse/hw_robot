import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock,patch

from simulation.presets import validate_preset,validate_policy,global_scene
from tools.build_home_sim import build
from operator_ui.global_report import write_global_summary
try:
    from operator_ui.service import Manager,ControlError
except ImportError:
    Manager=None


class PresetDataTests(unittest.TestCase):
    def test_global_summary_does_not_count_collection_as_normal(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'mission').mkdir()
            events=[dict(room='living',point_id='window',status='ABNORMAL',predicted_label='open',observations=[{},{}]),
                    dict(room='bedroom',point_id='camera',status='COLLECTED',observations=[{}])]
            (root/'mission/events.jsonl').write_text('\n'.join(json.dumps(e) for e in events),encoding='utf-8')
            request=dict(preset={'window':'open','lamp':'on','occlusion':'primary'},policy={'window':'closed','lamp':'off'},revision=1)
            write_global_summary(root,request)
            text=(root/'summary.html').read_text(encoding='utf-8')
            self.assertIn('正常 0',text)
            self.assertIn('异常 1',text)
            self.assertIn('仅采集 1',text)
            self.assertIn('request.json',text)

    def test_unknown_appliance_and_unsupported_state_are_rejected(self):
        for raw in [{'window':'half','lamp':'off','occlusion':'none'},
                    {'window':'closed','lamp':'off','occlusion':'none','stove':'on'}]:
            with self.assertRaises(ValueError):validate_preset(raw)
        with self.assertRaises(ValueError):validate_policy({'window':'closed'})

    def test_global_scene_inspects_both_objects_and_only_collects_other_rooms(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);build(root/'simulation/home')
            scene=global_scene(root,{'window':'closed','lamp':'on'})
            self.assertEqual(len(scene.points),4)
            self.assertEqual(scene.points[0].expected_state,'closed')
            self.assertTrue(scene.points[0].has_review)
            self.assertEqual(scene.points[2].expected_state,'on')
            self.assertEqual([p.detector for p in (scene.points[1],scene.points[3])],['',''])


@unittest.skipIf(Manager is None,'Install requirements-ui.txt')
class PresetControlTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        (self.root/'simulation').mkdir()
        (self.root/'simulation/scenarios.json').write_text(json.dumps({'executable':[{'id':'global_patrol'}],'coverage':[]}))
        self.manager=Manager(self.root)
        self.manager.world_status=Mock(return_value={'state':'READY'})

    def tearDown(self):self.temp.cleanup()

    def test_saved_plan_survives_restart_without_applying_world(self):
        values={'window':'open','lamp':'on','occlusion':'primary'}
        policy={'window':'closed','lamp':'on'}
        before=self.manager.preset_snapshot()
        with patch('operator_ui.service.subprocess.Popen') as spawn:
            self.manager.save_preset('夜间检查',values,policy)
            spawn.assert_not_called()
        self.assertEqual(self.manager.preset_snapshot(),before)
        restored=Manager(self.root)
        plan=restored.saved_presets()[0]
        self.assertEqual(plan['values'],values)
        self.assertEqual(plan['policy'],policy)
        self.assertFalse(restored.preset_snapshot()['applied'])

    def test_named_plan_replaces_and_deletes_without_path_interpolation(self):
        values={'window':'closed','lamp':'off','occlusion':'none'}
        policy={'window':'closed','lamp':'off'}
        self.manager.save_preset('../特殊名称',values,policy)
        self.manager.save_preset('../特殊名称',{**values,'window':'open'},policy)
        self.assertEqual(len(self.manager.saved_presets()),1)
        self.assertEqual(self.manager.saved_presets()[0]['values']['window'],'open')
        self.manager.delete_preset('../特殊名称')
        self.assertEqual(self.manager.saved_presets(),[])

    def test_invalid_plan_does_not_create_saved_entry(self):
        values={'window':'closed','lamp':'off','occlusion':'none'}
        policy={'window':'closed','lamp':'off'}
        for name in ('   ','x'*61,'bad\nname'):
            with self.assertRaises(ValueError):self.manager.save_preset(name,values,policy)
        with self.assertRaises(ValueError):self.manager.save_preset('无效策略',values,{'lamp':'invalid'})
        self.assertEqual(self.manager.saved_presets(),[])

    def test_unknown_human_source_does_not_silently_use_virtual_feedback(self):
        for source in ('invalid','vision','yolo_edge','yolo_enhanced'):
            with self.assertRaises(ValueError):self.manager.start_task('global_patrol',human_observation=source)

    def test_unapplied_or_stale_preset_cannot_start_patrol(self):
        with self.assertRaises(ControlError):self.manager.start_task('global_patrol')
        self.manager.preset_generation=self.manager.world_generation
        self.manager.preset_revision=3
        with self.assertRaises(ControlError):self.manager.start_task('global_patrol',preset_revision=2)

    def test_running_patrol_prevents_changing_world(self):
        self.manager.process=Mock();self.manager.process.poll.return_value=None
        with patch('operator_ui.service.subprocess.Popen') as spawn:
            with self.assertRaises(ControlError):self.manager.apply_preset({'window':'open','lamp':'on','occlusion':'none'})
            spawn.assert_not_called()

    def test_apply_and_patrol_are_separate_and_request_is_frozen(self):
        child=Mock(returncode=0);child.communicate.return_value=('applied',None)
        values={'window':'open','lamp':'on','occlusion':'primary'}
        with patch('operator_ui.service.subprocess.Popen',return_value=child):
            result=self.manager.apply_preset(values)
        self.assertTrue(result['applied'])
        self.assertEqual(self.manager.snapshot()['tasks'],[])
        child.poll.return_value=None
        with patch('operator_ui.service.subprocess.Popen',return_value=child),patch('operator_ui.service.threading.Thread'):
            task=self.manager.start_task('global_patrol',{'window':'closed','lamp':'off'},result['revision'])
        frozen=json.loads((self.manager.runs/task['id']/'request.json').read_text())
        self.assertEqual(frozen['preset'],values)
        self.assertEqual(frozen['policy'],{'window':'closed','lamp':'off'})
        self.assertTrue(frozen['stop_on_risk'])
        self.assertEqual(frozen['human_observation'],'virtual')
        self.manager.preset['window']='closed'
        self.assertEqual(json.loads((self.manager.runs/task['id']/'request.json').read_text())['preset']['window'],'open')

    def test_failed_application_is_not_marked_applied(self):
        child=Mock(returncode=1);child.communicate.return_value=('failure',None)
        with patch('operator_ui.service.subprocess.Popen',return_value=child):
            with self.assertRaises(ControlError):self.manager.apply_preset({'window':'open','lamp':'on','occlusion':'none'})
        self.assertFalse(self.manager.preset_snapshot()['applied'])
