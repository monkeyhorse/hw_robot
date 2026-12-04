"""Local web UI for window/door state detection, with a runtime model switcher.

Three models can be selected from the page without restarting the process:
  window      2-class 窗-关 / 窗-开   (models/window_2class)
  door        2-class 门-关 / 门-开   (models/door_2class)
  window_door 4-class 门窗合并         (models/window_door_4class)

Models that are not on disk show up as unavailable instead of failing the page.
A detection is evidence, not proof: see docs/window_door_training.md for what these models
were trained on and how they were measured.

  python scripts/run_window_web.py --source 0 --port 8017 --model window_door
"""
import argparse,json,threading,time,traceback
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import cv2,numpy as np,sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
from face_overlay import FrameSource,font

# 类别名后缀决定中文标签与"是否开态"，新增模型只需在这里登记
MODELS={
    'window':dict(title='窗户专用（2 类）',path=ROOT/'models/window_2class/window_yolov8n_best.pt'),
    'door':dict(title='门专用（2 类）',path=ROOT/'models/door_2class/door_yolov8n_best.pt'),
    'window_door':dict(title='门窗合并（4 类）',path=ROOT/'models/window_door_4class/yolov8n_4class_best.pt'),
}
COLOUR_OPEN=(60,60,230);COLOUR_CLOSED=(90,200,90)
STATE={'jpeg':None,'fps':0.,'frames':0,'paused':False,'error':None,'source':None,
       'started':time.time(),'conf':0.35,'imgsz':512,'counts':{},
       'model':'window_door','pending':None,'classes':[]}
LOCK=threading.Lock()


def describe(name):
    """'window_open' -> ('窗-开', True); unknown names fall back to the raw class name."""
    if name.startswith('window'):kind='窗'
    elif name.startswith('door'):kind='门'
    else:return name,False
    is_open=name.endswith('_open')
    return f"{kind}-{'开' if is_open else '关'}",is_open


def _label(frame,text,xy,colour,size=20):
    from PIL import Image,ImageDraw
    image=Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB))
    ImageDraw.Draw(image).text(xy,text,font=font(size),fill=(colour[2],colour[1],colour[0]))  # BGR->RGB
    return cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2BGR)


def draw(frame,detections,note):
    annotated=frame.copy()
    for det in detections:
        x1,y1,x2,y2=(int(round(v)) for v in det['box'])
        text,is_open=describe(det['name'])
        colour=COLOUR_OPEN if is_open else COLOUR_CLOSED
        cv2.rectangle(annotated,(x1,y1),(x2,y2),colour,3 if is_open else 2)
        annotated=_label(annotated,f"{text} {det['conf']:.2f}",(x1+4,max(0,y1-26)),colour)
    if any(describe(d['name'])[1] for d in detections):
        cv2.rectangle(annotated,(0,0),(annotated.shape[1]-1,annotated.shape[0]-1),COLOUR_OPEN,8)
    annotated=_label(annotated,note,(8,6),(240,240,240),18)
    return annotated


class Worker(threading.Thread):
    """Holds one YOLO model at a time; swaps when a /api/model request arrives."""

    daemon=True
    def __init__(self,source,initial,device):
        super().__init__(name='window-worker');self.source=source;self.device=device;self.stop=False
        self.model=None;self.name=None;self.load(initial)

    def load(self,name):
        from ultralytics import YOLO
        self.model=YOLO(str(MODELS[name]['path']))
        self.name=name
        with LOCK:
            STATE['model']=name
            STATE['classes']=[self.model.names[i] for i in sorted(self.model.names)]

    def run(self):
        window_start=time.time();window_frames=0
        while not self.stop:
            with LOCK:pending=STATE['pending']
            if pending and pending!=self.name:
                try:self.load(pending)
                except Exception as exc:
                    with LOCK:STATE['error']=f'切换模型失败: {exc}'
                with LOCK:STATE['pending']=None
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
            with LOCK:paused=STATE['paused'];conf=STATE['conf'];imgsz=STATE['imgsz']
            detections=[]
            if not paused:
                try:
                    result=self.model.predict(frame,conf=conf,imgsz=imgsz,iou=.5,agnostic_nms=True,
                                              verbose=False,device=self.device)[0]
                    for box,cls,score in zip(result.boxes.xyxy.tolist(),result.boxes.cls.tolist(),result.boxes.conf.tolist()):
                        detections.append(dict(box=box,name=self.model.names[int(cls)],conf=float(score)))
                except Exception as exc:
                    with LOCK:STATE['error']=f'推理失败: {exc}'
            counts={}
            for det in detections:counts[det['name']]=counts.get(det['name'],0)+1
            note=f"{STATE['fps']:.1f} FPS | conf>={conf:.2f} | model={self.name}"
            annotated=draw(frame,detections,note)
            ok,jpeg=cv2.imencode('.jpg',annotated,[int(cv2.IMWRITE_JPEG_QUALITY),82])
            window_frames+=1;now=time.time()
            with LOCK:
                STATE['counts']=counts;STATE['frames']+=1
                if ok:STATE['jpeg']=jpeg.tobytes()
                if now-window_start>=1.0:
                    STATE['fps']=window_frames/(now-window_start);window_frames=0;window_start=now
            if paused:time.sleep(.1)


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
        if path=='/api/models':
            with LOCK:current=STATE['model'];pending=STATE['pending']
            return self._json({'models':[dict(key=k,title=v['title'],available=Path(v['path']).exists(),
                                              current=(k==current)) for k,v in MODELS.items()],
                               'current':current,'pending':pending})
        if path=='/api/status':
            with LOCK:
                counts=dict(STATE['counts'])
                open_count=sum(v for k,v in counts.items() if describe(k)[1])
                payload=dict(source=STATE['source'],fps=round(STATE['fps'],1),frames=STATE['frames'],
                             paused=STATE['paused'],error=STATE['error'],conf=STATE['conf'],
                             imgsz=STATE['imgsz'],counts=counts,classes=list(STATE['classes']),
                             model=STATE['model'],pending=STATE['pending'],
                             open_count=open_count,total=sum(counts.values()),
                             uptime_s=round(time.time()-STATE['started'],1))
            return self._json(payload)
        return self._json({'error':'not found'},404)
    def do_POST(self):
        path=urlparse(self.path).path;body=self._body()
        if path=='/api/model':
            name=str(body.get('name') or '')
            if name not in MODELS:return self._json({'error':f'未知模型 {name}'},400)
            if not Path(MODELS[name]['path']).exists():
                return self._json({'error':f'{name} 的权重不存在，先训练这个模型'},409)
            with LOCK:STATE['pending']=name;STATE['counts']={}
            return self._json({'pending':name,'note':'下一帧生效'})
        if path=='/api/pause':
            with LOCK:STATE['paused']=bool(body.get('paused'))
            return self._json({'paused':STATE['paused']})
        if path=='/api/conf':
            value=max(.05,min(.95,float(body.get('conf') or .35)))
            with LOCK:STATE['conf']=value
            return self._json({'conf':value})
        if path=='/api/snapshot':
            with LOCK:jpeg=STATE['jpeg']
            if jpeg is None:return self._json({'error':'还没有画面'},409)
            out=ROOT/'runs/window_camera'/f"snapshot-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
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


PAGE=r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>窗户 / 门 状态识别</title><style>
:root{color-scheme:dark}
body{margin:0;font-family:"Microsoft YaHei",system-ui,sans-serif;background:#0f1115;color:#e8eaed}
header{padding:14px 20px;border-bottom:1px solid #23262d;display:flex;gap:14px;align-items:center;flex-wrap:wrap}
h1{font-size:17px;margin:0;font-weight:600}
.pill{font-size:12px;padding:3px 10px;border-radius:99px;background:#1c1f26;border:1px solid #2c3038;color:#9aa4b2}
.pill.ok{color:#7ee787;border-color:#2b4a33}.pill.alarm{color:#ff7b72;border-color:#5a2a2a;background:#2a1414}
main{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:18px;padding:18px}
@media(max-width:900px){main{grid-template-columns:1fr}}
.video{background:#000;border:1px solid #23262d;border-radius:10px;overflow:hidden;line-height:0}
.video img{width:100%;display:block}
.panel{background:#151820;border:1px solid #23262d;border-radius:10px;padding:16px}
.panel h2{font-size:14px;margin:0 0 12px;color:#9aa4b2;font-weight:600}
select{width:100%;box-sizing:border-box;background:#0f1115;border:1px solid #2c3038;color:#e8eaed;border-radius:7px;padding:8px 10px;font-size:14px}
.stat{display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:13px;color:#9aa4b2;margin-top:12px}
.stat b{color:#e8eaed;font-size:15px}
.verdict{margin-top:12px;font-size:15px;font-weight:600}
.verdict.alert{color:#ff7b72}.verdict.normal{color:#7ee787}
button{border:1px solid #2c3038;background:#1c1f26;color:#e8eaed;border-radius:8px;padding:8px 12px;font-size:13px;cursor:pointer}
input[type=range]{width:100%}
#msg{margin-top:10px;font-size:12px;color:#9aa4b2;min-height:16px;word-break:break-all}
</style></head><body>
<header><h1>窗户 / 门 状态识别</h1><span class="pill" id="pill">连接中</span>
<span class="pill" id="fps">— FPS</span><span class="pill" id="modelPill">模型 —</span></header>
<main>
 <div class="video"><img id="s" src="/stream"></div>
 <div>
  <div class="panel"><h2>选择模型</h2>
   <select id="model"></select>
   <div class="stat"><div>目标总数 <b id="c_all">0</b></div><div>开态数量 <b id="c_open">0</b></div>
    <div>帧数 <b id="c_f">0</b></div><div>运行 <b id="c_up">0s</b></div></div>
   <div class="verdict" id="verdict">—</div>
   <div id="counts" class="stat"></div>
   <div style="margin-top:14px"><label style="font-size:13px;color:#9aa4b2">置信度阈值 <b id="cv">0.35</b></label>
     <input type="range" id="conf" min="0.05" max="0.95" step="0.05" value="0.35"></div>
   <div style="margin-top:12px;display:flex;gap:8px"><button id="pause">暂停</button><button id="snap">存快照</button></div>
   <div id="msg"></div>
  </div>
 </div>
</main>
<script>
const $=id=>document.getElementById(id);
let modelsLoaded=false;
async function loadModels(){
  try{
    const j=await (await fetch('/api/models')).json();
    const sel=$('model');sel.innerHTML='';
    for(const m of j.models){
      const o=document.createElement('option');
      o.value=m.key;o.textContent=m.title+(m.available?'':'（未训练）');
      o.disabled=!m.available;o.selected=(m.key===j.current);
      sel.appendChild(o);
    }
    modelsLoaded=true;
  }catch(e){}
}
$('model').onchange=async()=>{
  const name=$('model').value;
  const r=await fetch('/api/model',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});
  const j=await r.json();
  $('msg').textContent=j.error?j.error:('已切换为 '+name+'，下一帧生效');
};
$('conf').oninput=()=>{ $('cv').textContent=(+$('conf').value).toFixed(2); };
$('conf').onchange=async()=>{ const v=+$('conf').value;
  const j=await (await fetch('/api/conf',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conf:v})})).json();
  $('msg').textContent='阈值已设为 '+j.conf; };
$('pause').onclick=async()=>{const on=$('pause').textContent==='暂停';
 await fetch('/api/pause',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paused:on})});
 $('pause').textContent=on?'继续':'暂停';};
$('snap').onclick=async()=>{const j=await (await fetch('/api/snapshot',{method:'POST'})).json();
 $('msg').textContent=j.error?j.error:('已存 '+j.saved);};
function renderCounts(counts){
  const box=$('counts');box.innerHTML='';
  const keys=Object.keys(counts);
  if(!keys.length)return;
  for(const k of keys){
    const d=document.createElement('div');
    d.innerHTML=k+' <b>'+(counts[k]||0)+'</b>';
    box.appendChild(d);
  }
}
async function tick(){
 try{
  const s=await (await fetch('/api/status')).json();
  $('fps').textContent=(s.fps||0).toFixed(1)+' FPS';
  const pill=$('pill');
  if(s.error){pill.textContent='异常';pill.className='pill alarm';$('msg').textContent=s.error;}
  else{pill.textContent=(s.source||'').startsWith('camera')?'摄像头已连接':'图像源已连接';pill.className='pill ok';}
  $('modelPill').textContent='模型 '+(s.model||'-')+(s.pending?(' → '+s.pending):'');
  if(!modelsLoaded)loadModels();
  if(document.activeElement!==$('model')&&s.model)$('model').value=s.model;
  $('c_all').textContent=s.total;$('c_open').textContent=s.open_count;
  $('c_f').textContent=s.frames;$('c_up').textContent=s.uptime_s+'s';
  renderCounts(s.counts);
  if(document.activeElement!==$('conf')){$('conf').value=s.conf;$('cv').textContent=s.conf.toFixed(2);}
  const v=$('verdict');
  if(s.total===0){v.textContent='未检出窗户/门';v.className='verdict';}
  else if(s.open_count>0){v.textContent='发现开着的窗/门 '+s.open_count+' 处';v.className='verdict alert';}
  else{v.textContent='检出的门窗均为关闭状态';v.className='verdict normal';}
 }catch(e){$('pill').textContent='服务未响应';$('pill').className='alert';}
}
loadModels();tick();setInterval(tick,700);
</script></body></html>"""


def main():
    parser=argparse.ArgumentParser(description='Window/door state detection UI with model switcher')
    parser.add_argument('--source',default='0',help='摄像头索引，或图片/视频路径')
    parser.add_argument('--model',default='window_door',choices=sorted(MODELS),help='启动时用哪个模型')
    parser.add_argument('--device',default='0')
    parser.add_argument('--conf',type=float,default=.35)
    parser.add_argument('--imgsz',type=int,default=512)
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8017)
    parser.add_argument('--width',type=int,default=640)
    parser.add_argument('--height',type=int,default=480)
    args=parser.parse_args()

    source=int(args.source) if args.source.isdigit() else args.source
    try:frames=FrameSource(source,args.width,args.height)
    except RuntimeError as exc:print(f'启动失败: {exc}');sys.exit(1)
    if not Path(MODELS[args.model]['path']).exists():
        print(f"找不到 {args.model} 的权重: {MODELS[args.model]['path']}");sys.exit(1)
    with LOCK:
        STATE['source']=('camera:' if isinstance(source,int) else 'file:')+str(source)
        STATE['conf']=args.conf;STATE['imgsz']=args.imgsz
    try:worker=Worker(frames,args.model,args.device)
    except Exception as exc:
        traceback.print_exc();print(f'模型加载失败: {exc}');sys.exit(1)
    worker.start()
    server=ThreadingHTTPServer((args.host,args.port),Handler)
    print(f'窗户/门状态识别: http://{args.host}:{args.port}/  来源={source} 初始模型={args.model}')
    print('可用模型:', ', '.join(k+('' if Path(v['path']).exists() else '(未训练)') for k,v in MODELS.items()))
    print('按 Ctrl+C 退出')
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        worker.stop=True;server.shutdown();frames.release()


if __name__=='__main__':main()
