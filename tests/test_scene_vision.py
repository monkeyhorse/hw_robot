import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from perception.visual_state import validate_scene,VisualStateEngine
from perception.face_identity import FaceEngine
from perception.visual_risks import posture17,VisualRiskEngine

class SceneVisionTests(unittest.TestCase):
    def test_bad_regions_are_rejected(self):
        for scene in [{'rois':['window']},{'rois':[{'name':'x','task':'window','rect':[0,0,2,1],'expected':'closed'}]},{'floor_polygon':[[0,0],[1,1]]}]:
            with self.assertRaises((ValueError,TypeError)):validate_scene(scene)

    def test_single_reference_does_not_invent_two_state_training(self):
        # Exercise reference selection independently from neural inference.
        engine=VisualStateEngine.__new__(VisualStateEngine);engine.encoder_sha='test';engine.text_features={'window':np.array([[1.,0.],[0.,1.],[.5,.5]])}
        engine.feature=lambda image,rect:np.array([[1.,0.]])
        engine.gallery=lambda:{'samples':[{'name':'w','task':'window','label':'open','feature':[1.,0.],'source_sha256':'a'},{'name':'w','task':'window','label':'closed','feature':[0.,1.],'source_sha256':'b'}]}
        roi={'name':'w','task':'window','rect':[0,0,1,1],'expected':'closed'}
        result=engine.infer(np.zeros((30,30,3),np.uint8),[roi],'a')[0]
        self.assertEqual(result['candidate'],'open');self.assertTrue(result['reference_replay']);self.assertTrue(result['requires_review']);self.assertEqual(result['state'],'UNCERTAIN')

    def test_face_enrollment_requires_permission_and_explicit_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            engine=FaceEngine.__new__(FaceEngine);engine.gallery_path=Path(folder)/'gallery.json';engine.model_sha='test'
            good={'quality_ok':True,'embedding':[1.,0.]};engine.features=lambda image:[good,good]
            with self.assertRaises(ValueError):engine.enroll('unused','A','elder',False)
            with patch('perception.face_identity.read_image',return_value=np.zeros((2,2,3))):
                with self.assertRaises(ValueError):engine.enroll('unused','A','elder',True)
                member=engine.enroll('unused','A','elder',True,0)
            self.assertEqual(member['role'],'elder');self.assertEqual(member['template_count'],1)
            engine.delete(member['id']);self.assertEqual(engine.gallery()['members'],[])

    def test_pose17_quality_and_no_single_frame_fall_confirmation(self):
        points=np.zeros((17,3));points[:,2]=.9;points[[5,6],:2]=[100,100];points[[11,12],:2]=[170,100]
        self.assertEqual(posture17(points),'horizontal_candidate')
        config={'floor_polygon':[[0,0],[1,0],[1,1],[0,1]]};engine=VisualRiskEngine(config)
        record={'channels':{'pose':{'detections':[{'box':[50,50,200,150],'keypoints':points.tolist()}]},'detector':{'detections':[]}}}
        a=engine.infer(record,(300,300,3),0.,'frame0');self.assertEqual(a['hazards'],[])
        for i in range(1,4):a=engine.infer(record,(300,300,3),float(i),f'frame{i}')
        self.assertEqual(a['hazards'][0]['kind'],'suspected_persistent_floor_lying');self.assertEqual(a['walkway_safety'],'UNKNOWN')
        points[5,2]=0.;self.assertEqual(posture17(points),'unknown')

    def test_rest_region_prevents_lying_alert_and_path_has_no_safe_claim(self):
        polygon=[[0,0],[1,0],[1,1],[0,1]];engine=VisualRiskEngine({'floor_polygon':polygon,'rest_polygon':polygon,'walkway_polygon':polygon})
        points=np.zeros((17,3));points[:,2]=.9;points[[5,6],:2]=[50,50];points[[11,12],:2]=[120,50]
        record={'channels':{'pose':{'detections':[{'box':[0,0,200,100],'keypoints':points.tolist()}]},'detector':{'detections':[{'box':[0,0,50,50],'label':'chair'}]}}}
        for i in range(4):result=engine.infer(record,(300,300,3),float(i),str(i))
        self.assertNotIn('suspected_persistent_floor_lying',[r['kind'] for r in result['hazards']]);self.assertEqual(result['hazards'][0]['kind'],'walkway_object_candidate');self.assertEqual(result['walkway_safety'],'UNKNOWN')

    def test_rapid_body_drop_is_review_candidate_with_short_detection_gap(self):
        e=VisualRiskEngine({'floor_polygon':[[0,0],[1,0],[1,1],[0,1]]})
        points=np.zeros((17,3)).tolist()
        def record(box):return {'channels':{'pose':{'detections':[] if box is None else [{'box':box,'keypoints':points}]},'detector':{'detections':[]}}}
        e.infer(record([50,20,90,160]),(300,300,3),0.,'0')
        e.infer(record([50,50,110,190]),(300,300,3),.1,'mid1')
        e.infer(record([50,100,150,220]),(300,300,3),.2,'mid2')
        e.infer(record([50,150,180,230]),(300,300,3),.3,'1')
        e.infer(record(None),(300,300,3),.4,'2')
        e.infer(record([50,150,180,230]),(300,300,3),.6,'3')
        result=e.infer(record([50,150,180,230]),(300,300,3),.7,'4')
        events=[h for h in result['hazards'] if h['kind']=='rapid_body_drop_candidate']
        self.assertTrue(events);self.assertTrue(events[0]['requires_review'])

if __name__=='__main__':unittest.main()
