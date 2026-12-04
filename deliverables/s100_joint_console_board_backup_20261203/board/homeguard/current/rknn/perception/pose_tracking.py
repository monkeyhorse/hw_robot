"""Short-lived geometric tracking; track IDs are not identities or authorizations."""
import math
from dataclasses import dataclass, field
import cv2
import numpy as np


def iou(a,b):
    x1,y1=max(a[0],b[0]),max(a[1],b[1]);x2,y2=min(a[2],b[2]),min(a[3],b[3])
    intersection=max(0,x2-x1)*max(0,y2-y1)
    union=max(0,a[2]-a[0])*max(0,a[3]-a[1])+max(0,b[2]-b[0])*max(0,b[3]-b[1])-intersection
    return intersection/union if union>0 else 0.


def posture17(points, keypoint_threshold=.5):
    points = np.asarray(points, dtype=float)
    if (points.shape != (17, 3) or not np.isfinite(points).all()
            or (points[[5, 6, 11, 12], 2] < keypoint_threshold).any()):
        return 'unknown'
    shoulders = points[[5, 6], :2].mean(axis=0)
    hips = points[[11, 12], :2].mean(axis=0)
    dx, dy = np.abs(shoulders - hips)
    if np.hypot(dx, dy) < 10:
        return 'unknown'
    return 'horizontal_candidate' if dx > 1.3 * dy else 'upright_candidate' if dy > 1.3 * dx else 'ambiguous'


@dataclass
class FallTrack:
    box: tuple
    seen_at: float
    history: list = field(default_factory=list)
    lying_since: float | None = None
    lying_frames: int = 0
    drop_confirmed: bool = False
    last_horizontal: float | None = None
    alert: str | None = None


class FallTracker:
    """Apply the console's rapid-drop and persistent-horizontal rules to YOLO17 tracks."""

    def __init__(self, keypoint_threshold=.5):
        self.tracks = []
        self.last_time = None
        self.keypoint_threshold = keypoint_threshold

    @staticmethod
    def geometry(box):
        x1, y1, x2, y2 = box
        return (x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1

    @classmethod
    def similarity(cls, a, b):
        overlap = iou(a, b)
        if overlap > .2:
            return overlap
        ax, ay, aw, ah = cls.geometry(a)
        bx, by, bw, bh = cls.geometry(b)
        distance = math.hypot(ax - bx, ay - by)
        ratio = (aw * ah) / (bw * bh)
        return .2 * (1 - distance / .35) if distance < .35 and .15 < ratio < 6 else 0.

    def update(self, people, image_height, now):
        if self.last_time is not None and now - self.last_time > 1:
            self.tracks.clear()
        self.last_time = now
        self.tracks = [track for track in self.tracks if now - track.seen_at <= (1.5 if track.alert else .8)]
        available = [track for track in self.tracks if now - track.seen_at <= .8]
        for person in people:
            box = tuple(value / image_height for value in person['box'])
            track = max(available, key=lambda item: self.similarity(box, item.box), default=None)
            if track is None or self.similarity(box, track.box) == 0:
                track = FallTrack(box, now)
                self.tracks.append(track)
            else:
                available = [item for item in available if item is not track]
            self.observe(track, person, box, now)
        for track in available:
            track.lying_since = None
            track.lying_frames = 0
            track.drop_confirmed = False
        return any(track.alert for track in self.tracks)

    def observe(self, track, person, box, now):
        _, center, width, height = self.geometry(box)
        posture = posture17(person['keypoints'], self.keypoint_threshold)
        horizontal = posture == 'horizontal_candidate' or (posture == 'ambiguous' and width >= height)
        track.history = [item for item in track.history if now - item[0] <= 1.5]
        reference = max((item for item in track.history if item[4] == 'upright_candidate'),
                        key=lambda item: item[2], default=None)
        if horizontal:
            fast_drop = False
            if reference is not None:
                _, before_center, before_height, before_width, _ = reference
                sinks = center - before_center > .06 and height < .92 * before_height
                flips = before_width < .8 * before_height and width > height and center - before_center > .02
                track.drop_confirmed |= sinks or flips
                fast_drop = (posture == 'horizontal_candidate' and width >= height
                             and center - before_center >= .2 and height <= .72 * before_height)
            if track.lying_since is None:
                track.lying_since = now
            track.last_horizontal = now
            track.lying_frames += 1
            duration = now - track.lying_since
            # A large drop can hide the shoulders and hips immediately after landing.
            # Require two reliable horizontal observations before accepting this path.
            quick_confirmation = fast_drop and track.lying_frames >= 2 and duration >= .12
            sustained_confirmation = track.lying_frames >= 4 and track.drop_confirmed and duration >= .8
            if quick_confirmation or sustained_confirmation:
                track.alert = 'fall_candidate'
            elif track.lying_frames >= 4 and duration >= 3 and track.alert is None:
                track.alert = 'lying_candidate'
        else:
            track.lying_since = None
            track.lying_frames = 0
            track.drop_confirmed = False
            if track.last_horizontal is not None and now - track.last_horizontal >= 1.5:
                track.alert = None
        track.box, track.seen_at = box, now
        track.history.append((now, center, height, width, posture))
        person['fall'] = track.alert or ('horizontal' if horizontal else
                                       'upright' if posture == 'upright_candidate' else 'unclear')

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
