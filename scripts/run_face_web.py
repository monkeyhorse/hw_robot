"""Local web UI for USB-camera face enrollment and live recognition.

One process, no extra dependencies beyond what .venv-train already has (OpenCV, Pillow).
Opens the camera only when started with an explicit --source; serves on 127.0.0.1 only.

  python scripts/run_face_web.py --source 0 --port 8010

Scope: local cosine template match on YuNet + SFace. A match is a candidate identity, never an
authorization decision. Liveness is not part of this page (see docs/face_camera_usage.md 4.5).
"""
import argparse,json,threading,time,traceback
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,urlparse
import cv2,sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
from perception.face_identity import FaceEngine
from face_overlay import FrameSource,best_face,draw_results

STATE={'jpeg':None,'frame':None,'result':None,'faces':0,'matched':0,'fps':0.,'frames':0,
       'paused':False,'error':None,'source':None,'started':time.time()}
LOCK=threading.Lock()
ENGINE_LOCK=threading.Lock()


class Worker(threading.Thread):
    daemon=True
    def __init__(self,engine,source):
        super().__init__(name='face-worker');self.engine=engine;self.source=source;self.stop=False
    def run(self):
        window_start=time.time();window_frames=0
        while not self.stop:
            try:frame=self.source.read()
            except Exception as exc:
                with LOCK:STATE['error']=f'读帧失败: {exc}'
                time.sleep(.5);continue
            if frame is None:
                with LOCK:
                    if (STATE['source'] or '').startswith('camera'):STATE['error']='摄像头未连接（插上后自动恢复）'
                time.sleep(.2);continue
            with LOCK:
                if STATE['error'] and '摄像头未连接' in STATE['error']:STATE['error']=None
            with LOCK:paused=STATE['paused']
            result={'faces':[],'registered_members':0}
            if not paused:
                with ENGINE_LOCK:
                    try:result=self.engine.infer(frame)
                    except Exception as exc:
                        with LOCK:STATE['error']=f'识别失败: {exc}'
                        result={'faces':[],'registered_members':0}
            annotated=draw_results(frame,result,f"{STATE['fps']:.1f} FPS | members {result.get('registered_members',0)}")
            ok,encoded=cv2.imencode('.jpg',annotated,[int(cv2.IMWRITE_JPEG_QUALITY),80])
            window_frames+=1;now=time.time()
            with LOCK:
                STATE['frame']=frame;STATE['result']=result
                STATE['faces']=len(result.get('faces',[]))
                STATE['matched']=sum(1 for f in result.get('faces',[]) if f['identity']=='member_candidate')
                STATE['frames']+=1
                if ok:STATE['jpeg']=encoded.tobytes()
                if now-window_start>=1.0:
                    STATE['fps']=window_frames/(now-window_start);window_frames=0;window_start=now
            if paused:time.sleep(.1)


class Handler(BaseHTTPRequestHandler):
    server_version='homeguard-face-ui'
    def log_message(self,fmt,*args):pass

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
                payload={k:STATE[k] for k in ('faces','matched','fps','frames','paused','error','source')}
                payload['uptime_s']=round(time.time()-STATE['started'],1)
                payload['members']=len(self.server.engine.gallery()['members'])
            return self._json(payload)
        if path=='/api/members':
            members=[{k:m[k] for k in ('id','name','role')}|{'templates':len(m['templates'])}
                     for m in self.server.engine.gallery()['members']]
            return self._json({'members':members,'limit':30})
        return self._json({'error':'not found'},404)

    def do_POST(self):
        path=urlparse(self.path).path;body=self._body()
        if path=='/api/enroll':return self._enroll(body)
        if path=='/api/pause':
            with LOCK:STATE['paused']=bool(body.get('paused'))
            return self._json({'paused':bool(body.get('paused'))})
        if path=='/api/snapshot':
            with LOCK:jpeg=STATE['jpeg']
            if jpeg is None:return self._json({'error':'还没有画面'},409)
            out=ROOT/'runs/face_camera'/f"snapshot-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
            out.parent.mkdir(parents=True,exist_ok=True);out.write_bytes(jpeg)
            return self._json({'saved':str(out)})
        return self._json({'error':'not found'},404)

    def do_DELETE(self):
        query=parse_qs(urlparse(self.path).query)
        if urlparse(self.path).path!='/api/members':return self._json({'error':'not found'},404)
        member_id=(query.get('id') or [''])[0]
        try:
            with ENGINE_LOCK:self.server.engine.delete(member_id)
            return self._json({'deleted':member_id})
        except Exception as exc:
            return self._json({'error':str(exc)},400)

    def _enroll(self,body):
        name=str(body.get('name') or '').strip();role=str(body.get('role') or '')
        if not body.get('consent'):return self._json({'error':'必须确认已获得本人同意'},400)
        if not name or role not in ('adult','elder','child'):return self._json({'error':'需要名字，角色为 adult/elder/child'},400)
        deadline=time.time()+4.0;chosen=None
        while time.time()<deadline and chosen is None:
            with LOCK:frame=None if STATE['frame'] is None else STATE['frame'].copy()
            if frame is not None:
                with ENGINE_LOCK:
                    try:fresh=self.server.engine.features(frame)
                    except Exception:fresh=[]
                pick=best_face(fresh)
                if pick is not None:chosen=(frame,pick,fresh)
            if chosen is None:time.sleep(.15)
        if chosen is None:
            return self._json({'error':'画面里没有合格人脸：脸要正对镜头、短边≥60像素、不逆光不模糊'},409)
        frame,pick,fresh=chosen
        index=next(i for i,f in enumerate(fresh) if f is pick)
        out=ROOT/'runs/face_camera'/f"enroll-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
        out.parent.mkdir(parents=True,exist_ok=True);cv2.imwrite(str(out),frame)
        try:
            with ENGINE_LOCK:
                result=self.server.engine.enroll(out,name,role,authorized=True,face_index=index)
        except Exception as exc:
            return self._json({'error':str(exc)},400)
        return self._json({'member':result,'evidence':str(out),
                           'note':'本地模板登记；结果为身份候选，不构成门禁授权'})

    def _stream(self):
        self.send_response(200)
        self.send_header('Content-Type','multipart/x-mixed-replace; boundary=frame')
        self.send_header('Cache-Control','no-store')
        self.end_headers()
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
<title>人脸登记与实时识别</title>
<style>
:root{color-scheme:dark}
body{margin:0;font-family:"Microsoft YaHei",system-ui,sans-serif;background:#0f1115;color:#e8eaed}
header{padding:14px 20px;border-bottom:1px solid #23262d;display:flex;align-items:center;gap:16px}
h1{font-size:17px;margin:0;font-weight:600}
.pill{font-size:12px;padding:3px 10px;border-radius:99px;background:#1c1f26;border:1px solid #2c3038;color:#9aa4b2}
.pill.ok{color:#7ee787;border-color:#2b4a33}
.pill.warn{color:#f0b429;border-color:#4a3d1e}
main{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:18px;padding:18px}
@media(max-width:900px){main{grid-template-columns:1fr}}
.video{background:#000;border:1px solid #23262d;border-radius:10px;overflow:hidden;line-height:0}
.video img{width:100%;display:block}
.panel{background:#151820;border:1px solid #23262d;border-radius:10px;padding:16px}
.panel h2{font-size:14px;margin:0 0 12px;color:#9aa4b2;font-weight:600;letter-spacing:.04em}
label{display:block;font-size:13px;color:#9aa4b2;margin:10px 0 4px}
input,select{width:100%;box-sizing:border-box;background:#0f1115;border:1px solid #2c3038;color:#e8eaed;border-radius:7px;padding:8px 10px;font-size:14px}
.row{display:flex;gap:8px;align-items:center;margin-top:12px;font-size:13px;color:#9aa4b2}
button{border:1px solid #2c3038;background:#1c1f26;color:#e8eaed;border-radius:8px;padding:9px 14px;font-size:14px;cursor:pointer}
button.primary{background:#2f6feb;border-color:#2f6feb;font-weight:600}
button:disabled{opacity:.45;cursor:not-allowed}
button.danger{color:#ff7b72;border-color:#4a2b2b}
.members{list-style:none;margin:0;padding:0}
.members li{display:flex;justify-content:space-between;align-items:center;padding:9px 0;border-bottom:1px solid #1e222a;font-size:14px}
.tag{font-size:11px;color:#9aa4b2;margin-left:8px}
#msg{margin-top:12px;font-size:13px;min-height:18px;color:#9aa4b2;word-break:break-all}
#msg.err{color:#ff7b72}#msg.ok{color:#7ee787}
.stat{display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:13px;color:#9aa4b2;margin-top:14px}
.stat b{color:#e8eaed;font-weight:600}
</style></head><body>
<header><h1>人脸登记与实时识别</h1>
<span class="pill" id="pill">连接中</span><span class="pill" id="fps">— FPS</span>
<span class="pill">结果仅为身份候选 · 非门禁结论</span></header>
<main>
 <div class="video"><img id="stream" src="/stream" alt="camera"></div>
 <div>
  <div class="panel"><h2>登记新成员</h2>
   <label>名字</label><input id="name" maxlength="40" placeholder="例如：户主">
   <label>照护角色（人工选择，不从外观推断）</label>
   <select id="role"><option value="adult">成人 adult</option><option value="elder">老人 elder</option><option value="child">儿童 child</option></select>
   <div class="row"><input type="checkbox" id="consent" style="width:auto"><label for="consent" style="margin:0">已获得本人同意</label></div>
   <div style="margin-top:14px"><button class="primary" id="enroll" disabled>录入当前画面</button></div>
   <div id="msg"></div>
  </div>
  <div class="panel" style="margin-top:18px"><h2>已登记</h2>
   <ul class="members" id="members"><li>加载中…</li></ul>
   <div class="stat"><div>画面人脸 <b id="faceCount">0</b></div><div>当前匹配 <b id="matchCount">0</b></div>
    <div>帧数 <b id="frameCount">0</b></div><div>运行 <b id="uptime">0s</b></div></div>
   <div style="margin-top:14px;display:flex;gap:8px"><button id="pause">暂停识别</button><button id="snap">存快照</button></div>
  </div>
 </div>
</main>
<script>
const $=id=>document.getElementById(id);
const msg=(t,cls)=>{$('msg').textContent=t;$('msg').className=cls||'';};
function refreshEnroll(){ $('enroll').disabled = !($('name').value.trim() && $('consent').checked); }
$('name').oninput=refreshEnroll; $('consent').onchange=refreshEnroll;
$('enroll').onclick=async()=>{
  $('enroll').disabled=true; msg('录入中…');
  try{
    const r=await fetch('/api/enroll',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name:$('name').value.trim(),role:$('role').value,consent:$('consent').checked})});
    const j=await r.json();
    if(j.error){msg(j.error,'err');}else{msg(`已登记 ${j.member.name}（模板 ${j.member.template_count}）`,'ok');$('name').value='';}
  }catch(e){msg('请求失败: '+e,'err');}
  refreshEnroll(); loadMembers();
};
async function loadMembers(){
  try{
    const j=await (await fetch('/api/members')).json();
    const ul=$('members');
    if(!j.members.length){ul.innerHTML='<li style="color:#9aa4b2">还没有登记成员</li>';return;}
    ul.innerHTML=j.members.map(m=>`<li><span>${m.name}<span class="tag">${m.role} · ${m.templates} 模板</span></span>
      <button class="danger" data-id="${m.id}">删除</button></li>`).join('');
    ul.querySelectorAll('button[data-id]').forEach(b=>b.onclick=async()=>{
      if(!confirm('删除该成员的模板？'))return;
      await fetch('/api/members?id='+encodeURIComponent(b.dataset.id),{method:'DELETE'}); loadMembers();
    });
  }catch(e){}
}
$('pause').onclick=async()=>{
  const paused=$('pause').textContent.startsWith('暂停');
  await fetch('/api/pause',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paused})});
  $('pause').textContent=paused?'继续识别':'暂停识别';
};
$('snap').onclick=async()=>{const j=await (await fetch('/api/snapshot',{method:'POST'})).json();
  msg(j.error?j.error:('快照已存: '+j.saved), j.error?'err':'ok');};
async function tick(){
  try{
    const s=await (await fetch('/api/status')).json();
    $('fps').textContent=(s.fps||0).toFixed(1)+' FPS';
    const pill=$('pill');
    if(s.error){pill.textContent='异常';pill.className='pill warn';msg(s.error,'err');}
    else{pill.textContent=(s.source||'').startsWith('camera')?'摄像头已连接':'图像源已连接';pill.className='pill ok';}
    $('faceCount').textContent=s.faces;$('matchCount').textContent=s.matched;
    $('frameCount').textContent=s.frames;$('uptime').textContent=s.uptime_s+'s';
  }catch(e){$('pill').textContent='服务未响应';$('pill').className='pill warn';}
}
loadMembers();tick();setInterval(tick,1000);
</script></body></html>"""


def main():
    parser=argparse.ArgumentParser(description='Local web UI for face enrollment and live recognition')
    parser.add_argument('--source',default='0',help='摄像头索引，或本地图片/视频路径')
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8010)
    parser.add_argument('--width',type=int,default=640)
    parser.add_argument('--height',type=int,default=480)
    parser.add_argument('--gallery',type=Path,default=None)
    args=parser.parse_args()

    source=int(args.source) if args.source.isdigit() else args.source
    try:frames=FrameSource(source,args.width,args.height)
    except RuntimeError as exc:
        print(f'启动失败: {exc}');print('提示: 先用 python scripts/run_face_camera.py --list 检查摄像头/文件');sys.exit(1)
    with LOCK:STATE['source']='camera:'+str(source) if isinstance(source,int) else 'file:'+str(source)
    engine=FaceEngine(args.gallery)
    worker=Worker(engine,frames);worker.start()
    server=ThreadingHTTPServer((args.host,args.port),Handler)
    server.engine=engine
    print(f'人脸识别 UI: http://{args.host}:{args.port}/  (来源 {source}, 登记库 {engine.gallery_path})')
    print('按 Ctrl+C 退出')
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        worker.stop=True;server.shutdown();frames.release()


if __name__=='__main__':
    try:main()
    except Exception:
        traceback.print_exc();sys.exit(1)










