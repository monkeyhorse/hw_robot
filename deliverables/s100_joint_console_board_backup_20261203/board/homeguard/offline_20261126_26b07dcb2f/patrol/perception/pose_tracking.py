"""Short-lived geometric tracking; track IDs are not identities or authorizations."""
import math
import cv2
import numpy as np


def iou(a,b):
    x1,y1=max(a[0],b[0]),max(a[1],b[1]);x2,y2=min(a[2],b[2]),min(a[3],b[3])
    intersection=max(0,x2-x1)*max(0,y2-y1)
    union=max(0,a[2]-a[0])*max(0,a[3]-a[1])+max(0,b[2]-b[0])*max(0,b[3]-b[1])-intersection
    return intersection/union if union>0 else 0.

class PoseSequenceTracker:
    def __init__(self,persistence_seconds=3.,max_gap_seconds=1.5,floor_polygon=None,bed_polygon=None):
        if persistence_seconds<=0 or max_gap_seconds<=0:raise ValueError('Tracking timeouts must be positive')
        self.duration=persistence_seconds;self.max_gap=max_gap_seconds;self.floor=floor_polygon;self.bed=bed_polygon
        self.tracks={};self.counter=0;self.last_time=None;self.last_frame=None
    def update(self,record,timestamp,frame_id):
        if not math.isfinite(timestamp):raise ValueError('Invalid observation time')
        if self.last_time is not None and (timestamp<=self.last_time or frame_id==self.last_frame):raise ValueError('Frames must be distinct and monotonically timed')
        self.last_time=timestamp;self.last_frame=frame_id
        self.tracks={k:v for k,v in self.tracks.items() if timestamp-v['last']<=self.max_gap}
        available=set(self.tracks);assigned=set();results=[]
        for person in record['people']:
            box=person.get('box',person['detector_box']);match=max(available,key=lambda k:iou(box,self.tracks[k]['box']),default=None)
            if match is None or iou(box,self.tracks[match]['box'])<.3:
                self.counter+=1;match=self.counter;self.tracks[match]={'since':None,'count':0,'last':timestamp,'box':box}
            else:available.remove(match)
            track=self.tracks[match];assigned.add(match);track.update(last=timestamp,box=box)
            posture=person.get('posture','unknown');label='unknown';state='UNCERTAIN'
            if posture=='horizontal_candidate':
                if track['since'] is None:track['since']=timestamp
                track['count']+=1
                center=((box[0]+box[2])/2/record['image_size'][0],(box[1]+box[3])/2/record['image_size'][1])
                def inside(poly):return bool(poly and cv2.pointPolygonTest(np.array(poly,dtype=np.float32),center,False)>=0)
                if inside(self.bed):label='horizontal_in_configured_rest_region';state='NORMAL'
                elif inside(self.floor) and track['count']>=4 and timestamp-track['since']>=self.duration:
                    label='suspected_persistent_floor_lying';state='ABNORMAL'
                else:label='horizontal_support_unconfirmed'
            else:
                track['since']=None;track['count']=0
                if posture=='upright_candidate':label='upright_candidate';state='NORMAL'
            results.append({'track_id':match,'state':state,'label':label,'posture':posture,'bbox':box,
                            'identity':'unknown','age':'unknown','scope':'Heuristic pose/region rule; not confirmed fall or identity recognition'})
        for key in set(self.tracks)-assigned:self.tracks[key]['since']=None;self.tracks[key]['count']=0
        return results
