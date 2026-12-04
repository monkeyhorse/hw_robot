"""Save a real Gazebo overview camera frame for simulation evidence."""
import argparse,time
from pathlib import Path

def main():
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path);args=parser.parse_args()
    import rclpy,cv2
    from cv_bridge import CvBridge
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image
    rclpy.init();node=rclpy.create_node('home_evidence_snapshot');images=[]
    subscription=node.create_subscription(Image,'/home_overview/overview/image_raw',images.append,qos_profile_sensor_data)
    deadline=time.monotonic()+30
    try:
        while not images and time.monotonic()<deadline:rclpy.spin_once(node,timeout_sec=.5)
        if not images:raise TimeoutError('No fresh overview image')
        args.output.parent.mkdir(parents=True,exist_ok=True)
        if not cv2.imwrite(str(args.output),CvBridge().imgmsg_to_cv2(images[-1],desired_encoding='bgr8')):raise OSError('Image save failed')
        print(args.output)
    finally:node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
