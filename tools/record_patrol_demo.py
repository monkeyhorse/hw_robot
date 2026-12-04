"""Record real ROS camera snapshots plus operator telemetry; no simulated motion."""
import argparse,json,time,urllib.request
from pathlib import Path

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);parser.add_argument('--task-id',required=True);parser.add_argument('--seconds',type=float,default=240);args=parser.parse_args()
    import rclpy,cv2,numpy as np
    from sensor_msgs.msg import Image
    from cv_bridge import CvBridge
    from rclpy.qos import qos_profile_sensor_data
    rclpy.init();node=rclpy.create_node('patrol_demo_recorder');bridge=CvBridge();frames={};telemetry=[]
    def receive(key,message):frames[key]=(bridge.imgmsg_to_cv2(message,'bgr8'),time.monotonic())
    subscriptions=[node.create_subscription(Image,topic,lambda msg,k=key:receive(k,msg),qos_profile_sensor_data) for key,topic in [('overview','/home_overview/overview/image_raw'),('robot','/intel_realsense_r200_depth/image_raw')]]
    args.output.parent.mkdir(parents=True,exist_ok=True);writer=cv2.VideoWriter(str(args.output),cv2.VideoWriter_fourcc(*'MJPG'),5,(1280,720))
    if not writer.isOpened():raise RuntimeError('Video writer unavailable')
    started=time.monotonic();next_frame=started;next_state=started;state={};seen=False;ended=None;count=0
    def panel(canvas,key,x,y,w,h):
        if key not in frames:return
        img,stamp=frames[key];scale=min(w/img.shape[1],h/img.shape[0]);resized=cv2.resize(img,(round(img.shape[1]*scale),round(img.shape[0]*scale)))
        yy=y+(h-resized.shape[0])//2;xx=x+(w-resized.shape[1])//2;canvas[yy:yy+resized.shape[0],xx:xx+resized.shape[1]]=resized
        cv2.putText(canvas,f'{key} age {time.monotonic()-stamp:.1f}s',(x+10,y+24),cv2.FONT_HERSHEY_SIMPLEX,.55,(70,255,180),1)
    try:
        while time.monotonic()-started<args.seconds:
            rclpy.spin_once(node,timeout_sec=.015);now=time.monotonic()
            if now>=next_state:
                try:
                    state=json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/state',timeout=1));current=state.get('current') or {}
                    if current.get('id')==args.task_id:
                        seen=True;telemetry.append({'elapsed':now-started,'task':current,'pose':state.get('telemetry',{}).get('pose')})
                        if current.get('ended') and ended is None:ended=now
                except Exception:pass
                next_state=now+1
            if now>=next_frame:
                canvas=np.zeros((720,1280,3),np.uint8);canvas[:]=(29,42,42)
                panel(canvas,'overview',0,40,640,640);panel(canvas,'robot',640,40,640,420)
                current=state.get('current') or {};text=[f'HOMEGUARD | Gazebo + ROS2 real capture',f'Task: {args.task_id}',f"Status: {current.get('status','waiting')}",f'Elapsed: {now-started:.1f}s | recorder 5fps', 'Latest sensor snapshots, source rates differ', 'Human vision: identity/fall remain unconfirmed', 'Simulation signals are NOT real gas measurements']
                for index,line in enumerate(text):cv2.putText(canvas,line,(655,490+index*28),cv2.FONT_HERSHEY_SIMPLEX,.55,(230,240,235),1,cv2.LINE_AA)
                cv2.putText(canvas,'Recorded sensors; no generated robot animation',(18,25),cv2.FONT_HERSHEY_SIMPLEX,.65,(230,240,235),1)
                writer.write(canvas);count+=1;next_frame=now+.2
            if seen and ended and now-ended>=2:break
    finally:
        writer.release();node.destroy_node();rclpy.shutdown()
        args.output.with_suffix('.json').write_text(json.dumps({'task_id':args.task_id,'actual_capture_seconds':time.monotonic()-started,'frames':count,'encoded_fps':5,'telemetry_samples':telemetry,'scope':'Actual ROS camera snapshots and API state; source frame rates vary, no motion interpolation'},indent=2),encoding='utf-8')
    print(args.output)

if __name__=='__main__':main()
