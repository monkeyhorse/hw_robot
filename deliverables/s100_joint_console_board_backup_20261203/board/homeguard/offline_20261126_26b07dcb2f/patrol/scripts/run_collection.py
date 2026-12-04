"""Validate or explicitly execute collection via an already-running ROS2/Nav2 stack."""
from __future__ import annotations

import argparse
import hashlib
import json
import signal
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mission.collection import execution_gate, parse_collection, pending_points
from mission.patrol import PatrolMission
from robotclaw.ros2_nav2_backend import Ros2Nav2Backend


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--execute', action='store_true', help='Send goals; default only validates offline')
    parser.add_argument('--runs-dir', type=Path, default=ROOT/'runs'/'collection')
    args = parser.parse_args(argv)
    try:
        raw = json.loads(args.config.read_text(encoding='utf-8'))
        scene, config, map_file = parse_collection(raw, args.config.resolve().parent)
        if not args.execute:
            print(json.dumps({'status': 'CONFIG_VALID', 'mode': raw['mode'], 'points': len(scene.points),
                              'execution_confirmed': raw.get('confirmed', {}),
                              'scope': 'Offline validation only; no ROS/hardware verification'}, ensure_ascii=False))
            return 0
        execution_gate(raw)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    task = args.runs_dir/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
    task.mkdir(parents=True)
    (task/'config.json').write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding='utf-8')
    summary = {'status': 'STARTING', 'mode': raw['mode'], 'risk_assessment': 'NOT_EVALUATED',
               'physical_stop_verified_by_runtime': False, 'map_sha256': hashlib.sha256(map_file.read_bytes()).hexdigest(),
               'pending_points': [p.point_id for p in scene.points], 'errors': []}
    cancelled = threading.Event()
    done = threading.Event()
    backend = None
    monitor = None
    mission = None
    ros = None
    previous = {}
    print(f'Run directory: {task}', flush=True)

    def request_cancel(*_):
        cancelled.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        previous[sig] = signal.signal(sig, request_cancel)
    try:
        import rclpy
        ros = rclpy
        ros.init()
        # Our own handlers only flag cancellation; backend stop is performed off signal handlers.
        for sig in previous:
            signal.signal(sig, request_cancel)
        backend = Ros2Nav2Backend(scene.points, task/'camera', config)

        def watch():
            while not done.wait(.1):
                if (task/'cancel.request').exists():
                    cancelled.set()
                if cancelled.is_set():
                    try:
                        backend.stop()
                    except Exception as exc:
                        summary['errors'].append('Cancellation stop: '+str(exc))
                    return
        monitor = threading.Thread(target=watch, daemon=True)
        monitor.start()
        summary['readiness'] = backend.check_ready()
        mission = PatrolMission(backend, scene, task, mission_id='mission',
                                cancel_requested=cancelled.is_set, collect_review=raw.get('collect_review', False))
        result = mission.run()
        summary['status'] = result.status.value
    except Exception as exc:
        summary['errors'].append(str(exc))
        summary['status'] = 'CANCELLED' if cancelled.is_set() else 'FAILED'
    finally:
        done.set()
        if monitor:
            monitor.join(timeout=config.cancel_timeout*3+2)
            if monitor.is_alive():
                summary['errors'].append('Cancellation thread did not stop')
        if backend:
            try:
                backend.close()
            except Exception as exc:
                summary['errors'].append('Backend close: '+str(exc))
        if ros is not None and ros.ok():
            ros.shutdown()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if summary['errors'] and any(e.startswith(('Cancellation stop:', 'Backend close:', 'Cancellation thread')) for e in summary['errors']):
            summary['status'] = 'FAILED'
        event_file = task/'mission'/'events.jsonl'
        events = [json.loads(line) for line in event_file.read_text(encoding='utf-8').splitlines()] if event_file.exists() else []
        summary['pending_points'] = pending_points(scene, events)
        summary['collected_points'] = [e['point_id'] for e in events]
        summary['report'] = 'mission/report.html' if (task/'mission'/'report.html').exists() else None
        (task/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary['status'] == 'COMPLETED' else 2 if summary['status'] == 'CANCELLED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
