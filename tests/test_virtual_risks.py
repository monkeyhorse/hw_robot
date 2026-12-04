import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from perception.virtual_risk import VirtualRiskDetector
from simulation.risk_fixtures import OPTIONS,DEFAULTS,risk_models,validate_extended,fixture_pose
from simulation.presets import global_scene
from tools.build_home_sim import build


class VirtualRiskTests(unittest.TestCase):
    def infer(self,key,value,**overrides):
        with tempfile.TemporaryDirectory() as directory:
            image=Path(directory)/'camera.jpg'
            now=time.time()
            samples=[dict(at=now-2+i,valid=True,value=value) for i in range(3)]
            record=dict(source='gazebo_model_pose_virtual_sensor',channel=key,samples=samples)
            record.update(overrides)
            Path(str(image)+'.sensor.json').write_text(json.dumps(record))
            return VirtualRiskDetector(key).detect(image)

    def test_normal_and_abnormal_for_every_new_channel(self):
        abnormal={'door':'open','appliance':'on','gas':'leak','smoke':'smoke','obstacle':'object','visitor':'unknown','elder':'fallen','child':'danger'}
        for key in OPTIONS:
            with self.subTest(key=key):
                self.assertEqual(self.infer(key,DEFAULTS[key]).state,'NORMAL')
                event=self.infer(key,abnormal[key])
                self.assertEqual(event.state,'ABNORMAL')
                self.assertEqual(event.method,'gazebo_virtual_sensor_rules')
                self.assertIn('sensor_evidence',event.metrics)

    def test_offline_steam_stale_and_wrong_source_never_normal(self):
        for key,value in [('gas','offline'),('smoke','offline'),('smoke','steam')]:
            self.assertEqual(self.infer(key,value).state,'UNCERTAIN')
        self.assertEqual(self.infer('gas','normal',source='preset').state,'UNCERTAIN')
        self.assertEqual(self.infer('gas','normal',samples=[dict(at=time.time()-40,valid=True,value='normal')]).state,'UNCERTAIN')
        self.assertEqual(self.infer('elder','fallen',samples=[dict(at=time.time(),valid=True,value='fallen')]).state,'UNCERTAIN')
        self.assertEqual(VirtualRiskDetector('gas').detect('missing.jpg').state,'UNCERTAIN')

    def test_rest_and_authorized_not_treated_as_hazards(self):
        self.assertEqual(self.infer('elder','lying').state,'NORMAL')
        self.assertEqual(self.infer('visitor','authorized').state,'NORMAL')

    def test_virtual_observer_reads_actual_world_not_preset(self):
        from robotclaw.gazebo_virtual_sensors import observe
        with patch('robotclaw.gazebo_virtual_sensors.model_pose',return_value=fixture_pose('door','open')):
            self.assertEqual(observe('door')['value'],'open')
        with patch('robotclaw.gazebo_virtual_sensors.model_pose',side_effect=TimeoutError()):
            self.assertFalse(observe('gas')['valid'])

    def test_world_assets_and_extended_route_are_complete(self):
        import xml.etree.ElementTree as ET
        xml=ET.fromstring('<sdf>'+risk_models()+'</sdf>')
        self.assertEqual({m.attrib['name'] for m in xml},{'risk_'+k for k in OPTIONS})
        for key,states in OPTIONS.items():
            poses=[fixture_pose(key,state) for state in states]
            self.assertEqual(len(set(poses)),len(states))
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);build(root/'simulation/home')
            scene=global_scene(root,{'window':'closed','lamp':'off'},extended=True)
            self.assertEqual(len(scene.points),10)
            self.assertEqual({p.target_type for p in scene.points if p.detector=='gazebo_virtual_risk'},set(OPTIONS))
        with self.assertRaises(ValueError):validate_extended({**DEFAULTS,'gas':'zero'})

if __name__=='__main__':unittest.main()
