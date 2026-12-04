"""Real pretrained CPU inference; no simulator state or fixture files."""
from pathlib import Path
import hashlib,json,time
import cv2
import numpy as np
from .base import Detector,DetectionResult,read_image

ROOT=Path(__file__).resolve().parents[1]
EDGES=((11,12),(11,13),(13,15),(12,14),(14,16),(11,23),(12,24),(23,24),(23,25),(25,27),(24,26),(26,28))

class HumanPoseEngine:
    def __init__(self,model_dir=None,score_threshold=.5):
        if tuple(map(int,cv2.__version__.split('.')[:2]))<(4,10):
            raise RuntimeError('Human pose requires OpenCV >=4.10; use the dedicated vision Python environment')
        from third_party.opencv_zoo.models.person_detection_mediapipe.mp_persondet import MPPersonDet
        from third_party.opencv_zoo.models.pose_estimation_mediapipe.mp_pose import MPPose
        folder=Path(model_dir or ROOT/'models/mediapipe')
        self.model_hashes={}
        for filename,digest in [('person_detection_mediapipe_2023mar.onnx','47fd5599d6fa17608f03e0eb0ae230baa6e597d7e8a2c8199fe00abea55a701f'),('pose_estimation_mediapipe_2023mar.onnx','9d89c599319a18fb7d2e28451a883476164543182bafca5f09eb2cf767ed2f3f')]:
            actual=hashlib.sha256((folder/filename).read_bytes()).hexdigest()
            if actual!=digest:raise ValueError('Model checksum mismatch: '+filename)
            self.model_hashes[filename]=actual
        self.detector=MPPersonDet(str(folder/'person_detection_mediapipe_2023mar.onnx'),scoreThreshold=score_threshold)
        self.pose=MPPose(str(folder/'pose_estimation_mediapipe_2023mar.onnx'))

    def infer(self,image):
        started=time.perf_counter();people=self.detector.infer(image);records=[]
        for person in people:
            if not np.isfinite(person).all():continue
            pose=self.pose.infer(image,person)
            record={'detector_score':float(person[-1]),'detector_box':person[:4].tolist(),'pose_score':None,'landmarks':[],'posture':'unknown'}
            if pose is not None and np.isfinite(pose[1][:33]).all():
                record.update(box=pose[0].reshape(-1).tolist(),pose_score=float(pose[-1]),landmarks=pose[1][:33].tolist())
                record['posture']=posture_candidate(record['landmarks'])
            records.append(record)
        return {'schema':1,'method':'opencv_zoo_mediapipe_onnx_cpu','people':records,
                'elapsed_ms':round((time.perf_counter()-started)*1000,3),'image_size':[image.shape[1],image.shape[0]],
                'scope':'Pretrained person/pose inference; no identity, age, or confirmed fall inference'}


def posture_candidate(landmarks,visibility=.6):
    points=np.asarray(landmarks,dtype=float)
    if points.shape!=(33,5) or not np.isfinite(points).all():return 'unknown'
    selected=points[[11,12,23,24]]
    if (selected[:,3:]<visibility).any():return 'unknown'
    shoulders=points[[11,12],:2].mean(axis=0);hips=points[[23,24],:2].mean(axis=0)
    dx,dy=np.abs(shoulders-hips)
    if np.hypot(dx,dy)<10:return 'unknown'
    return 'horizontal_candidate' if dx>dy*1.3 else 'upright_candidate' if dy>dx*1.3 else 'ambiguous'


def annotate(image,result):
    canvas=image.copy()
    for person in result['people']:
        if person.get('landmarks'):
            points=np.asarray(person['landmarks'])
            for a,b in EDGES:
                if min(points[a,3:])>.6 and min(points[b,3:])>.6:
                    cv2.line(canvas,tuple(points[a,:2].astype(int)),tuple(points[b,:2].astype(int)),(60,240,80),2)
            for point in points:
                if min(point[3:])>.6:cv2.circle(canvas,tuple(point[:2].astype(int)),3,(30,100,255),-1)
        box=person.get('box',person['detector_box']);x1,y1,x2,y2=map(int,box)
        cv2.rectangle(canvas,(x1,y1),(x2,y2),(0,210,250),2)
    cv2.putText(canvas,f"People: {len(result['people'])} | {result['elapsed_ms']:.1f} ms | identity unknown",(12,25),cv2.FONT_HERSHEY_SIMPLEX,.55,(20,20,220),2)
    return canvas


class HumanPoseDetector(Detector):
    def __init__(self,**config):self.config=config;self.engine=None
    def detect(self,image_path):
        try:
            if self.engine is None:self.engine=HumanPoseEngine(**self.config)
            record=self.engine.infer(read_image(image_path))
            count=len(record['people'])
            # Single image cannot prove fall, authorization, or the absence of people.
            return DetectionResult('UNCERTAIN','person_present' if count else 'no_person_detected',
                max((p['detector_score'] for p in record['people']),default=0.),record['method'],
                f'图像模型检出 {count} 人；身份、年龄与跌倒状态待确认',record,record['elapsed_ms'])
        except (OSError,ValueError,RuntimeError,cv2.error) as exc:
            return DetectionResult('UNCERTAIN','model_unavailable',0.,'opencv_zoo_mediapipe_onnx_cpu',str(exc))
