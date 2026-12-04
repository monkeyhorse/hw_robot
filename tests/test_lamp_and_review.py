import tempfile
from pathlib import Path
import unittest
import cv2
import numpy as np
from perception.gazebo_lamp import GazeboLampDetector
from perception.gazebo_window import GazeboWindowDetector


class LampAndReviewTests(unittest.TestCase):
    def test_expected_on_policy_does_not_change_the_visual_label(self):
        with tempfile.TemporaryDirectory() as folder:
            image=np.full((240,320,3),180,np.uint8)
            cv2.rectangle(image,(75,20),(245,220),(50,125,15),-1)
            cv2.rectangle(image,(85,30),(235,210),(15,210,255),-1)
            path=Path(folder)/'on.png';cv2.imwrite(str(path),image)
            strict=GazeboLampDetector('off').detect(path)
            allowed=GazeboLampDetector('on').detect(path)
            self.assertEqual(strict.predicted_label,allowed.predicted_label)
            self.assertEqual(strict.state,'ABNORMAL')
            self.assertEqual(allowed.state,'NORMAL')

    def test_lamp_on_off_and_missing_target_are_distinct(self):
        with tempfile.TemporaryDirectory() as folder:
            for name,color,expected in [('on',(15,210,255),'ABNORMAL'),('off',(65,65,65),'NORMAL'),('unknown',(220,220,220),'UNCERTAIN')]:
                image=np.full((240,320,3),180,np.uint8)
                cv2.rectangle(image,(75,20),(245,220),(50,125,15),-1)
                cv2.rectangle(image,(85,30),(235,210),color,-1)
                path=Path(folder)/(name+'.png');cv2.imwrite(str(path),image)
                self.assertEqual(GazeboLampDetector().detect(path).state,expected)

    def test_gray_occluder_is_not_misclassified_as_open_window(self):
        with tempfile.TemporaryDirectory() as folder:
            image=np.full((240,320,3),190,np.uint8)
            cv2.rectangle(image,(60,10),(260,200),(12,70,160),-1)
            cv2.rectangle(image,(70,20),(250,190),(120,120,120),-1)
            path=Path(folder)/'occluded.png';cv2.imwrite(str(path),image)
            result=GazeboWindowDetector().detect(path)
            self.assertEqual(result.state,'UNCERTAIN')
            self.assertGreater(result.metrics['neutral_fraction'],.45)
