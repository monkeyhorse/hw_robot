"""Shared camera/overlay helpers for the face tools (CLI and web UI).

No ROS, no Gazebo: this only touches a local camera or a local image/video file.
"""
import time
from pathlib import Path
import cv2,numpy as np

FONT_CANDIDATES=(r'C:\Windows\Fonts\msyh.ttc',r'C:\Windows\Fonts\msyhl.ttc',r'C:\Windows\Fonts\simhei.ttf')
COLOURS={'member_candidate':(80,200,80),'unknown':(60,140,220),'low_quality':(160,160,160)}
_FONT_CACHE={}


def font(size):
    from PIL import ImageFont
    if size in _FONT_CACHE:return _FONT_CACHE[size]
    chosen=None
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            try:chosen=ImageFont.truetype(path,size);break
            except OSError:pass
    _FONT_CACHE[size]=chosen or ImageFont.load_default()
    return _FONT_CACHE[size]


def open_camera(index,width,height):
    for backend in (cv2.CAP_DSHOW,cv2.CAP_MSMF,cv2.CAP_ANY):
        cap=cv2.VideoCapture(index,backend)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_FOURCC,cv2.VideoWriter_fourcc(*'MJPG'))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH,width);cap.set(cv2.CAP_PROP_FRAME_HEIGHT,height)
            cap.set(cv2.CAP_PROP_BUFFERSIZE,1)
            ok,frame=cap.read()
            if ok and frame is not None:return cap,frame
        cap.release()
    return None,None


def best_face(faces):
    usable=[f for f in faces if f['quality_ok'] and f.get('embedding') is not None]
    if not usable:return None
    return max(usable,key=lambda f:(f['box'][2]-f['box'][0])*(f['box'][3]-f['box'][1]))


def label_for(face):
    if face['identity']=='member_candidate':return f"{face['name']}  {face['similarity']:.3f}"
    if not face['quality_ok']:return 'too small/blurred'
    if face['similarity'] is None:return 'no gallery'
    return f"unknown  {face['similarity']:.3f}"


def draw_results(frame,result,note=''):
    """Draw boxes and Chinese labels. cv2.putText cannot render CJK, so PIL does the text."""
    from PIL import Image,ImageDraw
    annotated=frame.copy()
    for face in result.get('faces',[]):
        x1,y1,x2,y2=(int(round(v)) for v in face['box'])
        state=('member_candidate' if face['identity']=='member_candidate'
               else ('low_quality' if not face['quality_ok'] else 'unknown'))
        cv2.rectangle(annotated,(x1,y1),(x2,y2),COLOURS[state],2)
        image=Image.fromarray(cv2.cvtColor(annotated,cv2.COLOR_BGR2RGB))
        ImageDraw.Draw(image).text((x1+4,max(0,y1-24)),label_for(face),font=font(20),fill=(COLOURS[state][2],COLOURS[state][1],COLOURS[state][0]))  # BGR->RGB
        annotated=cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2BGR)
    if note:
        cv2.putText(annotated,note,(8,24),cv2.FONT_HERSHEY_SIMPLEX,.55,(235,235,235),1,cv2.LINE_AA)
    return annotated


class FrameSource:
    """Camera index, or a local image/video path, always exposing the latest frame."""

    def __init__(self,source,width=640,height=480,pace=True):
        self.source=source;self.width=width;self.height=height;self.pace=pace
        self.cap=None;self.still=None;self.loop_video=False;self.fps=0.;self._next=0.
        self.camera_index=None;self._retry_at=0.
        if isinstance(source,int):
            # 摄像头没插上时不退出：返回 None，页面继续开，插上会自动恢复
            self.camera_index=source
            self.cap,first=open_camera(source,width,height)
            if self.cap is None:self._retry_at=time.time()+3.0
        else:
            path=Path(source)
            if not path.exists():raise RuntimeError(f'找不到文件 {path}')
            if path.suffix.lower() in ('.jpg','.jpeg','.png','.bmp'):
                self.still=cv2.imread(str(path))
                if self.still is None:raise RuntimeError(f'读不了图片 {path}')
            else:
                self.cap=cv2.VideoCapture(str(path));self.loop_video=True
                if not self.cap.isOpened():raise RuntimeError(f'打不开视频 {path}')
                self.fps=float(self.cap.get(cv2.CAP_PROP_FPS) or 0.)
        self.last_frame=None;self.last_time=0.

    def read(self):
        if self.still is not None:
            self.last_frame=self.still.copy();self.last_time=time.time();return self.last_frame
        if self.camera_index is not None and self.cap is None:
            now=time.time()
            if now<self._retry_at:return None
            self.cap,_=open_camera(self.camera_index,self.width,self.height)
            if self.cap is None:
                self._retry_at=now+3.0
                return None
        if self.pace and self.fps>1:
            now=time.time()
            if self._next>now:time.sleep(min(.1,self._next-now))
            self._next=max(now,self._next)+1.0/self.fps
        ok,frame=self.cap.read()
        if not ok or frame is None:
            if self.loop_video:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES,0);ok,frame=self.cap.read()
            elif self.camera_index is not None:
                # 设备掉线：释放并等待重连
                self.cap.release();self.cap=None;self._retry_at=time.time()+3.0
            if not ok or frame is None:return None
        self.last_frame=frame;self.last_time=time.time();return frame

    def release(self):
        if self.cap is not None:self.cap.release()
        self.cap=None




