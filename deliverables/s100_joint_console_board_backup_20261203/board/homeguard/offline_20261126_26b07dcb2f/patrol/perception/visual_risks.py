"""YOLO17 posture adaptation and calibrated image-region candidates, not 3D safety."""
import cv2,numpy as np
from .pose_tracking import PoseSequenceTracker,iou
from .visual_state import validate_scene

def posture17(points):
    points=np.asarray(points,dtype=float)
    if points.shape!=(17,3) or not np.isfinite(points).all() or (points[[5,6,11,12],2]<.5).any():return 'unknown'
    shoulders=points[[5,6],:2].mean(axis=0);hips=points[[11,12],:2].mean(axis=0);dx,dy=np.abs(shoulders-hips)
    if np.hypot(dx,dy)<10:return 'unknown'
    return 'horizontal_candidate' if dx>1.3*dy else 'upright_candidate' if dy>1.3*dx else 'ambiguous'

def inside(point,polygon):
    return bool(polygon and cv2.pointPolygonTest(np.array(polygon,dtype=np.float32),point,False)>=0)

class VisualRiskEngine:
    def __init__(self,config=None):
        self.config=validate_scene(config or {})
        self.tracker=PoseSequenceTracker(floor_polygon=self.config.get('floor_polygon'),bed_polygon=self.config.get('rest_polygon'))
        self.box_history={};self.drop_since={}
    def infer(self,record,shape,timestamp,frame_id,identity=None):
        h,w=shape[:2];people=[]
        for person in record['channels']['pose']['detections']:
            people.append(dict(box=person['box'],detector_box=person['box'],posture=posture17(person['keypoints'])))
        tracks=self.tracker.update({'people':people,'image_size':[w,h]},timestamp,frame_id)
        for track in tracks:
            x1,y1,x2,y2=track['bbox'];matches=[]
            for face in identity or []:
                a,b,c,d=face['box'];cx,cy=(a+c)/2,(b+d)/2
                if face.get('identity')=='member_candidate' and x1<=cx<=x2 and y1<=cy<=y2:matches.append(face)
            if len(matches)==1:
                track.update(identity='member_candidate',member_id=matches[0]['member_id'],configured_role=matches[0]['role'],role_source='user_enrollment_not_age_inference',liveness='unknown')
        hazards=[]
        for obj in record['channels']['detector']['detections']:
            x1,y1,x2,y2=obj['box'];foot=((x1+x2)/2/w,y2/h)
            if inside(foot,self.config.get('walkway_polygon')):hazards.append(dict(kind='walkway_object_candidate',label=obj['label'],box=obj['box'],scope='2D ROI overlap only, not obstacle depth or collision clearance'))
            if obj['label']=='person' and inside(foot,self.config.get('danger_polygon')):hazards.append(dict(kind='person_in_configured_danger_zone',box=obj['box'],age='unknown'))
        for hazard in hazards:
            if hazard['kind']=='person_in_configured_danger_zone':
                body=max(tracks,key=lambda t:iou(t['bbox'],hazard['box']),default=None)
                if body and iou(body['bbox'],hazard['box'])>.3 and body.get('configured_role'):
                    hazard.update(configured_role=body['configured_role'],member_id=body['member_id'],role_source='user_enrollment_not_age_inference',requires_review=True)
        for track in tracks:
            if track['label']=='suspected_persistent_floor_lying':hazards.append(dict(kind=track['label'],track_id=track['track_id'],scope='Heuristic persistent floor-lying candidate, not confirmed fall'))
            key=track['track_id'];box=track['bbox'];x1,y1,x2,y2=box;cx,cy=(x1+x2)/2/w,(y1+y2)/2/h;bh=max(1.,y2-y1);bw=max(1.,x2-x1)
            history=[sample for sample in self.box_history.get(key,[]) if timestamp-sample['at']<=1.2]
            reference=max(history,key=lambda r:r['height'],default=None)
            candidate=bool(reference and inside((cx,cy),self.config.get('floor_polygon')) and not inside((cx,cy),self.config.get('rest_polygon')) and cy-reference['cy']>.2 and bh/reference['height']<.8 and bw/bh>.95)
            if candidate:
                self.drop_since.setdefault(key,{'at':timestamp,'last':timestamp,'frames':0});self.drop_since[key]['frames']+=1;self.drop_since[key]['last']=timestamp
                if timestamp-self.drop_since[key]['at']>=.25 and self.drop_since[key]['frames']>=3:
                    hazards.append(dict(kind='rapid_body_drop_candidate',track_id=key,requires_review=True,scope='Rapid box descent and flattening in fixed calibrated view; may be bending/cropping, NOT confirmed fall; camera motion not compensated'))
            elif key in self.drop_since and timestamp-self.drop_since[key]['last']>.35:self.drop_since.pop(key,None)
            history.append(dict(at=timestamp,cy=cy,height=bh));self.box_history[key]=history
        for key in list(self.drop_since):
            if timestamp-self.drop_since[key]['last']>.35:self.drop_since.pop(key)
        for key in list(self.box_history):
            if timestamp-self.box_history[key][-1]['at']>1.5:self.box_history.pop(key)
        return dict(tracks=tracks,hazards=hazards,walkway_safety='UNKNOWN',identity=identity,scope='Visual candidates require review; unknown people are not automatically intruders; configured rest zones take priority')
