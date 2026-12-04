"""Bounded real Nav2 full-block probe; creates and removes only its own barrier."""
import json,os,time,subprocess,urllib.request
from pathlib import Path

def main():
    root=Path(__file__).resolve().parents[1];output=root/'runs/operator'/('blocked-path-probe-'+time.strftime('%Y%m%d-%H%M%S'));output.mkdir(parents=True,exist_ok=True)
    state=json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/state'))
    if state['world']['state']!='READY' or (state.get('current') and not state['current'].get('ended')):raise RuntimeError('Requires ready idle operator world')
    import rclpy
    from robotclaw.models import InspectionPoint,Pose2D,SceneConfig
    from robotclaw.ros2_nav2_backend import Ros2Nav2Backend,Ros2Nav2Config
    from mission.patrol import PatrolMission
    points=(InspectionPoint('hall','hall','transit',Pose2D(2.8,0,0),Path('unused')),InspectionPoint('blocked_kitchen','kitchen','collection',Pose2D(3,2.5,0),Path('unused')))
    rclpy.init();backend=Ros2Nav2Backend(points,output/'camera',Ros2Nav2Config(use_sim_time=True,image_topic='/intel_realsense_r200_depth/image_raw',navigation_timeout=45))
    env=dict(os.environ,GAZEBO_IP='127.0.0.1',GAZEBO_MASTER_URI='http://127.0.0.1:11345');name='validation_kitchen_barrier'
    record={'scope':'Gazebo/Nav2 full doorway block; not a hardware collision test','timeout_seconds':45,'passed':False};spawned=False
    try:
        moved=backend.navigate_to('hall')
        if not moved.success:raise RuntimeError('Cannot reach probe staging point: '+moved.message)
        sdf=f'<sdf version="1.6"><model name="{name}"><static>true</static><pose>2 1 .6 0 0 0</pose><link name="barrier"><collision name="solid"><geometry><box><size>2.6 .4 1.2</size></box></geometry></collision><visual name="red"><geometry><box><size>2.6 .4 1.2</size></box></geometry><material><ambient>.9 .1 .1 1</ambient></material></visual></link></model></sdf>'
        subprocess.run(['gz','model','-m',name,'-s'],input=sdf,text=True,check=True,timeout=10,env=env);spawned=True
        subprocess.run(['gz','model','-m',name,'-x','2','-y','1','-z','.6','-R','0','-P','0','-Y','0'],check=True,timeout=10,env=env)
        time.sleep(2)
        observed=subprocess.run(['gz','model','-m',name,'-p'],capture_output=True,text=True,check=True,timeout=5,env=env)
        record['barrier_observed_pose']=observed.stdout.strip()
        pose=[float(v) for v in observed.stdout.split()]
        if len(pose)!=6 or any(abs(a-b)>.02 for a,b in zip(pose[:3],[2.,1.,.6])):raise RuntimeError('Barrier is not at the intended doorway')
        started=time.monotonic()
        try:
            PatrolMission(backend,SceneConfig('full_block_probe',(points[1],)),output,mission_id='mission').run()
            record['unexpected_success']=True
        except RuntimeError as exc:
            record['error']=str(exc);record['passed']=('timed out' in str(exc).lower() or 'status: 6' in str(exc))
        record['elapsed_seconds']=time.monotonic()-started
        record['telemetry']=backend.export_telemetry(output/'preview.jpg')
    finally:
        try:backend.close()
        finally:
            if spawned:subprocess.run(['gz','model','-m',name,'-d'],check=True,timeout=10,env=env)
            rclpy.shutdown();record['barrier_removed']=spawned
            (output/'probe.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in record.items() if k!='telemetry'},ensure_ascii=False))
    if not record['passed']:raise RuntimeError('Probe did not demonstrate bounded blockage handling')

if __name__=='__main__':main()
