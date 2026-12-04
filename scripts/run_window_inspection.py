"""Controlled closed/open Gazebo experiment; detector receives camera files only."""
from pathlib import Path
from datetime import datetime
import json
import math
import os
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('FASTRTPS_DEFAULT_PROFILES_FILE',str(ROOT/'simulation/fastdds_udp.xml'))
sys.path.insert(0,str(ROOT))
from robotclaw.config import load_scene
from robotclaw.models import InspectionPoint,Pose2D
from robotclaw.ros2_nav2_backend import Ros2Nav2Backend,Ros2Nav2Config
from mission.patrol import PatrolMission


def main():
    import rclpy
    from rclpy.node import Node
    from rclpy.parameter import Parameter
    from geometry_msgs.msg import PoseWithCovarianceStamped
    rclpy.init()
    node=Node('window_suite_setup',parameter_overrides=[Parameter('use_sim_time',value=True)])
    publisher=node.create_publisher(PoseWithCovarianceStamped,'/initialpose',10)
    for _ in range(30):
        rclpy.spin_once(node,timeout_sec=.2)
        pose=PoseWithCovarianceStamped()
        pose.header.frame_id='map';pose.header.stamp=node.get_clock().now().to_msg()
        pose.pose.pose.position.x=-3.;pose.pose.pose.position.y=-2.;pose.pose.pose.orientation.w=1.
        pose.pose.covariance[0]=pose.pose.covariance[7]=pose.pose.covariance[35]=.01
        publisher.publish(pose)
    node.destroy_node()
    scene=load_scene(ROOT/'simulation/home/window_scene.json')
    standby=InspectionPoint('standby','living_room','transit',Pose2D(-1.8,-2.2,math.pi),Path('unused'))
    folder=ROOT/'runs'/('window_suite_'+datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    backend=Ros2Nav2Backend(scene.points+(standby,),folder/'camera',Ros2Nav2Config(
        use_sim_time=True,image_topic='/intel_realsense_r200_depth/image_raw',navigation_timeout=120,action_server_timeout=40))
    cases=[]
    try:
        time.sleep(4)
        for label in ('closed','open'):
            # Test fixture changes geometry. Perception has no access to this label.
            angle=0 if label=='closed' else 1.4
            command=['gz','model','-m','living_window_leaf','-x',str(-4.96-math.sin(angle)*.72),
                     '-y',str(-2.92+math.cos(angle)*.72),'-z','.9','-R','0','-P','0','-Y',str(angle)]
            subprocess.run(command,check=True,timeout=10)
            time.sleep(2)
            nav=backend.navigate_to('standby')
            if not nav.success: raise RuntimeError('Could not reach standby')
            result=PatrolMission(backend,scene,folder,mission_id=label).run()
            event=json.loads((result.run_dir/'events.jsonl').read_text().splitlines()[0])
            case=dict(configured_state=label,observed_label=event['predicted_label'],status=event['status'],
                      detection=event['observations'][-1]['detection'],report=f'{label}/report.html',
                      image=f'{label}/evidence/01-01-living_window-primary.jpg')
            cases.append(case)
            print(json.dumps(case,ensure_ascii=False),flush=True)
        proof=dict(scope='Two controlled Gazebo cases; not real-world accuracy',cases=cases,navigation=backend.navigation_records())
        (folder/'validation.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),encoding='utf-8')
        cards=''.join(f'<section><h2>{"关闭窗户" if c["configured_state"]=="closed" else "打开窗户"}</h2><p>图像判断：{c["observed_label"]} · 反馈：<strong>{c["status"]}</strong></p><img src="{c["image"]}"><p>{c["detection"]["reason"]}</p><a href="{c["report"]}">打开本次巡检报告</a></section>' for c in cases)
        page='''<!doctype html><meta charset="utf-8"><title>窗户开关巡检实验</title><style>body{font:18px/1.7 system-ui;max-width:1050px;margin:30px auto;padding:20px;background:#eef3f6;color:#203040}section{display:inline-block;vertical-align:top;width:42%;background:white;padding:25px;margin:10px;border-radius:14px}img{width:100%;image-rendering:auto}strong{color:#c43e30}a{color:#087185}</style><h1>窗户打开 → 小车巡检 → 图像检测 → 异常反馈</h1><p>两个受控 Gazebo 场景。检测器仅读取小车相机图像，不读取窗户模型状态；采用针对该模型的颜色与几何规则，不能代表真实家庭识别能力。</p>'''+cards+'<p><a href="validation.json">查看导航、像素比例与实验记录</a></p>'
        (folder/'dashboard.html').write_text(page,encoding='utf-8')
        print('WINDOW_SUITE_RESULT',folder,flush=True)
        if any(c['configured_state']!=c['observed_label'] for c in cases):
            raise RuntimeError('Controlled window cases did not both match; see evidence')
    finally:
        backend.close()
        if rclpy.ok():rclpy.shutdown()


if __name__=='__main__':main()
