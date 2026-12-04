import unittest
from unittest.mock import Mock
import numpy as np
from perception.yolov8 import letterbox,decode,YoloProfileEngine,YoloProfileDetector

class YoloTests(unittest.TestCase):
    def test_letterbox_inverse_and_classwise_nms(self):
        tensor,geometry=letterbox(np.zeros((320,640,3),np.uint8))
        self.assertEqual(tensor.shape,(1,3,640,640));self.assertEqual(geometry,(1.,0,160,640,320))
        raw=np.zeros((1,6,3),np.float32)
        raw[0,:4,:]=np.array([[100,100,100],[260,260,260],[80,80,80],[60,60,60]])
        raw[0,4:,:]=[[.9,.8,.1],[.1,.1,.95]]
        results=decode(raw,geometry,{0:'person',1:'chair'})
        self.assertEqual(len(results),2)
        self.assertEqual(results[0]['box'],[60.,70.,140.,130.])
        self.assertEqual({r['label'] for r in results},{'person','chair'})

    def test_pose_layout_and_unsupported_outputs(self):
        raw=np.zeros((1,56,1),np.float32);raw[0,:5,0]=[100,260,80,60,.9]
        raw[0,5:,0]=np.tile([100,260,.8],17)
        result=decode(raw,(1,0,160,640,320),{0:'person'},True)[0]
        self.assertEqual(len(result['keypoints']),17);self.assertEqual(result['keypoints'][0][:2],[100.,100.])
        raw[0,5,0]=float('nan')
        with self.assertRaises(ValueError):decode(raw,(1,0,0,640,640),{0:'person'},True)
        with self.assertRaises(ValueError):decode(np.zeros((1,85,8400)),(1,0,0,640,640),{0:'person'})

    def test_opposing_window_states_share_nms_without_suppressing_a_door(self):
        names = {0: 'door_open', 1: 'window_open', 2: 'door_closed', 3: 'window_closed'}
        raw = np.zeros((1, 8, 4), np.float32)
        raw[0, :4] = [[110, 112, 110, 240], [120, 120, 120, 120],
                      [90, 90, 90, 80], [100, 100, 100, 100]]
        raw[0, [1+4, 3+4, 0+4, 3+4], np.arange(4)] = [.64, .57, .80, .77]
        results = decode(raw, (1, 0, 0, 640, 640), names, threshold=.35)
        self.assertEqual([row['label'] for row in results], ['door_open', 'window_closed', 'window_open'])
        self.assertEqual(results[-1]['box'], [65., 70., 155., 170.])
        window_only = decode(raw[:, [0, 1, 2, 3, 5, 7], :], (1, 0, 0, 640, 640),
                             {0: 'window_open', 1: 'window_closed'}, threshold=.35)
        self.assertEqual([row['label'] for row in window_only], ['window_closed', 'window_open'])

    def test_opposing_door_and_light_states_suppress_only_overlapping_boxes(self):
        for first, second in (('door_open', 'door_closed'), ('light_on', 'light_off')):
            with self.subTest(states=(first, second)):
                raw = np.zeros((1, 6, 3), np.float32)
                raw[0, :4] = [[100, 104, 185], [100, 100, 100], [80, 80, 80], [80, 80, 80]]
                raw[0, 4:] = [[.70, .10, .82], [.10, .90, .10]]
                result = decode(raw, (1, 0, 0, 640, 640), {0: first, 1: second})
                self.assertEqual([item['label'] for item in result], [second, first])
                self.assertEqual([item['box'][0] for item in result], [64, 145])

    def test_nms_compares_visible_boxes_and_ignores_padding_only(self):
        raw = np.array([[[-30, 20, -20], [100, 100, 100], [140, 40, 20],
                         [60, 60, 60], [.90, .80, .99]]], np.float32)
        result = decode(raw, (1, 0, 0, 640, 640), {0: 'person'})
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0]['confidence'], .90)
        self.assertEqual(result[0]['box'], [0, 70, 40, 130])

    def test_pose_duplicate_retains_the_winning_candidates_keypoints(self):
        raw = np.zeros((1, 56, 3), np.float32)
        raw[0, :5] = [[100, 105, 220], [120, 120, 120], [80, 80, 80],
                      [80, 80, 80], [.50, .90, .80]]
        for index, x in enumerate((100, 105, 220)):
            raw[0, 5:, index] = np.tile([x, 120, .75], 17)
        result = decode(raw, (1, 0, 0, 640, 640), {0: 'person'}, pose=True)
        self.assertEqual([item['keypoints'][0][0] for item in result], [105, 220])

    def test_scheduler_does_not_relabel_cached_observation_as_new(self):
        engine=YoloProfileEngine.__new__(YoloProfileEngine);engine.profile='edge'
        engine.config={'object_interval_s':1.,'pose_interval_s':.2};engine.cache={};engine.last_timestamp=None
        engine.models={n:Mock() for n in ('detector','pose')}
        for model in engine.models.values():model.infer.return_value={'detections':[]}
        engine.infer(None,timestamp=0)
        record=engine.infer(None,timestamp=.1)
        self.assertFalse(record['channels']['pose']['fresh']);self.assertEqual(record['channels']['pose']['observed_at'],0)
        self.assertEqual(record['channels']['pose']['age_s'],.1)
        record=engine.infer(None,timestamp=.2)
        self.assertTrue(record['channels']['pose']['fresh']);self.assertFalse(record['channels']['detector']['fresh'])
        for timestamp in (.2,-1,float('nan')):
            with self.assertRaises(ValueError):engine.infer(None,timestamp=timestamp)

    def test_people_are_never_confirmed_identity_or_fall(self):
        detector=YoloProfileDetector();detector.engine=Mock()
        detector.engine.infer.return_value={'channels':{'pose':{'detections':[{'confidence':.99}]}},'method':'yolov8_onnx_cpu','elapsed_ms':1}
        from unittest.mock import patch
        with patch('perception.yolov8.read_image',return_value=np.zeros((2,2,3),np.uint8)):
            result=detector.detect('unused.jpg')
        self.assertEqual(result.state,'UNCERTAIN');self.assertEqual(result.predicted_label,'person_present')

if __name__=='__main__':unittest.main()
