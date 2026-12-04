import tempfile
import unittest
from pathlib import Path
import cv2
import numpy as np
from perception.gazebo_window import GazeboWindowDetector
from tools.build_home_sim import build
import xml.etree.ElementTree as ET


class GazeboWindowTests(unittest.TestCase):
    def test_window_leaf_rotates_and_wall_has_an_aperture(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            build(root,window_state='open')
            world=ET.parse(root/'home.world').getroot().find('world')
            models={m.attrib['name']:m for m in world.findall('model')}
            opened=[float(v) for v in models['living_window_leaf'].find('pose').text.split()]
            self.assertAlmostEqual(opened[-1],1.4)
            self.assertLess(opened[0],-5.5)
            self.assertNotIn('west_wall',models)
            self.assertIn('window_sill_wall',models)
            build(root,window_state='closed')
            leaf=ET.parse(root/'home.world').find("world/model[@name='living_window_leaf']/pose")
            closed=[float(v) for v in leaf.text.split()]
            self.assertEqual(closed[-1],0)
            self.assertAlmostEqual(closed[1],-2.2)

    def test_camera_pixel_rules_and_missing_target(self):
        with tempfile.TemporaryDirectory() as folder:
            for label,fraction,state in [('closed',1,'NORMAL'),('open',0,'ABNORMAL'),('partial',.45,'UNCERTAIN')]:
                image=np.full((240,320,3),190,np.uint8)
                cv2.rectangle(image,(60,30),(260,220),(12,70,160),-1)
                cv2.rectangle(image,(68,38),(252,212),(10,10,10),-1)
                if fraction:
                    cv2.rectangle(image,(68,38),(68+int(184*fraction),212),(210,150,25),-1)
                path=Path(folder)/f'{label}.png'
                cv2.imwrite(str(path),image)
                result=GazeboWindowDetector().detect(path)
                self.assertEqual(result.state,state,label)
            blank=Path(folder)/'missing.png'
            cv2.imwrite(str(blank),np.full((240,320,3),180,np.uint8))
            self.assertEqual(GazeboWindowDetector().detect(blank).state,'UNCERTAIN')
