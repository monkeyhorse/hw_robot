"""Local operator API and persistent task history. No ROS dependencies."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import threading
import time
import uuid

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Literal
from simulation.presets import DEFAULT_PRESET,DEFAULT_POLICY,validate_preset,validate_policy

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {'COMPLETED', 'CANCELLED', 'FAILED', 'HALTED'}


class ControlError(Exception):
    pass


class Manager:
    def __init__(self, root: Path = ROOT):
        self.root = root.resolve()
        self.runs = self.root/'runs/operator'
        self.runs.mkdir(parents=True, exist_ok=True)
        self.db_path = self.runs/'history.sqlite'
        self.lock = threading.RLock()
        self.world = None
        self.world_log = None
        self.process = None
        self.active_id = None
        self.initialized = False
        self.world_ready = False
        self.world_generation = 0
        self.preset = dict(DEFAULT_PRESET)
        saved=self.runs/'preset.json'
        if saved.exists():
            try:self.preset=validate_preset(json.loads(saved.read_text(encoding='utf-8')))
            except (ValueError,OSError):pass
        self.preset_revision=0
        self.preset_generation=None
        self.preset_status='PENDING'
        self.preset_updated_at=None
        self.scenarios = json.loads((self.root/'simulation/scenarios.json').read_text(encoding='utf-8'))
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS tasks
              (id TEXT PRIMARY KEY, scenario TEXT, status TEXT, started REAL, ended REAL, error TEXT);
              CREATE TABLE IF NOT EXISTS events
              (id TEXT PRIMARY KEY, task_id TEXT, payload TEXT, acknowledged_at REAL);''')
            db.execute('CREATE TABLE IF NOT EXISTS preset_library (name TEXT PRIMARY KEY, payload TEXT, updated_at REAL)')
            # A restarted service must never claim a lost worker is still controlled.
            db.execute("UPDATE tasks SET status='FAILED', ended=?, error='Operator service restarted; inspect robot state' WHERE ended IS NULL", (time.time(),))

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _progress(self, task_id):
        path = self.runs/task_id/'progress.json'
        try: return json.loads(path.read_text(encoding='utf-8'))
        except (FileNotFoundError, json.JSONDecodeError): return {}

    def world_status(self):
        if self.world is None: return {'state': 'STOPPED'}
        code = self.world.poll()
        if code is not None: return {'state': 'FAILED', 'exit_code': code}
        path = self.runs/'world.log'
        text = path.read_text(encoding='utf-8', errors='replace') if path.exists() else ''
        if any('gzserver' in line and ('process has died' in line or 'Assertion' in line) for line in text.splitlines()):
            self.world_ready=False
            return {'state':'FAILED','pid':self.world.pid,'error':'Gazebo server exited; stop and restart simulation'}
        if not self.world_ready:
            self.world_ready = ('Successfully spawned entity' in text and
                                any('[lifecycle_manager_navigation]' in line and 'Managed nodes are active' in line
                                    for line in text.splitlines()))
        return {'state': 'READY' if self.world_ready else 'STARTING', 'pid': self.world.pid}

    def start_world(self):
        with self.lock:
            if self.world and self.world.poll() is None:
                return self.world_status()
            if os.name != 'posix': raise ControlError('ROS simulation runs on Ubuntu')
            env = dict(os.environ)
            env.setdefault('DISPLAY', ':0')
            env.setdefault('XAUTHORITY', f'/run/user/{os.getuid()}/gdm/Xauthority')
            env['LIBGL_ALWAYS_SOFTWARE'] = '1'
            self.world_log = (self.runs/'world.log').open('w', encoding='utf-8')
            self.world = subprocess.Popen(['bash', str(self.root/'scripts/launch_home_sim.sh')],
                cwd=self.root, env=env, stdout=self.world_log, stderr=subprocess.STDOUT, start_new_session=True)
            self.initialized = False
            self.world_ready = False
            self.world_generation += 1
            self.preset_generation=None
            self.preset_status='PENDING'
            return self.world_status()

    def stop_world(self):
        with self.lock:
            if self.process and self.process.poll() is None:
                raise ControlError('Cancel the current task and wait before stopping the world')
            if self.world and self.world.poll() is None:
                # Only terminate the process group created and owned by this manager.
                for sig, timeout in ((signal.SIGINT, 4), (signal.SIGTERM, 3), (signal.SIGKILL, 3)):
                    try: os.killpg(self.world.pid, sig)
                    except ProcessLookupError: break
                    try:
                        self.world.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:
                        continue
                    # The launch parent may exit before its children; still signal its group.
                self.world = None
            if self.world_log: self.world_log.close(); self.world_log = None
            self.initialized = False
            self.world_generation += 1
            self.preset_generation=None
            self.preset_status='PENDING'
            return {'state': 'STOPPED'}

    def apply_preset(self, values):
        values=validate_preset(values)
        with self.lock:
            if self.process and self.process.poll() is None:raise ControlError('巡检运行中，不能修改场景')
            if self.world_status()['state']!='READY':raise ControlError('请先启动仿真并等待就绪')
            request=self.runs/'preset-request.json'
            request.write_text(json.dumps(values),encoding='utf-8')
            self.preset_status='APPLYING'
            self.preset_generation=None
            try:
                process=subprocess.Popen(['/usr/bin/python3','-m','simulation.apply_preset','--config',str(request)],
                    cwd=self.root,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True)
                try:output,_=process.communicate(timeout=110)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL)
                    process.communicate()
                    raise RuntimeError('场景设置命令超时')
                (self.runs/'preset-apply.log').write_text(output,encoding='utf-8')
                if process.returncode:raise RuntimeError('场景控制命令失败')
            except Exception as exc:
                self.preset_status='FAILED'
                raise ControlError(f'预设应用未完成，世界可能部分变化，请重新应用：{exc}') from exc
            self.preset=values
            self.preset_revision+=1
            self.preset_generation=self.world_generation
            self.preset_status='APPLIED'
            self.preset_updated_at=time.time()
            (self.runs/'preset.json').write_text(json.dumps(values),encoding='utf-8')
            return self.preset_snapshot()

    def saved_presets(self):
        with self.db() as db:
            rows=db.execute('SELECT name,payload,updated_at FROM preset_library ORDER BY name').fetchall()
        return [dict(name=name,**json.loads(payload),updated_at=updated) for name,payload,updated in rows]

    def save_preset(self,name,values,policy):
        name=name.strip()
        if not name or len(name)>60 or any(ord(c)<32 for c in name):
            raise ValueError('方案名称须为 1–60 个可见字符')
        payload={'values':validate_preset(values),'policy':validate_policy(policy)}
        with self.lock,self.db() as db:
            if not db.execute('SELECT 1 FROM preset_library WHERE name=?',(name,)).fetchone() and db.execute('SELECT COUNT(*) FROM preset_library').fetchone()[0]>=50:
                raise ControlError('最多保存 50 个方案，请先删除不用的方案')
            db.execute('INSERT OR REPLACE INTO preset_library VALUES (?,?,?)',(name,json.dumps(payload),time.time()))
        return {'saved':name}

    def delete_preset(self,name):
        with self.lock,self.db() as db:
            db.execute('DELETE FROM preset_library WHERE name=?',(name,))
        return {'deleted':name}

    def preset_snapshot(self):
        return {'values':dict(self.preset),'revision':self.preset_revision,
                'applied':self.preset_generation==self.world_generation,
                'status':self.preset_status,'updated_at':self.preset_updated_at}

    def start_task(self, scenario, policy=None, preset_revision=None, stop_on_risk=True, human_observation="virtual"):
        if human_observation != "virtual":raise ValueError("Gazebo 阶段仅使用仿真反馈；真实视觉请在电脑独立验证")
        with self.lock:
            if scenario not in {s['id'] for s in self.scenarios['executable']}:
                raise ControlError('This scenario is not implemented')
            if self.process and self.process.poll() is None: raise ControlError('A task is already running')
            if self.active_id:
                with self.db() as db:
                    previous = db.execute('SELECT ended FROM tasks WHERE id=?', (self.active_id,)).fetchone()
                if previous and previous['ended'] is None:
                    raise ControlError('The previous task is still finalizing')
            if self.world_status()['state'] != 'READY': raise ControlError('Start the simulation and wait for it to become ready')
            if scenario=='global_patrol':
                if self.preset_generation!=self.world_generation or preset_revision!=self.preset_revision:
                    raise ControlError('请先应用场景预设；预设已变化时需要刷新后重新确认')
                policy=validate_policy(DEFAULT_POLICY if policy is None else policy)
            task_id = time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
            folder = self.runs/task_id
            folder.mkdir()
            command = ['/usr/bin/python3', '-m', 'operator_ui.worker', '--task-dir', str(folder), '--scenario', scenario]
            if scenario=='global_patrol':
                frozen={'preset':dict(self.preset),'policy':policy,'revision':self.preset_revision,'stop_on_risk':stop_on_risk,'human_observation':human_observation}
                (folder/'request.json').write_text(json.dumps(frozen),encoding='utf-8')
                command+=['--request-file',str(folder/'request.json')]
            if not self.initialized: command.append('--initialize')
            env = dict(os.environ)
            env['PYTHONPATH'] = str(self.root)+os.pathsep+env.get('PYTHONPATH', '')
            # Service may run in a venv; worker explicitly uses apt/ROS Python.
            env.pop('VIRTUAL_ENV', None)
            with (folder/'worker.log').open('w', encoding='utf-8') as log:
                self.process = subprocess.Popen(command, cwd=self.root, env=env, stdout=log,
                    stderr=subprocess.STDOUT, start_new_session=True)
            self.active_id = task_id
            with self.db() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?)', (task_id, scenario, 'CHECKING', time.time(), None, None))
            threading.Thread(target=self._watch, args=(task_id, self.process, self.world_generation), daemon=True).start()
            return {'id': task_id}

    def _watch(self, task_id, process, generation):
        while process.poll() is None:
            self.ingest(task_id)
            time.sleep(.3)
        self.ingest(task_id)
        data = self._progress(task_id)
        status = data.get('state')
        if status not in TERMINAL: status = 'FAILED'
        if process.returncode != 0 or data.get('stop_error') or data.get('cleanup_error'): status = 'FAILED'
        with self.lock:
            if data.get('initialized') and generation == self.world_generation:
                self.initialized = True
            fixture_path=self.runs/task_id/'fixture.json'
            if generation==self.world_generation and fixture_path.exists():
                try:
                    fixture=json.loads(fixture_path.read_text(encoding='utf-8'))
                    if fixture.get('applied') and not fixture.get('preserved_preset'):
                        self.preset=validate_preset({k:fixture[k] for k in DEFAULT_PRESET})
                        self.preset_revision+=1
                        self.preset_generation=generation
                        self.preset_status='APPLIED'
                        self.preset_updated_at=time.time()
                except (ValueError,KeyError,OSError):
                    self.preset_generation=None
                    self.preset_status='FAILED'
            with self.db() as db:
                db.execute('UPDATE tasks SET status=?, ended=?, error=? WHERE id=?',
                    (status, time.time(), data.get('stop_error') or data.get('cleanup_error') or data.get('error') or
                     (f'Worker exited {process.returncode}' if process.returncode else None), task_id))

    def ingest(self, task_id):
        path = self.runs/task_id/'mission/events.jsonl'
        if not path.exists(): return
        with self.db() as db:
            for line in path.read_text(encoding='utf-8').splitlines():
                try: event = json.loads(line)
                except json.JSONDecodeError: continue
                event_id = task_id+':'+event['event_id']
                db.execute('INSERT OR IGNORE INTO events VALUES (?,?,?,NULL)',
                    (event_id, task_id, json.dumps(event, ensure_ascii=False)))

    def cancel(self, task_id):
        with self.lock:
            if task_id != self.active_id or not self.process or self.process.poll() is not None:
                raise ControlError('No matching running task')
            data = self._progress(task_id)
            if data.get('state') in TERMINAL: raise ControlError('Task has already finished')
            (self.runs/task_id/'cancel.request').touch()
            return {'state': 'CANCELLING', 'id': task_id}

    def acknowledge(self, event_id):
        with self.db() as db:
            row = db.execute('SELECT id FROM events WHERE id=?', (event_id,)).fetchone()
            if row is None: raise ControlError('Event does not exist')
            db.execute('UPDATE events SET acknowledged_at=COALESCE(acknowledged_at,?) WHERE id=?', (time.time(), event_id))

    def snapshot(self):
        with self.db() as db:
            tasks = [dict(r) for r in db.execute('SELECT * FROM tasks ORDER BY started DESC LIMIT 30')]
            rows = db.execute('SELECT * FROM events ORDER BY rowid DESC LIMIT 100').fetchall()
        events = [dict(id=r['id'], task_id=r['task_id'], acknowledged_at=r['acknowledged_at'],
                       payload=json.loads(r['payload'])) for r in rows]
        current = next((t for t in tasks if t['id']==self.active_id), tasks[0] if tasks else None)
        data = self._progress(current['id']) if current else {}
        if current and current['ended'] is None: current['status'] = data.get('state', 'CHECKING')
        return {'world': self.world_status(), 'tasks': tasks, 'current': current,
                'telemetry': data, 'events': events, 'scenarios': self.scenarios, 'server_time': time.time(),
                'preset':self.preset_snapshot(),'saved_presets':self.saved_presets(),
                'vision_report':(self.runs/'public-vision/report.html').exists(),
                'simulation_report':(self.runs/'simulation-acceptance/report.html').exists(),
                'yolo_report':(self.runs/'yolo-vision/report.html').exists()}


class TaskRequest(BaseModel):
    scenario: str
    policy: dict | None = None
    preset_revision: int | None = None
    stop_on_risk: bool = True
    human_observation: Literal['virtual'] = 'virtual'


class PresetRequest(BaseModel):
    model_config={'extra':'forbid'}
    window: Literal['closed','open']
    lamp: Literal['off','on']
    occlusion: Literal['none','primary']
    extended: dict | None = None


class SavedPresetRequest(BaseModel):
    model_config={'extra':'forbid'}
    name: str
    values: PresetRequest
    policy: dict


class PresetNameRequest(BaseModel):
    model_config={'extra':'forbid'}
    name: str


def create_app(root=ROOT):
    manager = Manager(root)

    @asynccontextmanager
    async def lifespan(app):
        yield
        if manager.process and manager.process.poll() is None:
            manager.cancel(manager.active_id)
            await asyncio.to_thread(manager.process.wait, 15)
        await asyncio.to_thread(manager.stop_world)

    app = FastAPI(title='家庭巡检控制中心', lifespan=lifespan)
    app.state.manager = manager

    @app.middleware('http')
    async def origin_guard(request: Request, call_next):
        origin = request.headers.get('origin')
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin and origin != str(request.base_url).rstrip('/'):
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail': 'Cross-origin control is not allowed'}, status_code=403)
        response = await call_next(request)
        if request.url.path in ('/', '/index.html') or request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(ControlError)
    async def control_error(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.get('/api/state')
    def state(): return manager.snapshot()

    @app.post('/api/client-errors')
    async def client_error(request: Request):
        raw = await request.body()
        if len(raw) > 16000: raise HTTPException(413, 'Diagnostic too large')
        try: data = json.loads(raw)
        except ValueError: raise HTTPException(400, 'Invalid diagnostic')
        record = {'received_at': time.time(), 'diagnostic': data}
        with manager.lock:
            with (manager.runs/'client-errors.jsonl').open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(record, ensure_ascii=False)+'\n')
        return {'recorded': True}

    @app.get('/api/layout')
    def layout(): return json.loads((manager.root/'simulation/home/layout.json').read_text())

    @app.post('/api/world/start')
    def start(): return manager.start_world()

    @app.post('/api/world/stop')
    def stop(): return manager.stop_world()

    @app.post('/api/tasks')
    def task(body: TaskRequest):
        try:return manager.start_task(body.scenario,body.policy,body.preset_revision,body.stop_on_risk,body.human_observation)
        except ValueError as exc:raise HTTPException(422,str(exc))

    @app.post('/api/vision/benchmark')
    def vision_benchmark():
        raise ControlError('Gazebo 服务不运行真实视觉模型；请使用电脑端独立图像测试')

    @app.post('/api/vision/yolo-benchmark')
    def yolo_benchmark():
        raise ControlError('Gazebo 服务不运行真实视觉模型；请使用电脑端独立图像测试')

    @app.post('/api/preset')
    def preset(body: PresetRequest):
        try:return manager.apply_preset(body.model_dump(exclude_none=True))
        except ValueError as exc:raise HTTPException(422,str(exc))

    @app.post('/api/presets/save')
    def save_preset(body: SavedPresetRequest):
        try:return manager.save_preset(body.name,body.values.model_dump(exclude_none=True),body.policy)
        except ValueError as exc:raise HTTPException(422,str(exc))

    @app.post('/api/presets/delete')
    def delete_preset(body: PresetNameRequest):return manager.delete_preset(body.name)

    @app.post('/api/tasks/{task_id}/cancel')
    def cancel(task_id: str): return manager.cancel(task_id)

    @app.post('/api/events/{event_id}/ack')
    def acknowledge(event_id: str):
        manager.acknowledge(event_id); return {'acknowledged': True}

    @app.websocket('/ws')
    async def stream(socket: WebSocket):
        origin = socket.headers.get('origin')
        expected = 'http://'+socket.headers.get('host', '')
        if origin and origin != expected:
            await socket.close(code=1008); return
        await socket.accept()
        try:
            while True:
                await socket.send_json(await asyncio.to_thread(manager.snapshot))
                await asyncio.sleep(.5)
        except (WebSocketDisconnect, RuntimeError): pass

    app.mount('/artifacts', StaticFiles(directory=manager.runs), name='artifacts')
    web = manager.root/'operator_ui/web/dist'
    if web.exists():
        app.mount('/', StaticFiles(directory=web, html=True), name='frontend')
    return app


