"""ROS/system-Python worker launched by the operator service."""
from pathlib import Path
from dataclasses import replace
import argparse
import json
import os
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('FASTRTPS_DEFAULT_PROFILES_FILE', str(ROOT/'simulation/fastdds_udp.xml'))
from mission.patrol import PatrolMission
from robotclaw.config import load_scene
from robotclaw.models import Pose2D, InspectionPoint, SceneConfig
from robotclaw.ros2_nav2_backend import Ros2Nav2Backend, Ros2Nav2Config
from simulation.scenario_control import set_window, set_occlusion, set_lamp
from simulation.presets import global_scene,validate_preset,validate_policy
from operator_ui.global_report import write_global_summary


class Progress:
    def __init__(self, folder):
        self.folder = folder
        self.lock = threading.Lock()
        self.data = {'state': 'CHECKING', 'history': []}

    def update(self, **values):
        with self.lock:
            if 'state' in values and values['state'] != self.data['state']:
                self.data['history'].append({'state': values['state'], 'at': time.time()})
            self.data.update(values, updated_at=time.time())
            path = self.folder/'progress.tmp'
            path.write_text(json.dumps(self.data, ensure_ascii=False), encoding='utf-8')
            path.replace(self.folder/'progress.json')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--task-dir', type=Path, required=True)
    parser.add_argument('--scenario', choices=['home_collection','window_closed','window_open','window_review','lamp_off','lamp_on','global_patrol'], required=True)
    parser.add_argument('--request-file',type=Path)
    parser.add_argument('--initialize', action='store_true')
    args = parser.parse_args()
    args.task_dir.mkdir(parents=True, exist_ok=True)
    progress = Progress(args.task_dir)
    if (args.task_dir/'cancel.request').exists():
        progress.update(state='CANCELLED'); return
    import rclpy
    rclpy.init()
    backend = None
    finished = threading.Event()
    thread = None
    try:
        request=None
        if args.scenario=='global_patrol':
            if args.request_file is None:raise ValueError('Global patrol requires a frozen request')
            request=json.loads(args.request_file.read_text(encoding='utf-8'))
            validate_preset(request['preset']);validate_policy(request['policy'])
            scene=global_scene(ROOT,request['policy'],extended='extended' in request['preset'])
            if request.get('stop_on_risk',True):
                scene=SceneConfig(scene.scene_id,tuple(sorted(scene.points,key=lambda p:0 if p.target_type in ('gas','smoke') else 1)),scene.grid)
            observation=request.get('human_observation','virtual')
            if observation!='virtual':raise ValueError('Gazebo patrol accepts virtual observations only; run vision independently on PC')
            progress.update(human_observation=request.get('human_observation','virtual'))
            progress.update(configured_preset=request['preset'],inspection_policy=request['policy'],preset_revision=request['revision'])
        else:
            scene_file = ('scene.json' if args.scenario=='home_collection' else
                      'lamp_scene.json' if args.scenario.startswith('lamp_') else
                      'window_review_scene.json' if args.scenario=='window_review' else 'window_scene.json')
            scene = load_scene(ROOT/'simulation/home'/scene_file)
        approach = InspectionPoint('inspection_approach', 'living_room', 'transit', Pose2D(-1.5,-2.2,0.0), Path('unused'))
        backend = Ros2Nav2Backend(scene.points+(approach,), args.task_dir/'camera', Ros2Nav2Config(
            use_sim_time=True, image_topic='/intel_realsense_r200_depth/image_raw',
            navigation_timeout=240, action_server_timeout=40))
        progress.update(targets=[{'id':p.point_id, **vars(p.pose)} for p in scene.points])

        def monitor():
            cancelled = False
            while not finished.is_set():
                if (args.task_dir/'cancel.request').exists() and not cancelled:
                    cancelled = True
                    progress.update(state='CANCELLING', cancel_observed_at=time.time())
                    try:
                        backend.stop()
                        progress.update(stop_confirmed=True)
                    except Exception as exc: progress.update(stop_error=str(exc))
                try: progress.update(**backend.export_telemetry(args.task_dir/'preview.jpg'))
                except Exception as exc: progress.update(telemetry_error=str(exc))
                finished.wait(.5)
        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        if args.initialize:
            backend.initialize_pose(Pose2D(-3, -2, 0))
        deadline = time.monotonic()+30
        while True:
            try:
                backend.get_pose()
                break
            except Exception:
                pass
            if (args.task_dir/'cancel.request').exists(): raise RuntimeError('Cancelled')
            if time.monotonic()>deadline: raise TimeoutError('Localization did not become ready')
            time.sleep(.2)
        fixture = dict(scenario=args.scenario,scope='Test fixture only; not read by detectors',
                       window='open' if args.scenario in ('window_open','window_review') else 'closed',
                       occlusion='primary' if args.scenario=='window_review' else 'none',
                       lamp='on' if args.scenario=='lamp_on' else 'off')
        if request is not None:
            fixture.update(request['preset'],preserved_preset=True,applied=True)
        (args.task_dir/'fixture.json').write_text(json.dumps(fixture,indent=2),encoding='utf-8')
        if request is None:
            set_window(fixture['window'])
            set_occlusion(fixture['occlusion'])
            set_lamp(fixture['lamp'])
            fixture['applied']=True
            (args.task_dir/'fixture.json').write_text(json.dumps(fixture,indent=2),encoding='utf-8')
        if args.scenario!='home_collection' and not (request and request.get('stop_on_risk',True)):
            time.sleep(2)
            progress.update(state='REPOSITIONING', initialized=True)
            navigation = backend.navigate_to(approach.point_id)
            if not navigation.success: raise RuntimeError(navigation.message)

        class TrackedMission(PatrolMission):
            def _transition(self, next_state):
                super()._transition(next_state)
                progress.update(state=next_state.value)
        progress.update(initialized=True)
        mission = TrackedMission(backend, scene, args.task_dir, mission_id='mission',stop_on_risk=request.get('stop_on_risk',True) if request else False)
        result = mission.run()
        report='mission/report.html'
        if request is not None:
            write_global_summary(args.task_dir,request)
            report='summary.html'
        response_path=args.task_dir/'mission/risk_response.json'
        response=json.loads(response_path.read_text(encoding='utf-8')) if response_path.exists() else None
        progress.update(state=result.status.value, report=report, event_count=result.event_count,
                        risk_response=response,stop_confirmed=bool(response and response['stop_confirmed']))
    except Exception as exc:
        cancelled = (args.task_dir/'cancel.request').exists() and not progress.data.get('stop_error')
        response_path=args.task_dir/'mission/risk_response.json'
        response=json.loads(response_path.read_text(encoding='utf-8')) if response_path.exists() else None
        progress.update(risk_response=response,stop_error=response.get('stop_error') if response else None)
        if (args.task_dir/'mission/report.html').exists():
            progress.update(report='mission/report.html')
        progress.update(state='CANCELLED' if cancelled else 'FAILED',
                        error='用户取消巡检' if cancelled else str(exc), diagnostic_error=str(exc))
    finally:
        finished.set()
        if thread: thread.join(timeout=5)
        if backend:
            try: progress.update(**backend.export_telemetry(args.task_dir/'preview.jpg'))
            except Exception as exc: progress.update(telemetry_error=str(exc))
        try:
            if backend: backend.close()
        except Exception as exc: progress.update(cleanup_error=str(exc))
        if rclpy.ok(): rclpy.shutdown()


if __name__=='__main__': main()
