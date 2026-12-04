"""One bounded moving-obstacle/Nav2 run; records actual poses, no safety-rate claim."""
import os,json,time,subprocess,threading,urllib.request
from pathlib import Path

def main():
    state=json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/state'))
    if state['world']['state']!='READY' or (state.get('current') and not state['current'].get('ended')):raise RuntimeError('Requires idle ready operator world')
    import rclpy
    from robotclaw.models import InspectionPoint,Pose2D
    from robotclaw.ros2_nav2_backend import Ros2Nav2Backend,Ros2Nav2Config
    root=Path(__file__).resolve().parents[1];folder=root/'runs/operator'/('moving-obstacle-'+time.strftime('%Y%m%d-%H%M%S'));folder.mkdir(parents=True)
    points=(InspectionPoint('hall','hall','transit',Pose2D(2.8,0.,0.),Path('unused')),InspectionPoint('living','living','transit',Pose2D(-2.8,-2.2,3.14159),Path('unused')))
    rclpy.init();backend=Ros2Nav2Backend(points,folder/'camera',Ros2Nav2Config(use_sim_time=True,navigation_timeout=60,image_topic='/intel_realsense_r200_depth/image_raw'))
    name='validation_moving_box';env=dict(os.environ,GAZEBO_IP='127.0.0.1',GAZEBO_MASTER_URI='http://127.0.0.1:11345');done=threading.Event();samples=[];moves=[];errors=[];spawned=False;thread=None;record={}
    def move_and_record():
        started=time.monotonic();step=0
        while not done.is_set():
            elapsed=time.monotonic()-started
            if elapsed>=.5+step*.5 and step<7:
                y=-.9+step*.3
                try:
                    subprocess.run(['gz','model','-m',name,'-x','1','-y',str(y),'-z','.2'],env=env,check=True,timeout=5)
                    feedback=subprocess.run(['gz','model','-m',name,'-p'],env=env,check=True,capture_output=True,text=True,timeout=5)
                    moves.append({'elapsed':elapsed,'pose':feedback.stdout.strip()});step+=1
                except Exception as exc:errors.append(str(exc));break
            try:samples.append({'elapsed':elapsed,'robot_pose':vars(backend.get_pose())})
            except Exception as exc:errors.append(str(exc))
            done.wait(.2)
    try:
        staging=backend.navigate_to('hall')
        if not staging.success:raise RuntimeError(staging.message)
        sdf=f'<sdf version="1.6"><model name="{name}"><static>true</static><link name="body"><collision name="solid"><geometry><box><size>.4 .4 .4</size></box></geometry></collision><visual name="red"><geometry><box><size>.4 .4 .4</size></box></geometry><material><ambient>.9 .2 .1 1</ambient></material></visual></link></model></sdf>'
        subprocess.run(['gz','model','-m',name,'-s'],input=sdf,text=True,check=True,timeout=10,env=env);spawned=True
        subprocess.run(['gz','model','-m',name,'-x','1','-y','-.9','-z','.2'],check=True,timeout=10,env=env)
        thread=threading.Thread(target=move_and_record);thread.start();start=time.monotonic()
        result=backend.navigate_to('living');record.update(success=result.success,message=result.message,elapsed_seconds=time.monotonic()-start)
    finally:
        done.set()
        if thread:thread.join(timeout=10)
        record.update(robot_samples=samples,obstacle_samples=moves,errors=errors,navigation=backend.navigation_records(),scope='One controlled Gazebo moving-box crossing; no real-world success rate or verified collision margin')
        backend.close()
        if spawned:subprocess.run(['gz','model','-m',name,'-d'],check=True,timeout=10,env=env)
        rclpy.shutdown();record['fixture_removed']=spawned;(folder/'probe.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in record.items() if k not in ('robot_samples','obstacle_samples','navigation')},ensure_ascii=False))
    if not record.get('success') or errors:raise RuntimeError('Moving obstacle probe did not pass')
if __name__=='__main__':main()
