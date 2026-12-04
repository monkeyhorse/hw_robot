"""Loopback-only PC file experiment console; never controls Gazebo or opens a camera."""
import json,threading,uuid
from pathlib import Path
from fastapi import FastAPI,HTTPException,Request
from fastapi.responses import FileResponse,JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
from typing import Literal
from .session import ROOT,run_session,CAPABILITIES,verify_simulation_gate,write_report
from perception.visual_state import validate_scene

RUNS=ROOT/'runs/pc-vision'

class SessionRequest(BaseModel):
    upload_id:str=Field(pattern=r'^[0-9a-f]{32}$')
    profile:Literal['edge','enhanced']='edge'
    max_frames:int=Field(default=60,ge=1,le=1000)
    scene:dict=Field(default_factory=dict)

class FaceRequest(BaseModel):
    upload_id:str=Field(pattern=r'^[0-9a-f]{32}$')
    name:str=Field(default='',max_length=40)
    role:Literal['adult','elder','child']='adult'
    authorized:bool=False
    face_index:int|None=Field(default=None,ge=0,le=29)

class StateReferenceRequest(BaseModel):
    upload_id:str=Field(pattern=r'^[0-9a-f]{32}$')
    roi:dict
    label:Literal['open','closed','on','off']
    confirmed:bool=False

class StateNameRequest(BaseModel):
    name:str=Field(min_length=1,max_length=40)

def create_app(root=None):
    runs=Path(root or RUNS);runs.mkdir(parents=True,exist_ok=True);uploads=runs/'uploads';uploads.mkdir(exist_ok=True)
    lock=threading.Lock();jobs={};cancels={}
    for path in sorted(runs.glob('*/summary.json'),key=lambda p:p.stat().st_mtime):
        try:
            summary=json.loads(path.read_text(encoding='utf-8'));status=summary['status']
            if status not in ('COMPLETED','CANCELLED','FAILED','INTERRUPTED'):
                status='INTERRUPTED';summary.update(status=status,error='Previous PC process stopped; experiment was not completed');write_report(path.parent,summary)
            jobs[path.parent.name]={'id':path.parent.name,'status':status,'profile':summary['profile'],'error':summary.get('error')}
        except (OSError,ValueError,KeyError):continue
    app=FastAPI(title='PC real-input vision console')
    def uploaded(token):
        paths=list(uploads.glob(token+'.*'))
        if len(paths)!=1:raise HTTPException(404,'Upload not found')
        return paths[0]
    def idle():
        if any(j['status']=='RUNNING' for j in jobs.values()):raise HTTPException(409,'Wait for or cancel the current experiment')

    @app.middleware('http')
    async def local_only(request,call_next):
        host=request.headers.get('host','').split(':')[0]
        origin=request.headers.get('origin')
        if host not in ('127.0.0.1','localhost') or origin and origin not in ('http://127.0.0.1:8001','http://localhost:8001'):
            return JSONResponse({'detail':'PC console accepts loopback requests only'},status_code=403)
        response=await call_next(request);response.headers['Cache-Control']='no-store';return response

    @app.get('/')
    def index():return FileResponse(Path(__file__).with_name('web.html'))
    @app.get('/controls.js')
    def controls():return FileResponse(Path(__file__).with_name('controls.js'),media_type='text/javascript')

    @app.get('/api/state')
    def state():
        with lock:
            result=[]
            for job in jobs.values():
                path=runs/job['id']/'summary.json'
                try:summary=json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
                except (ValueError,OSError):summary=None
                result.append({**job,'summary':summary})
        return {'service':'homeguard-pc-vision','jobs':list(reversed(result)),'capabilities':CAPABILITIES,'camera_opened':False}

    @app.post('/api/upload')
    async def upload(request:Request,name:str):
        suffix=Path(name).suffix.lower()
        if suffix not in ('.jpg','.jpeg','.png','.bmp','.mp4','.avi','.mov','.mkv'):raise HTTPException(422,'Unsupported image/video type')
        token=uuid.uuid4().hex;path=uploads/(token+suffix);size=0
        try:
            with path.open('wb') as f:
                async for chunk in request.stream():
                    size+=len(chunk)
                    if size>64*1024*1024:raise HTTPException(413,'File limit is 64 MiB')
                    f.write(chunk)
            if size==0:raise HTTPException(422,'Empty upload')
        except Exception:
            path.unlink(missing_ok=True);raise
        return {'upload_id':token,'bytes':size}

    @app.post('/api/sessions')
    def start(body:SessionRequest):
        try:verify_simulation_gate()
        except (OSError,ValueError,RuntimeError) as exc:raise HTTPException(409,str(exc))
        with lock:
            idle()
            try:validate_scene(body.scene)
            except (ValueError,TypeError) as exc:raise HTTPException(422,str(exc))
            matches=list(uploads.glob(body.upload_id+'.*'))
            if len(matches)!=1:raise HTTPException(404,'Upload not found')
            job_id=uuid.uuid4().hex;job={'id':job_id,'status':'RUNNING','profile':body.profile};jobs[job_id]=job
            cancel=threading.Event();cancels[job_id]=cancel
            def worker():
                try:
                    summary=run_session(matches[0],runs/job_id,body.profile,max_frames=body.max_frames,cancel=cancel,scene=body.scene)
                    status=summary['status'];error=None
                except Exception as exc:status='FAILED';error=str(exc)
                with lock:job.update(status=status,error=error)
            threading.Thread(target=worker,daemon=True).start()
        return job

    @app.post('/api/faces/preview')
    def preview_faces(body:FaceRequest):
        from perception.face_identity import FaceEngine
        from perception.base import read_image
        with lock:
            idle()
            try:
                faces=FaceEngine().features(read_image(uploaded(body.upload_id)),embeddings=False)
                for face in faces:face.pop('embedding',None)
                return {'faces':faces,'scope':'Detection only; images may contain printed/screen faces, not verified live people'}
            except (ValueError,OSError,RuntimeError) as exc:raise HTTPException(422,str(exc))

    @app.get('/api/faces')
    def list_faces():
        from perception.face_identity import GALLERY
        if not GALLERY.exists():return {'members':[]}
        data=json.loads(GALLERY.read_text(encoding='utf-8'))
        return {'members':[{k:v for k,v in m.items() if k!='templates'}|{'template_count':len(m['templates'])} for m in data['members']]}

    @app.post('/api/faces/enroll')
    def enroll_face(body:FaceRequest):
        from perception.face_identity import FaceEngine
        with lock:
            idle()
            if not body.authorized:raise HTTPException(422,'Explicit photo-owner permission required')
            try:return FaceEngine().enroll(uploaded(body.upload_id),body.name,body.role,body.authorized,body.face_index)
            except (ValueError,OSError,RuntimeError) as exc:raise HTTPException(422,str(exc))

    @app.delete('/api/faces/{member_id}')
    def delete_face(member_id:str):
        from perception.face_identity import FaceEngine
        with lock:
            idle()
            try:FaceEngine().delete(member_id);return {'deleted':member_id}
            except ValueError as exc:raise HTTPException(404,str(exc))

    @app.post('/api/states/calibrate')
    def calibrate_state(body:StateReferenceRequest):
        from perception.visual_state import VisualStateEngine
        with lock:
            idle()
            if not body.confirmed:raise HTTPException(422,'Confirm the actual visible state before calibration')
            try:return VisualStateEngine().calibrate(uploaded(body.upload_id),body.roi,body.label,body.confirmed)
            except (ValueError,OSError,RuntimeError) as exc:raise HTTPException(422,str(exc))

    @app.get('/api/states/references')
    def state_references():
        from perception.visual_state import STATE_GALLERY
        data=json.loads(STATE_GALLERY.read_text(encoding='utf-8')) if STATE_GALLERY.exists() else {'samples':[]}
        return {'samples':[{k:v for k,v in row.items() if k!='feature'} for row in data['samples']]}

    @app.post('/api/states/references/clear')
    def clear_references(body:StateNameRequest):
        from perception.visual_state import STATE_GALLERY
        with lock:
            idle()
            if not STATE_GALLERY.exists():return {'deleted':0}
            data=json.loads(STATE_GALLERY.read_text(encoding='utf-8'));before=len(data['samples']);data['samples']=[r for r in data['samples'] if r['name']!=body.name]
            from .session import atomic_json
            atomic_json(STATE_GALLERY,data);return {'deleted':before-len(data['samples'])}

    @app.post('/api/sessions/{job_id}/cancel')
    def cancel(job_id:str):
        with lock:
            if job_id not in jobs or jobs[job_id]['status']!='RUNNING':raise HTTPException(409,'No matching active experiment')
            cancels[job_id].set()
        return {'status':'CANCELLING'}

    app.mount('/artifacts',StaticFiles(directory=runs),name='artifacts')
    return app
