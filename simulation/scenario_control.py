"""Test-fixture controls. Never imported by perception or mission code."""
import math
from robotclaw.gazebo_state import set_pose


def set_window(state: str) -> None:
    if state not in ('closed', 'open'):
        raise ValueError('Unsupported window state')
    angle = 0.0 if state == 'closed' else 1.4
    set_pose('living_window_leaf',(-4.96-math.sin(angle)*.72,-2.92+math.cos(angle)*.72,.9,0.,0.,angle))


def set_occlusion(mode: str) -> None:
    if mode not in ('none','primary'):raise ValueError('Unsupported occlusion mode')
    set_pose('window_occluder',(-3.8,-2.2,-10. if mode=='none' else .9,0.,0.,0.))


def set_lamp(state: str) -> None:
    if state not in ('off','on'):raise ValueError('Unsupported lamp state')
    for label in ('off','on'):
        set_pose('lamp_'+label+'_panel',(4.85,0.,.65 if label==state else -10.,0.,0.,0.))


def set_extended(values):
    from .risk_fixtures import validate_extended,fixture_pose
    for key,state in validate_extended(values).items():
        x,y,z,roll,pitch,yaw=fixture_pose(key,state)
        set_pose('risk_'+key,(x,y,z,roll,pitch,yaw))

    # A successful CLI exit alone does not prove the asynchronous update arrived.
    import time
    from robotclaw.gazebo_virtual_sensors import observe
    for key,state in values.items():
        deadline=time.monotonic()+4
        while True:
            observed=observe(key)
            if observed.get('valid') and observed.get('value')==state:break
            if time.monotonic()>deadline:raise RuntimeError('Gazebo did not confirm '+key+'='+state)
            time.sleep(.2)
