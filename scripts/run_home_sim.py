"""Run three collection points in the freshly spawned project Gazebo home."""
from pathlib import Path
import json
import math
import sys
import time
import os

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('FASTRTPS_DEFAULT_PROFILES_FILE',str(ROOT/'simulation/fastdds_udp.xml'))
sys.path.insert(0, str(ROOT))
from mission.patrol import PatrolMission
from robotclaw.config import load_scene
from robotclaw.ros2_nav2_backend import Ros2Nav2Backend, Ros2Nav2Config


def main():
    import cv2
    import numpy as np
    import rclpy
    from rclpy.node import Node
    from rclpy.parameter import Parameter
    from rclpy.qos import qos_profile_sensor_data
    from geometry_msgs.msg import PoseWithCovarianceStamped
    from sensor_msgs.msg import Image
    from cv_bridge import CvBridge

    rclpy.init()
    node = Node('home_sim_evidence', parameter_overrides=[Parameter('use_sim_time',value=True)])
    publisher = node.create_publisher(PoseWithCovarianceStamped, '/initialpose', 10)
    overview=[]
    subscription=node.create_subscription(Image,'/home_overview/overview/image_raw',lambda msg: overview.append(msg) if len(overview)<2 else overview.__setitem__(-1,msg),qos_profile_sensor_data)
    for _ in range(30):
        rclpy.spin_once(node,timeout_sec=.2)
        pose=PoseWithCovarianceStamped()
        pose.header.frame_id='map'
        pose.header.stamp=node.get_clock().now().to_msg()
        pose.pose.pose.position.x=-3.0
        pose.pose.pose.position.y=-2.0
        pose.pose.pose.orientation.w=1.0
        pose.pose.covariance[0]=pose.pose.covariance[7]=.01
        pose.pose.covariance[35]=.01
        publisher.publish(pose)
    scene=load_scene(ROOT/'simulation/home/scene.json')
    backend=Ros2Nav2Backend(scene.points,ROOT/'runs/home_camera',Ros2Nav2Config(
        use_sim_time=True,image_topic='/intel_realsense_r200_depth/image_raw',
        navigation_timeout=240,action_server_timeout=45))
    mission=PatrolMission(backend,scene,ROOT/'runs')
    try:
        time.sleep(4)
        start=backend.get_pose()
        result=mission.run()
        for _ in range(15):
            rclpy.spin_once(node,timeout_sec=.2)
        if overview:
            cv2.imwrite(str(result.run_dir/'gazebo_overview.jpg'),CvBridge().imgmsg_to_cv2(overview[-1],'bgr8'))
        records=backend.navigation_records()
        proof=dict(scope='Synthetic home, Gazebo/Nav2 navigation and camera collection only; no anomaly detector evaluation',
                   status=result.status.value,start_pose=vars(start),navigation=records)
        (result.run_dir/'home_validation.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
        # Draw measured TF samples on the analytically generated occupancy map.
        base=cv2.imread(str(ROOT/'simulation/home/home.pgm'))
        base=cv2.resize(base,None,fx=4,fy=4,interpolation=cv2.INTER_NEAREST)
        def pixel(x,y): return (round((x+5.5)/.05*4),round((4.5-y)/.05*4))
        colors=[(210,110,20),(90,160,20),(40,80,220)]
        for i,record in enumerate(records):
            pts=np.array([pixel(x,y) for x,y in record['path']],dtype=np.int32)
            if len(pts)>1: cv2.polylines(base,[pts],False,colors[i],3)
            x,y=record['goal']; p=pixel(x,y)
            cv2.circle(base,p,9,colors[i],2)
            cv2.putText(base,str(i+1),(p[0]+12,p[1]),cv2.FONT_HERSHEY_SIMPLEX,.8,colors[i],2)
        cv2.imwrite(str(result.run_dir/'measured_routes.png'),base)
        images=''.join(f'<section><h2>{i+1}. {p.point_id}</h2><img src="evidence/{i+1:02d}-01-{p.point_id}-primary.jpg"><p>Nav2 status {records[i]["nav2_status"]}; position error {records[i]["position_error_m"]:.3f} m</p></section>' for i,p in enumerate(scene.points))
        page='''<!doctype html><meta charset="utf-8"><title>家庭 Gazebo 仿真</title><style>body{font:17px/1.7 system-ui;max-width:1100px;margin:30px auto;padding:20px;background:#eef2f6;color:#203243}section{background:white;border-radius:14px;padding:24px;margin:20px 0}img{max-width:100%;max-height:720px}h1,h2{line-height:1.3}a{color:#076d85}</style><h1>家庭巡检 · Gazebo 仿真 V1</h1><p>自建三房间环境：客厅、卧室、厨房。Gazebo 渲染与 Nav2 实际导航，3 个采集点。此次验证不运行异常检测。</p><section><h2>Gazebo 俯视相机实拍</h2><img src="gazebo_overview.jpg"><p>由世界中的固定俯视相机输出，非概念效果图。</p></section><section><h2>导航地图与实测 TF 轨迹</h2><img src="measured_routes.png"><p>地图根据碰撞模型生成，非 SLAM 建图。彩线为 0.25 秒间隔采样的 map→base_link 位置；圆圈是目标，数字对应下面的采集点。</p></section>'''+images+'''<section><a href="report.html">打开 PatrolMission 巡检报告</a> · <a href="home_validation.json">导航与完整 TF 样本</a> · <a href="events.jsonl">图像事件日志</a></section>'''
        (result.run_dir/'dashboard.html').write_text(page,encoding='utf-8')
        print('HOME_SIM_COMPLETED',result.run_dir,flush=True)
    finally:
        backend.close()
        node.destroy_node()
        if rclpy.ok(): rclpy.shutdown()


if __name__=='__main__': main()
