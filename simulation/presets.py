"""Scene commands and inspection policy are deliberately separate data."""
from dataclasses import replace
from pathlib import Path
from robotclaw.config import load_scene
from robotclaw.models import SceneConfig, InspectionPoint
from simulation.risk_fixtures import validate_extended

DEFAULT_PRESET = {'window':'closed','lamp':'off','occlusion':'none'}
DEFAULT_POLICY = {'window':'closed','lamp':'off'}


def validate_preset(raw):
    allowed={'window':{'closed','open'},'lamp':{'off','on'},'occlusion':{'none','primary'}}
    if not isinstance(raw,dict) or set(raw) not in (set(allowed),set(allowed)|{'extended'}):raise ValueError('Preset must contain window, lamp and occlusion only')
    if any(not isinstance(raw[k],str) or raw[k] not in values for k,values in allowed.items()):
        raise ValueError('Unsupported preset value')
    if 'extended' in raw:validate_extended(raw['extended'])
    return dict(raw)


def validate_policy(raw):
    if not isinstance(raw,dict) or set(raw)!={'window','lamp'}:raise ValueError('Policy must contain window and lamp only')
    if raw['window'] not in ('closed','open') or raw['lamp'] not in ('off','on'):raise ValueError('Unsupported inspection policy')
    return dict(raw)


def global_scene(root:Path,policy:dict,extended:bool=False)->SceneConfig:
    policy=validate_policy(policy)
    directory=root/'simulation/home'
    window=load_scene(directory/'window_review_scene.json',root).points[0]
    lamp=load_scene(directory/'lamp_scene.json',root).points[0]
    home=load_scene(directory/'scene.json',root)
    # Always inspect both objects. Scenario truth never decides what detection returns.
    points=(replace(window,expected_state=policy['window']),home.points[1],
            replace(lamp,expected_state=policy['lamp']),home.points[2])
    if extended:
        def risk(key, base):
            return replace(base,point_id='risk_'+key,target_type=key,detector='gazebo_virtual_risk',
                           expected_state='',review_pose=None,detector_config={'channel':key})
        points=(points[0],risk('elder',home.points[1]),risk('child',home.points[1]),points[2],
                risk('door',lamp),risk('visitor',lamp),risk('obstacle',lamp),
                risk('appliance',home.points[2]),risk('gas',home.points[2]),risk('smoke',home.points[2]))
    return SceneConfig('gazebo_global_patrol_v5' if extended else 'gazebo_global_patrol_v4',points)
