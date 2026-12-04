"""Single-point collection check for Nav2's default TurtleBot3 Gazebo world.

Requires tb3_simulation_launch.py, default spawn (-2, -0.5), and no prior motion.
This check collects simulator images; it makes no perception accuracy claim.
"""
from pathlib import Path
import sys
import time
import json

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mission.patrol import PatrolMission
from robotclaw.models import InspectionPoint, Pose2D, SceneConfig
from robotclaw.ros2_nav2_backend import Ros2Nav2Backend, Ros2Nav2Config


def main():
    import rclpy
    from rclpy.node import Node
    from rclpy.parameter import Parameter
    from geometry_msgs.msg import PoseWithCovarianceStamped

    rclpy.init()
    node = Node('tb3_smoke_initial_pose', parameter_overrides=[
        Parameter('use_sim_time', value=True)])
    publisher = node.create_publisher(PoseWithCovarianceStamped, '/initialpose', 10)
    for _ in range(30):
        rclpy.spin_once(node, timeout_sec=0.2)
        pose = PoseWithCovarianceStamped()
        pose.header.frame_id = 'map'
        pose.header.stamp = node.get_clock().now().to_msg()
        pose.pose.pose.position.x = -2.0
        pose.pose.pose.position.y = -0.5
        pose.pose.pose.orientation.w = 1.0
        pose.pose.covariance[0] = pose.pose.covariance[7] = 0.01
        pose.pose.covariance[35] = 0.01
        publisher.publish(pose)
    node.destroy_node()
    point = InspectionPoint('gazebo_single_point', 'gazebo_world', 'camera_collection',
                            Pose2D(-1.5, -0.5, 0.0), Path('unused'))
    scene = SceneConfig('gazebo_tb3_collection_smoke', (point,))
    backend = Ros2Nav2Backend(scene.points, ROOT / 'runs/gazebo_camera', Ros2Nav2Config(
        use_sim_time=True, image_topic='/intel_realsense_r200_depth/image_raw',
        navigation_timeout=90.0, action_server_timeout=30.0))
    try:
        # Let TF and simulated clock subscriptions receive their first messages.
        time.sleep(3)
        start = backend.get_pose()
        result = PatrolMission(backend, scene, ROOT / 'runs').run()
        proof = {'status': result.status.value, 'start_pose': vars(start),
                 'navigation': backend.navigation_records(),
                 'image_topic': backend.config.image_topic,
                 'scope': 'Gazebo navigation and image collection; no detector evaluation'}
        (result.run_dir / 'gazebo_validation.json').write_text(
            json.dumps(proof, indent=2), encoding='utf-8')
        print(result.run_dir)
    finally:
        backend.close()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
