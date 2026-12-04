"""Local web UI for fall-candidate validation with a webcam or a video file.

Two independent backends, shown together by default:
  * detector : third-party 2-class YOLOv8 (Fallen / Standing) - single frame only
  * pose     : YOLOv8-pose skeleton + posture/temporal rules (no training needed)

Neither backend is a confirmed fall detector. A "candidate" needs the condition to persist
for --min-seconds; that is the only thing that makes a single-frame vote meaningful here.
No ground-plane calibration, no depth, no 3D pose, no claim of home accuracy.

  python scripts/run_fall_web.py --source 0 --port 8013
  python scripts/run_fall_web.py --source data/public_samples/fall-01-cam0.mp4 --backend both
"""
import argparse,json,threading,time,traceback
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import cv2,numpy as np,sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
from face_overlay import FrameSource,font
from perception.visual_risks import posture17

SKELETON=((5,6),(5,7),(7,9),(6,8),(8,10),(5,11),(6,12),(11,12),(11,13),(13,15),(12,14),(14,16))
COLOR={'fallen':(60,60,230),'standing':(90,200,90),'unknown':(150,150,150),'skeleton':(240,200,60),'ghost':(110,110,110)}
STATE={'jpeg':None,'result':None,'events':[],'paused':False,'fps':0.,'frames':0,
       'error':None,'source':None,'started':time.time()}
LOCK=threading.Lock()


def _label(frame,text,xy,colour,size=20):
    from PIL import Image,ImageDraw
    image=Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB))
    ImageDraw.Draw(image).text(xy,text,font=font(size),fill=(colour[2],colour[1],colour[0]))  # BGR->RGB
    return cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2BGR)


class Track:
    """Per-person state: lying timer, drop timestamp, and a state-driven alert."""

    __slots__=('box','last_seen','history','lying_since','drop_at','alert_active','alert_kind','alert_started','upright_since','suppressed')

    def __init__(self,box):
        self.box=box;self.last_seen=time.time();self.history=[]
        self.lying_since=None;self.drop_at=None
        self.alert_active=False;self.alert_kind='';self.alert_started=0.;self.upright_since=None;self.suppressed=False


def iou(a,b):
    ax1,ay1,ax2,ay2=a;bx1,by1,bx2,by2=b
    ix=max(0,min(ax2,bx2)-max(ax1,bx1));iy=max(0,min(ay2,by2)-max(ay1,by1))
    inter=ix*iy
    area=(ax2-ax1)*(ay2-ay1)+(bx2-bx1)*(by2-by1)-inter
    return inter/area if area>0 else 0.


class FallEngine:
    """Pose-led posture rule with two independent paths to a candidate.

    Path A (dynamic): posture turns horizontal/flat AND a rapid body drop was seen recently.
    Path B (static):  posture stays horizontal/flat for --static-seconds, even without a drop.
                      This covers the patrol camera arriving after the person already fell.
    Either path latches an alert for --hold-seconds, so the state does not blink for one frame.
    """

    def __init__(self,backend,det_path,pose_path,device,min_seconds,conf,require_drop=True,
                 static_seconds=3.0,hold_seconds=1.0,drop_window=1.5,load_models=True,
                 clear_seconds=2.0,lost_seconds=3.0):
        self.backend=backend;self.min_seconds=min_seconds;self.conf=conf;self.device=device
        self.require_drop=require_drop;self.static_seconds=static_seconds
        self.hold_seconds=hold_seconds          # 最短显示时间，只为压住抖动，不再是无脑锁 10 秒
        self.clear_seconds=clear_seconds        # 起身后多久解除
        self.lost_seconds=lost_seconds          # 人从画面消失后多久解除
        self.drop_window=drop_window;self._frame_h=480.
        self.detector=None;self.pose=None
        if load_models:
            from ultralytics import YOLO
            if backend in ('detector','both'):self.detector=YOLO(str(det_path))
            if backend in ('pose','both'):self.pose=YOLO(str(pose_path))
        self.tracks={}
        self.clear_requested_at=0.   # 手动解除时刻：此前的告警一律作废，新事件仍会重新报

    def dismiss(self,now=None):
        """Manual acknowledge: suppress alerts that started before now."""
        self.clear_requested_at=now if now is not None else time.time()
        for track in self.tracks.values():
            track.suppressed=True          # 直到这个人换姿势或离开，不再重复报警
            track.alert_active=False;track.upright_since=None
        return self.clear_requested_at

    def _match(self,person_box,now,frame_h=None):
        """IoU 为主，中心距离兜底——人快速倒下时框形状剧变，单靠 IoU 会跟丢。"""
        best=None;best_score=0.
        x1,y1,x2,y2=person_box;cx,cy=(x1+x2)/2,(y1+y2)/2
        height=max(1.,frame_h or self._frame_h)
        for key,track in self.tracks.items():
            if now-track.last_seen>2.0:continue
            value=iou(person_box,track.box)
            bx1,by1,bx2,by2=track.box
            tx,ty=(bx1+bx2)/2,(by1+by2)/2
            dist=((cx-tx)**2+(cy-ty)**2)**.5
            area_now=(x2-x1)*(y2-y1);area_then=max(1.,(bx2-bx1)*(by2-by1))
            ratio=area_now/area_then
            # 倒下时框会整体下移、变扁：中心距离 <35% 画面高且面积比在合理区间就认作同一人
            near=dist/height<0.35 and 0.15<ratio<6.
            score=value if value>0.2 else (0.19 if near else 0.)
            if score>best_score:best,best_score=key,score
        return best

    def _drop(self,box,frame_h,now,track):
        """Rapid drop: centre sinks and/or the box flips from tall to wide inside the window."""
        if track is None:return False
        recent=[sample for sample in track.history if now-sample[0]<=self.drop_window]
        if not recent:return False
        ref_t,ref_cy,ref_h,ref_w=max(recent,key=lambda sample:sample[2])
        x1,y1,x2,y2=box
        cy=((y1+y2)/2)/frame_h;h=(y2-y1)/frame_h;w=(x2-x1)/frame_h
        sinks=(cy-ref_cy)>0.06 and h<0.92*ref_h
        flips=(ref_w/max(1e-6,ref_h))<0.8 and (w/max(1e-6,h))>1.0 and (cy-ref_cy)>0.02
        return bool(sinks or flips)

    def _decide(self,track,posture,flat,drop,detector_fallen,now):
        """Pure decision for one person; returns (vote, reason, kind)."""
        # 只有明确判为横躺、或姿态含糊+扁框才算躺；unknown（关键点不全）不算，
        # 否则半身/近景画面会被误判
        lying=posture=='horizontal_candidate' or (flat and posture=='ambiguous')
        if not lying:
            return False,'',''
        if drop:
            return True,'pose:horizontal+drop','突发跌倒'
        # 看不到下坠（例如相机来晚了）：横躺持续够久也算候选
        if track is not None and track.lying_since is not None and (now-track.lying_since)>=self.static_seconds:
            return True,f'pose:horizontal {self.static_seconds:.0f}s','已倒地(未见下坠)'
        if not self.require_drop:
            return True,'pose:horizontal(未启用下坠判据)','横躺'
        return False,'',''

    def infer(self,frame):
        now=time.time();people=[];detector_only=[]
        if self.pose is not None:
            result=self.pose.predict(frame,conf=self.conf,iou=.5,agnostic_nms=True,verbose=False,device=self.device)[0]
            for box,points,conf in zip(result.boxes.xyxy.tolist(),result.keypoints.data.tolist(),result.boxes.conf.tolist()):
                people.append(dict(box=box,label='person',conf=float(conf),posture=posture17(np.asarray(points)),keypoints=points))
        if self.detector is not None:
            result=self.detector.predict(frame,conf=self.conf,iou=.5,agnostic_nms=True,verbose=False,device=self.device)[0]
            for box,cls,conf in zip(result.boxes.xyxy.tolist(),result.boxes.cls.tolist(),result.boxes.conf.tolist()):
                label=self.detector.names[int(cls)]
                matched=next((p for p in people if iou(p['box'],box)>.3),None)
                if matched is not None:
                    if matched.get('det_label')!='Fallen':matched.update(det_label=label,det_conf=float(conf))
                else:
                    detector_only.append(dict(box=box,label=label,conf=float(conf)))
        frame_h=float(frame.shape[0]) or 1.
        self._process(people,frame_h,now)
        active=self.alert_active()
        return dict(people=people,detector_only=detector_only,
                    state='fall_candidate' if active else 'normal',
                    latched=bool(active),now=now)

    def alert_active(self):
        # 告警状态来自轨迹而不是当前帧：人走出画面后仍保持 lost_seconds
        return any(track.alert_active for track in self.tracks.values())

    def _process(self,people,frame_h,now):
        """Decide and latch for a batch of people. Shared by inference and --selftest."""
        self._frame_h=frame_h
        for person in people:
            x1,y1,x2,y2=person['box'];w=max(1.,x2-x1);h=max(1.,y2-y1)
            flat=bool(w/h>=0.95)
            key=self._match(person['box'],now,frame_h)
            track=self.tracks.get(key)
            drop=self._drop(person['box'],frame_h,now,track)
            vote,reason,kind=self._decide(track,person.get('posture'),flat,drop,
                                          person.get('det_label')=='Fallen',now)
            person.update(flat=flat,drop=drop,vote=vote,reason=reason,kind=kind,track=key)
        self._update(people,now)
        return [p for p in people if p.get('candidate')]

    def _update(self,people,now):
        frame_h=self._frame_h
        for person in people:
            key=person['track']
            if key is None:
                key=f't{int(now*1000)%1000000}_{len(self.tracks)}'
                self.tracks[key]=Track(person['box']);person['track']=key
            track=self.tracks[key]
            track.box=person['box'];track.last_seen=now
            x1,y1,x2,y2=person['box']
            track.history=[s for s in track.history if now-s[0]<=2.0]
            track.history.append((now,((y1+y2)/2)/frame_h,(y2-y1)/frame_h,(x2-x1)/frame_h))
            # 横躺计时：连续满足才累计，姿态恢复直立就清零
            if person['vote'] or person.get('flat'):
                if track.lying_since is None:track.lying_since=now
            else:
                track.lying_since=None
            if person['drop']:track.drop_at=now

            upright=person.get('posture')=='upright_candidate'
            if upright or not (person['vote'] or person.get('flat')):
                track.suppressed=False     # 姿态恢复/离开躺姿，解除人工抑制
            fresh=(person['vote'] and not track.suppressed and track.lying_since is not None
                   and (now-track.lying_since)>=self.min_seconds)

            # 状态驱动：起身 -> 宽限 clear_seconds 后解除；仍横躺 -> 一直保持
            if fresh and not track.alert_active:
                track.alert_active=True;track.alert_started=now;track.alert_kind=person['kind']
                track.upright_since=None;person['new_alert']=True
            if track.alert_active:
                if track.alert_started<=self.clear_requested_at:      # 已被手动解除
                    track.alert_active=False;track.upright_since=None
                elif upright:
                    if track.upright_since is None:track.upright_since=now
                    if now-track.upright_since>=self.clear_seconds and now-track.alert_started>=self.hold_seconds:
                        track.alert_active=False;track.upright_since=None
                else:
                    track.upright_since=None
            person['candidate']=track.alert_active
            person['kind']=track.alert_kind or person['kind']
            person['duration']=(now-track.alert_started) if track.alert_active else 0.
            person['reason']=person['reason'] or ('alert' if track.alert_active else '')

        # 人从画面消失：超过 lost_seconds 就把该轨迹的告警解除
        for key in [k for k,t in self.tracks.items() if now-t.last_seen>self.lost_seconds]:
            track=self.tracks[key]
            if track.alert_active and now-track.last_seen>=self.lost_seconds:
                track.alert_active=False
            if now-track.last_seen>max(2.0,self.lost_seconds):self.tracks.pop(key,None)



def draw(frame,result,note):
    annotated=frame.copy()
    for ghost in result.get('detector_only',[]):
        x1,y1,x2,y2=(int(round(v)) for v in ghost['box'])
        cv2.rectangle(annotated,(x1,y1),(x2,y2),COLOR['ghost'],1)
        annotated=_label(annotated,f"{ghost['label']}? 无姿态",(x1+3,max(0,y1-18)),COLOR['ghost'],15)
    for person in result['people']:
        x1,y1,x2,y2=(int(round(v)) for v in person['box'])
        fallen=person.get('det_label')=='Fallen' or person.get('candidate')
        colour=COLOR['fallen'] if fallen else (COLOR['standing'] if person.get('det_label')=='Standing' else COLOR['unknown'])
        cv2.rectangle(annotated,(x1,y1),(x2,y2),colour,3 if person.get('candidate') else 2)
        if person.get('keypoints'):
            points=np.asarray(person['keypoints'],dtype=float)
            for a,b in SKELETON:
                if points[a,2]>.4 and points[b,2]>.4:
                    cv2.line(annotated,(int(points[a,0]),int(points[a,1])),(int(points[b,0]),int(points[b,1])),COLOR['skeleton'],2)
            for x,y,v in points:
                if v>.4:cv2.circle(annotated,(int(x),int(y)),3,COLOR['skeleton'],-1)
        tag=person.get('det_label') or 'person'
        if person.get('posture'):tag+=f" | {person['posture']}"
        if person.get('candidate'):
            tag+=f" | {person.get('kind') or '疑似跌倒'} {person.get('duration',0):.1f}s"
        elif person.get('drop'):
            tag+=" | 下坠中"
        annotated=_label(annotated,tag,(x1+4,max(0,y1-26)),colour)
    if result['state']=='fall_candidate':
        cv2.rectangle(annotated,(0,0),(annotated.shape[1]-1,annotated.shape[0]-1),COLOR['fallen'],8)
    annotated=_label(annotated,note,(8,6),(240,240,240),18)
    return annotated


class Worker(threading.Thread):
    daemon=True
    def __init__(self,engine,source,record_dir,note):
        super().__init__(name='fall-worker');self.engine=engine;self.source=source;self.record_dir=record_dir
        self.note=note;self.stop=False;self.log_path=None
        if record_dir:
            record_dir.mkdir(parents=True,exist_ok=True)
            self.log_path=record_dir/f"events-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"

    def run(self):
        window_start=time.time();window_frames=0;was_candidate=False
        while not self.stop:
            try:frame=self.source.read()
            except Exception as exc:
                with LOCK:STATE['error']=f'读帧失败: {exc}'
                time.sleep(.3);continue
            if frame is None:
                with LOCK:
                    if (STATE['source'] or '').startswith('camera'):STATE['error']='摄像头未连接（插上后自动恢复）'
                time.sleep(.2);continue
            with LOCK:
                if STATE['error'] and '摄像头未连接' in STATE['error']:STATE['error']=None
            with LOCK:paused=STATE['paused']
            if not paused:
                try:result=self.engine.infer(frame)
                except Exception as exc:
                    with LOCK:STATE['error']=f'推理失败: {exc}'
                    result={'people':[],'state':'normal'}
            else:result={'people':[],'state':'normal'}
            annotated=draw(frame,result,self.note())
            ok,jpeg=cv2.imencode('.jpg',annotated,[int(cv2.IMWRITE_JPEG_QUALITY),80])
            window_frames+=1;now=time.time()
            with LOCK:
                STATE['result']=result;STATE['frames']+=1
                if ok:STATE['jpeg']=jpeg.tobytes()
                if now-window_start>=1.0:
                    STATE['fps']=window_frames/(now-window_start);window_frames=0;window_start=now
                candidate=result['state']=='fall_candidate'
                if candidate and not was_candidate:
                    event=dict(at=time.strftime('%H:%M:%S'),epoch=round(now,3),kind='fall_candidate',
                               people=[dict(box=[round(v,1) for v in p['box']],label=p.get('label'),posture=p.get('posture'),
                                            reason=p.get('reason'),duration=round(p.get('duration',0),2)) for p in result['people']],
                               scope='Persisted single-frame vote; not a confirmed fall')
                    STATE['events'].append(event)
                    if self.log_path is not None:
                        with self.log_path.open('a',encoding='utf-8') as handle:handle.write(json.dumps(event,ensure_ascii=False)+'\n')
                    shot=ROOT/'runs/face_camera'/f"fall-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
                    shot.parent.mkdir(parents=True,exist_ok=True);cv2.imwrite(str(shot),annotated)
                was_candidate=candidate
            if paused:time.sleep(.1)


def page_html():
    return PAGE


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def _json(self,payload,status=200):
        body=json.dumps(payload,ensure_ascii=False).encode('utf-8')
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def _body(self):
        length=int(self.headers.get('Content-Length') or 0)
        if not length:return {}
        try:return json.loads(self.rfile.read(length).decode('utf-8'))
        except (ValueError,UnicodeDecodeError):return {}
    def do_GET(self):
        path=urlparse(self.path).path
        if path=='/':return self._page()
        if path=='/stream':return self._stream()
        if path=='/api/status':
            with LOCK:
                result=STATE['result'] or {'people':[],'state':'normal'}
                payload=dict(source=STATE['source'],fps=round(STATE['fps'],1),frames=STATE['frames'],
                             paused=STATE['paused'],error=STATE['error'],events=len(STATE['events']),
                             state=result['state'],latched=bool(result.get('latched')),people=len(result['people']),ghosts=len(result.get('detector_only',[])),
                             candidates=sum(1 for p in result['people'] if p.get('candidate')),
                             uptime_s=round(time.time()-STATE['started'],1))
            return self._json(payload)
        if path=='/api/events':
            with LOCK:return self._json({'events':list(reversed(STATE['events']))[:50]})
        return self._json({'error':'not found'},404)
    def do_POST(self):
        path=urlparse(self.path).path;body=self._body()
        if path=='/api/pause':
            with LOCK:STATE['paused']=bool(body.get('paused'))
            return self._json({'paused':bool(body.get('paused'))})
        if path=='/api/clear':
            with LOCK:STATE['events'].clear()
            return self._json({'cleared':True})
        if path=='/api/clear_alert':
            # 手动解除：当前告警立即作废，但下次真的再跌倒仍会重新报
            dismissed=self.server.engine.dismiss()
            with LOCK:
                STATE['manual_clears']=STATE.get('manual_clears',0)+1
            return self._json({'cleared':True,'at':round(dismissed,3),
                               'note':'只解除当前告警，不改变判定逻辑'})
        if path=='/api/snapshot':
            with LOCK:jpeg=STATE['jpeg']
            if jpeg is None:return self._json({'error':'还没有画面'},409)
            out=ROOT/'runs/fall_camera'/f"snapshot-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
            out.parent.mkdir(parents=True,exist_ok=True);out.write_bytes(jpeg)
            return self._json({'saved':str(out)})
        return self._json({'error':'not found'},404)
    def _stream(self):
        self.send_response(200);self.send_header('Content-Type','multipart/x-mixed-replace; boundary=frame')
        self.send_header('Cache-Control','no-store');self.end_headers()
        try:
            while True:
                with LOCK:jpeg=STATE['jpeg']
                if jpeg is None:time.sleep(.05);continue
                self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '+str(len(jpeg)).encode()+b'\r\n\r\n')
                self.wfile.write(jpeg);self.wfile.write(b'\r\n')
                time.sleep(1/30)
        except (BrokenPipeError,ConnectionResetError,OSError):return
    def _page(self):
        body=PAGE.encode('utf-8')
        self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)


PAGE=r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>跌倒候选验证</title>
<style>
:root{color-scheme:dark}
body{margin:0;font-family:"Microsoft YaHei",system-ui,sans-serif;background:#0f1115;color:#e8eaed}
header{padding:14px 20px;border-bottom:1px solid #23262d;display:flex;gap:14px;align-items:center}
h1{font-size:17px;margin:0;font-weight:600}
.pill{font-size:12px;padding:3px 10px;border-radius:99px;background:#1c1f26;border:1px solid #2c3038;color:#9aa4b2}
.pill.ok{color:#7ee787;border-color:#2b4a33}.pill.alarm{color:#ff7b72;border-color:#5a2a2a;background:#2a1414}
main{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:18px;padding:18px}
@media(max-width:900px){main{grid-template-columns:1fr}}
.video{background:#000;border:1px solid #23262d;border-radius:10px;overflow:hidden;line-height:0}
.video img{width:100%;display:block}
.panel{background:#151820;border:1px solid #23262d;border-radius:10px;padding:16px}
.panel h2{font-size:14px;margin:0 0 12px;color:#9aa4b2;font-weight:600}
.stat{display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:13px;color:#9aa4b2}
.stat b{color:#e8eaed;font-size:15px}
.events{list-style:none;margin:0;padding:0;max-height:320px;overflow:auto}
.events li{border-bottom:1px solid #1e222a;padding:8px 0;font-size:13px;color:#c8ced8}
.events .t{color:#9aa4b2;font-size:12px}
button{border:1px solid #2c3038;background:#1c1f26;color:#e8eaed;border-radius:8px;padding:8px 12px;font-size:13px;cursor:pointer}
button.ack{border-color:#5a2a2a;background:#2a1414;color:#ff9c92;font-weight:600}
#msg{margin-top:10px;font-size:12px;color:#9aa4b2;min-height:16px;word-break:break-all}
</style></head><body>
<header><h1>跌倒候选验证台</h1><span class="pill" id="pill">连接中</span>
<span class="pill" id="fps">— FPS</span><span class="pill">仅候选 · 非确诊 · 无深度/标定</span></header>
<main>
 <div class="video"><img id="s" src="/stream"></div>
 <div>
  <div class="panel"><h2>当前状态</h2>
   <div class="stat">
    <div>画面人数 <b id="people">0</b></div>
    <div>疑似跌倒 <b id="cand">0</b></div>
    <div>累计事件 <b id="events">0</b></div>
    <div>帧数 <b id="frames">0</b></div>
   </div>
   <div style="margin-top:14px;display:flex;gap:8px;flex-wrap:wrap">
     <button id="pause">暂停</button><button id="snap">存快照</button><button id="clear">清空事件</button><button id="ack" class="ack">解除跌倒告警</button>
   </div>
   <div id="msg"></div>
  </div>
  <div class="panel" style="margin-top:18px"><h2>事件记录</h2>
   <ul class="events" id="list"><li style="color:#9aa4b2">暂无</li></ul>
  </div>
 </div>
</main>
<script>
const $=id=>document.getElementById(id);
async function tick(){
 try{
  const s=await (await fetch('/api/status')).json();
  $('fps').textContent=s.fps.toFixed(1)+' FPS';
  $('people').textContent=s.people;$('cand').textContent=s.candidates;
  $('events').textContent=s.events;$('frames').textContent=s.frames;
  const pill=$('pill');
  if(s.error){pill.textContent='异常';pill.className='pill alarm';$('msg').textContent=s.error;}
  else if(s.state==='fall_candidate'){pill.textContent='疑似跌倒';pill.className='pill alarm';}
  else{pill.textContent='正常';pill.className='pill ok';}
 }catch(e){$('pill').textContent='服务未响应';$('pill').className='pill alarm';}
}
async function loadEvents(){
 try{
  const j=await (await fetch('/api/events')).json();
  if(!j.events.length){$('list').innerHTML='<li style="color:#9aa4b2">暂无</li>';return;}
  $('list').innerHTML=j.events.map(e=>`<li><span class="t">${e.at}</span><br>${e.people.map(p=>(p.label||'person')+(p.posture?(' / '+p.posture):'')+(p.reason?(' / '+p.reason):'')).join('；')}</li>`).join('');
 }catch(e){}
}
$('pause').onclick=async()=>{const on=$('pause').textContent==='暂停';
 await fetch('/api/pause',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paused:on})});
 $('pause').textContent=on?'继续':'暂停';};
$('snap').onclick=async()=>{const j=await (await fetch('/api/snapshot',{method:'POST'})).json();
 $('msg').textContent=j.error?j.error:('已存 '+j.saved);};
$('clear').onclick=async()=>{await fetch('/api/clear',{method:'POST'});loadEvents();};
$('ack').onclick=async()=>{const j=await (await fetch('/api/clear_alert',{method:'POST'})).json();
 $('msg').textContent=j.error?j.error:'已解除当前告警（新的跌倒仍会重新报）';loadEvents();};
tick();loadEvents();setInterval(tick,800);setInterval(loadEvents,2000);
</script></body></html>"""


def _run_sequence(args,sequence,require_drop):
    engine=FallEngine('pose',None,None,'cpu',args.min_seconds,.35,require_drop=require_drop,
                      static_seconds=args.static_seconds,hold_seconds=args.hold_seconds,load_models=False)
    t0=1000.0;first=None;frames=0
    for index,(posture,box) in enumerate(sequence):
        now=t0+index*0.05
        people=[dict(box=box,posture=posture)]
        if engine._process(people,480.,now) and first is None:first=now-t0
        frames+=1
    return first,frames


def selftest(args):
    """Synthetic sequences: no camera, no models. Verifies the three reported failure modes."""
    standing=(260,100,340,400)   # w80 h300 -> 直立
    lying=(120,330,420,420)      # w300 h90 -> 横躺
    bend=(200,250,400,330)       # w200 h80 -> 扁但只出现 0.4 秒
    require_drop=not args.no_drop
    # (名称, 序列, 期望区间(相对事件发生的秒数), 事件发生在第几帧)
    cases=[
        ('一直站立 -> 不应报警',[('upright_candidate',standing)]*80,None,0),
        ('快速跌倒（下坠+横躺） -> 1.5 秒内',[('upright_candidate',standing)]*20+[('horizontal_candidate',lying)]*80,(0.2,1.5),20),
        ('进入画面时已倒地 -> 3~5 秒',[('horizontal_candidate',lying)]*120,(3.0,5.0),0),
        ('弯腰 0.4 秒后恢复 -> 不应报警',[('upright_candidate',standing)]*20+[('ambiguous',bend)]*8+[('upright_candidate',standing)]*80,None,20),
    ]
    ok=True
    print('合成序列自检：')
    for name,sequence,expect,onset in cases:
        first,_=_run_sequence(args,sequence,require_drop)
        relative=None if first is None else first-onset*0.05
        if expect is None:
            good=first is None;detail='无候选' if first is None else f'却在 {first:.1f}s 触发'
        else:
            good=relative is not None and expect[0]<=relative<=expect[1]
            detail=f'{relative:.2f}s' if relative is not None else '未触发'
        ok&=bool(good)
        print(f"  {'PASS' if good else 'FAIL'}  {name}: {detail}")

    # 告警是状态驱动的：一直躺着就保持；起身 / 离开画面 / 手动解除都会结束
    def drive(engine,plan):
        t0=1000.;active_ranges=[]
        for index,people_spec in enumerate(plan):
            now=t0+index*0.05
            # people_spec 为空表示画面里没人；否则是单个 (姿态, 框)
            people=[] if not people_spec else [dict(posture=people_spec[0],box=people_spec[1])]
            engine._process(people,480.,now)
            if engine.alert_active():active_ranges.append(round(now-t0,2))
        return active_ranges

    def make_engine():
        return FallEngine('pose',None,None,'cpu',args.min_seconds,.35,require_drop=require_drop,
                          static_seconds=args.static_seconds,hold_seconds=args.hold_seconds,
                          clear_seconds=args.clear_seconds,lost_seconds=args.lost_seconds,
                          load_models=False)

    # 1) 跌倒后一直躺着 -> 告警应一直存在
    plan=[('upright_candidate',standing)]*10+[('horizontal_candidate',lying)]*100
    ranges=drive(make_engine(),plan)
    last_at=ranges[-1] if ranges else -1
    good=len(ranges)>0 and last_at>=(len(plan)-1)*0.05-0.06
    ok&=bool(good)
    print(f"  {'PASS' if good else 'FAIL'}  跌倒后一直躺着: 告警持续到最后一帧 (最后 {last_at:.2f}s)")

    # 2) 跌倒后起身 -> 约 clear_seconds 后自动解除
    plan=[('upright_candidate',standing)]*10+[('horizontal_candidate',lying)]*40+[('upright_candidate',standing)]*80
    clear_at=2.0  # 起身发生在 index 50 = 2.5s
    ranges=drive(make_engine(),plan)
    after_gap=max((t for t in ranges if t>2.5+0.05*41),default=None) if ranges else None
    released=after_gap is None or after_gap<=2.5+args.clear_seconds+0.6
    ok&=bool(released)
    print(f"  {'PASS' if released else 'FAIL'}  起身后自动解除: 最后告警 {max(ranges) if ranges else -1:.2f}s（起身在 2.50s，宽限 {args.clear_seconds:.1f}s）")

    # 3) 人离开画面 -> 约 lost_seconds 后解除
    plan=[('upright_candidate',standing)]*10+[('horizontal_candidate',lying)]*40+[[] for _ in range(80)]
    ranges=drive(make_engine(),plan)
    left_at=2.5
    released=not ranges or max(ranges)<=left_at+args.lost_seconds+0.8
    ok&=bool(released)
    print(f"  {'PASS' if released else 'FAIL'}  离画面后自动解除: 最后告警 {max(ranges) if ranges else -1:.2f}s（离开在 2.50s，宽限 {args.lost_seconds:.1f}s）")

    # 4) 手动解除 -> 当前告警立即消失，但再次跌倒仍会重新报
    engine=make_engine()
    for index in range(60):
        now=1000.+index*0.05
        people=[dict(box=lying,posture='horizontal_candidate')] if index>=5 else [dict(box=standing,posture='upright_candidate')]
        engine._process(people,480.,now)
    before=engine._process([dict(box=lying,posture='horizontal_candidate')],480.,1000.+60*0.05)
    engine.dismiss(1000.+60*0.05)
    after=engine._process([dict(box=lying,posture='horizontal_candidate')],480.,1000.+61*0.05)
    good=bool(before) and not after
    ok&=good
    print(f"  {'PASS' if good else 'FAIL'}  手动解除: 解除前{'有' if before else '无'}告警，解除后{'有' if after else '无'}告警")
    return ok


def main():
    parser=argparse.ArgumentParser(description='Fall-candidate validation UI (webcam or video)')
    parser.add_argument('--source',default='0',help='摄像头索引，或图片/视频路径')
    parser.add_argument('--backend',choices=['detector','pose','both'],default='both')
    parser.add_argument('--det',type=Path,default=ROOT/'models/fall/gahyun_fall_yolov8n.pt')
    parser.add_argument('--pose',type=Path,default=ROOT/'models/yolov8/yolov8n-pose.pt')
    parser.add_argument('--device',default='0')
    parser.add_argument('--conf',type=float,default=.35)
    parser.add_argument('--min-seconds',type=float,default=.8,help='投票持续多久才算候选（秒）')
    parser.add_argument('--static-seconds',type=float,default=3.0,help='没有下坠时，横躺持续多久也算候选（秒）')
    parser.add_argument('--hold-seconds',type=float,default=1.0,help='告警最短显示时间（秒），只为压抖动')
    parser.add_argument('--clear-seconds',type=float,default=2.0,help='人起身后多久自动解除告警（秒）')
    parser.add_argument('--lost-seconds',type=float,default=3.0,help='人从画面消失后多久自动解除告警（秒）')
    parser.add_argument('--no-drop',action='store_true',help='完全不做下坠判据，横躺即候选（误报会很高）')
    parser.add_argument('--selftest',action='store_true',help='不连相机，用合成序列验证判定逻辑后退出')
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8013)
    parser.add_argument('--width',type=int,default=640)
    parser.add_argument('--height',type=int,default=480)
    parser.add_argument('--record',type=Path,default=ROOT/'runs/fall_camera')
    args=parser.parse_args()

    if args.selftest:sys.exit(0 if selftest(args) else 1)

    source=int(args.source) if args.source.isdigit() else args.source
    try:frames=FrameSource(source,args.width,args.height)
    except RuntimeError as exc:print(f'启动失败: {exc}');sys.exit(1)
    try:engine=FallEngine(args.backend,args.det,args.pose,args.device,args.min_seconds,args.conf,
                          require_drop=not args.no_drop,static_seconds=args.static_seconds,
                          hold_seconds=args.hold_seconds,clear_seconds=args.clear_seconds,
                          lost_seconds=args.lost_seconds)
    except Exception as exc:
        traceback.print_exc();print(f'模型加载失败: {exc}');sys.exit(1)
    with LOCK:STATE['source']=('camera:' if isinstance(source,int) else 'file:')+str(source)
    note=f"{args.backend} | candidate>={args.min_seconds}s | 非确诊"
    worker=Worker(engine,frames,args.record,lambda:note);worker.start()
    server=ThreadingHTTPServer((args.host,args.port),Handler)
    server.engine=engine
    print(f'跌倒候选验证台: http://{args.host}:{args.port}/  来源={source} 后端={args.backend}')
    print('按 Ctrl+C 退出')
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:worker.stop=True;server.shutdown();frames.release()


if __name__=='__main__':main()












