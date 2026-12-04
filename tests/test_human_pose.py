import unittest,tempfile,json
from pathlib import Path
from unittest.mock import Mock
import numpy as np
from perception.human_pose import HumanPoseDetector,posture_candidate,HumanPoseEngine
from perception.pose_tracking import PoseSequenceTracker

class HumanPoseTests(unittest.TestCase):
    def person(self,posture='horizontal_candidate'):
        return {'box':[10,10,90,50],'detector_box':[10,10,90,50],'posture':posture}
    def frame(self,person=None):return {'image_size':[100,100],'people':[] if person is None else [person]}
    def test_low_visibility_and_nonfinite_pose_are_unknown(self):
        points=np.zeros((33,5));self.assertEqual(posture_candidate(points),'unknown')
        points[:]=float('nan');self.assertEqual(posture_candidate(points),'unknown')
    def test_floor_warning_requires_distinct_continuous_frames(self):
        tracker=PoseSequenceTracker(floor_polygon=[[0,0],[1,0],[1,1],[0,1]])
        for stamp in (0,1,2):self.assertNotEqual(tracker.update(self.frame(self.person()),stamp,str(stamp))[0]['state'],'ABNORMAL')
        event=tracker.update(self.frame(self.person()),3,'3')[0]
        self.assertEqual(event['state'],'ABNORMAL');self.assertEqual(event['identity'],'unknown');self.assertEqual(event['age'],'unknown')
        with self.assertRaises(ValueError):tracker.update(self.frame(self.person()),4,'3')
    def test_no_floor_calibration_and_rest_region_do_not_claim_fall(self):
        tracker=PoseSequenceTracker()
        for stamp in range(5):event=tracker.update(self.frame(self.person()),stamp,str(stamp))[0]
        self.assertEqual(event['state'],'UNCERTAIN')
        tracker=PoseSequenceTracker(floor_polygon=[[0,0],[1,0],[1,1],[0,1]],bed_polygon=[[0,0],[1,0],[1,1],[0,1]])
        for stamp in range(5):event=tracker.update(self.frame(self.person()),stamp,str(stamp))[0]
        self.assertEqual(event['state'],'NORMAL')
    def test_detection_gap_resets_temporal_evidence(self):
        tracker=PoseSequenceTracker(floor_polygon=[[0,0],[1,0],[1,1],[0,1]])
        tracker.update(self.frame(self.person()),0,'a');tracker.update(self.frame(),1,'b')
        event=tracker.update(self.frame(self.person()),2,'c')[0];self.assertNotEqual(event['state'],'ABNORMAL')
    def test_corrupt_model_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory)/'person_detection_mediapipe_2023mar.onnx').write_bytes(b'bad')
            detector=HumanPoseDetector(model_dir=directory)
            result=detector.detect('missing.jpg')
            self.assertEqual(result.state,'UNCERTAIN');self.assertEqual(result.predicted_label,'model_unavailable')
    def test_actual_public_image_model_smoke(self):
        root=Path(__file__).resolve().parents[1]
        image = root / 'data/public_samples/mediapipe_pose.jpg'
        model_dir = root / 'models/mediapipe'
        assets = (
            image,
            model_dir / 'person_detection_mediapipe_2023mar.onnx',
            model_dir / 'pose_estimation_mediapipe_2023mar.onnx',
        )
        if not all(asset.is_file() for asset in assets):
            self.skipTest('Run python scripts/fetch_pose_assets.py --public-samples first')
        import cv2
        if tuple(map(int,cv2.__version__.split('.')[:2]))<(4,10):self.skipTest('Use dedicated vision environment')
        detector=HumanPoseDetector();result=detector.detect(image)
        self.assertEqual(result.state,'UNCERTAIN');self.assertGreaterEqual(len(result.metrics['people']),1)
        self.assertEqual(len(result.metrics['people'][0]['landmarks']),33)
