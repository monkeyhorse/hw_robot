"""ROS-independent, verified static YOLOv8 ONNX runtime and timestamp scheduler."""
import ast,hashlib,json,math,time
from pathlib import Path
import cv2
import numpy as np
from .base import Detector,DetectionResult,read_image

ROOT=Path(__file__).resolve().parents[1]
STATE_LABEL_PAIRS = (
    ('door_open', 'door_closed'),
    ('window_open', 'window_closed'),
    ('light_on', 'light_off'),
)

def letterbox(image,size=640):
    h,w=image.shape[:2];scale=min(size/w,size/h)
    nw,nh=round(w*scale),round(h*scale);left=(size-nw)//2;top=(size-nh)//2
    canvas=np.full((size,size,3),114,dtype=np.uint8)
    canvas[top:top+nh,left:left+nw]=cv2.resize(image,(nw,nh))
    tensor=np.ascontiguousarray(canvas[:,:,::-1].transpose(2,0,1)[None],dtype=np.float32)/255
    return tensor,(scale,left,top,w,h)

def decode(output,geometry,names,pose=False,threshold=.25):
    expected=56 if pose else 4+len(names)
    raw=np.asarray(output)
    if raw.ndim!=3 or raw.shape[0]!=1 or raw.shape[1]!=expected or not np.isfinite(raw).all():
        raise ValueError('Unsupported or non-finite YOLO output')
    rows=raw[0].T;classes=np.zeros(len(rows),dtype=int) if pose else rows[:,4:].argmax(axis=1)
    scores=rows[:,4] if pose else rows[np.arange(len(rows)),4+classes]
    keep=scores>=threshold;rows=rows[keep];scores=scores[keep];classes=classes[keep]
    scale,left,top,w,h=geometry
    half_sizes=rows[:,2:4]/2
    corners=np.concatenate((rows[:,:2]-half_sizes,rows[:,:2]+half_sizes),axis=1)
    corners=np.clip((corners-[left,top,left,top])/scale,0,[w,h,w,h])
    sizes=corners[:,2:]-corners[:,:2]
    boxes=np.concatenate((corners[:,:2],sizes),axis=1)
    visible=(sizes>0).all(axis=1)
    chosen=[]
    # Competing states of the same object share an NMS group.
    groups=classes.copy()
    for group, pair in enumerate(STATE_LABEL_PAIRS, start=1):
        ids=[index for index,label in names.items() if label in pair]
        if len(ids)==2:
            groups[np.isin(classes,ids)]=-group
    for group in np.unique(groups):
        ids=np.flatnonzero((groups==group)&visible)
        if not ids.size:
            continue
        selected=cv2.dnn.NMSBoxes(boxes[ids].tolist(),scores[ids].tolist(),threshold,.45)
        chosen.extend(ids[np.asarray(selected,dtype=int).reshape(-1)].tolist())
    records=[]
    for idx in sorted(chosen,key=lambda i:float(scores[i]),reverse=True)[:100]:
        record=dict(label=names[int(classes[idx])],confidence=float(scores[idx]),box=corners[idx].tolist())
        if pose:
            points=rows[idx,5:].reshape(17,3).copy()
            # Match Ultralytics scale_coords: keypoints use unrounded theoretical padding.
            pad_x=(640-w*scale)/2;pad_y=(640-h*scale)/2
            points[:,0]=np.clip((points[:,0]-pad_x)/scale,0,w);points[:,1]=np.clip((points[:,1]-pad_y)/scale,0,h)
            record['keypoints']=points.tolist()
        records.append(record)
    return records

class YoloModel:
    def __init__(self,filename,pose=False,folder=None):
        import onnxruntime as ort
        folder=Path(folder or ROOT/'models/yolov8')
        manifest=json.loads((folder/'onnx_manifest.json').read_text())
        expected=next((x['sha256'] for x in manifest['models'] if x['file']==filename),None)
        if expected is None:raise ValueError('Model missing from verified export manifest')
        path=folder/filename
        if hashlib.sha256(path.read_bytes()).hexdigest()!=expected:raise ValueError('Model checksum mismatch')
        options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
        self.session=ort.InferenceSession(str(path),sess_options=options,providers=['CPUExecutionProvider'])
        self.input=self.session.get_inputs()[0]
        if self.input.shape!=[1,3,640,640]:raise ValueError('Expected static 640 model')
        self.names=ast.literal_eval(self.session.get_modelmeta().custom_metadata_map['names'])
        if pose and self.names!={0:'person'}:raise ValueError('Expected person pose model')
        self.pose=pose;self.filename=filename;self.sha256=expected

    def infer(self,image):
        started=time.perf_counter();tensor,geometry=letterbox(image)
        forward=time.perf_counter();raw=self.session.run(None,{self.input.name:tensor})[0]
        forward_ms=(time.perf_counter()-forward)*1000
        results=decode(raw,geometry,self.names,self.pose)
        return dict(model=self.filename,sha256=self.sha256,detections=results,forward_ms=round(forward_ms,3),elapsed_ms=round((time.perf_counter()-started)*1000,3))

class YoloProfileEngine:
    def __init__(self,profile='edge'):
        config=json.loads((ROOT/'configs/vision_profiles.json').read_text(encoding='utf-8'))
        if profile not in config['profiles']:raise ValueError('Unknown vision profile')
        self.profile=profile;self.config=config['profiles'][profile]
        self.models={name:YoloModel(self.config[name],pose=name=='pose') for name in ('detector','pose')}
        self.cache={};self.last_timestamp=None

    def infer(self,image,timestamp=None,force=False):
        timestamp=time.monotonic() if timestamp is None else timestamp
        if not math.isfinite(timestamp) or self.last_timestamp is not None and timestamp<=self.last_timestamp:
            raise ValueError('Frame timestamp must increase and be finite')
        self.last_timestamp=timestamp;started=time.perf_counter();channels={}
        for name,model in self.models.items():
            interval=self.config['object_interval_s' if name=='detector' else 'pose_interval_s']
            cached=self.cache.get(name);fresh=force or cached is None or timestamp-cached['observed_at']>=interval-1e-9
            if fresh:self.cache[name]=dict(model.infer(image),observed_at=timestamp)
            channels[name]=dict(self.cache[name],fresh=fresh,age_s=round(timestamp-self.cache[name]['observed_at'],6))
        return dict(schema=1,profile=self.profile,method='yolov8_onnx_cpu',timestamp=timestamp,channels=channels,
                    elapsed_ms=round((time.perf_counter()-started)*1000,3),identity='unknown',fall='unknown',home_states='not_trained')

class YoloProfileDetector(Detector):
    def __init__(self,profile='edge'):self.profile=profile;self.engine=None
    def detect(self,image_path):
        try:
            if self.engine is None:self.engine=YoloProfileEngine(self.profile)
            record=self.engine.infer(read_image(image_path),force=True)
            people=record['channels']['pose']['detections'];count=len(people)
            return DetectionResult('UNCERTAIN','person_present' if count else 'no_person_detected',max((p['confidence'] for p in people),default=0.),record['method'],f'YOLO {self.profile} 检出 {count} 人；身份、跌倒和家庭状态待确认',record,record['elapsed_ms'])
        except (ImportError,OSError,ValueError,RuntimeError,cv2.error) as exc:
            return DetectionResult('UNCERTAIN','model_unavailable',0.,'yolov8_onnx_cpu',str(exc))

def annotate(image,record):
    canvas=image.copy()
    for channel,color in [('detector',(0,180,255)),('pose',(0,220,50))]:
        for obj in record['channels'][channel]['detections']:
            x,y,x2,y2=map(int,obj['box']);cv2.rectangle(canvas,(x,y),(x2,y2),color,2)
            cv2.putText(canvas,obj['label']+' %.2f'%obj['confidence'],(x,max(y-5,12)),cv2.FONT_HERSHEY_SIMPLEX,.4,color,1)
            for px,py,score in obj.get('keypoints',[]):
                if score>=.5:cv2.circle(canvas,(int(px),int(py)),3,color,-1)
    return canvas
