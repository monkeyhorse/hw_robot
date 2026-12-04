"""Gazebo state transport boundary for explicit virtual sensor observations."""
import json
import math
import time
from pathlib import Path
from simulation.risk_fixtures import OPTIONS,fixture_pose


def model_pose(key):
    from .gazebo_state import get_pose
    values=get_pose('risk_'+key)
    if len(values)!=6 or not all(math.isfinite(v) for v in values):raise ValueError('Missing/invalid Gazebo model pose')
    return values


def observe(key):
    stamp=time.time()
    try:
        pose=model_pose(key)
        distances={state:sum((a-b)**2 for a,b in zip(pose,fixture_pose(key,state))) for state in OPTIONS[key]}
        state=min(distances,key=distances.get)
        if distances[state]>.02:raise ValueError('Model pose is outside configured virtual sensor states')
        return dict(at=stamp,pose=pose,value=state,valid=True)
    except Exception as exc:return dict(at=stamp,valid=False,error=str(exc))


def capture_virtual_evidence(image_path,key):
    # Three independent polls establish a short persistence window for posture.
    samples=[]
    for index in range(3 if key=='elder' else 1):
        if index:time.sleep(1)
        samples.append(observe(key))
    record=dict(schema=1,channel=key,source='gazebo_model_pose_virtual_sensor',
                scope='Scenario telemetry, NOT camera inference or real sensor measurement',samples=samples)
    Path(str(image_path)+'.sensor.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
