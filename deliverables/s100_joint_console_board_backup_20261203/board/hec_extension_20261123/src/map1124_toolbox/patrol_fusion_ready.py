"""Wait for S100 wheel and calibrated-IMU localization before enabling patrol."""

import argparse
from math import isfinite
from time import monotonic

from geometry_msgs.msg import PoseWithCovarianceStamped
from nav_msgs.msg import Odometry
from rcl_interfaces.srv import GetParameters
import rclpy
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from sensor_msgs.msg import Imu
from tf2_msgs.msg import TFMessage


EKF = 'ekf_filter_node'
WHEEL_TOPIC = '/odom'
IMU_TOPIC = '/imu/gyro_calibrated'
FUSED_TOPIC = '/odom_combined'
AMCL_POSE = '/map1124_localization/amcl_pose'
ODOM_FRAME = 'odom_combined'
NS_PER_SECOND = 1_000_000_000


def _stamp(header):
    return header.stamp.sec * NS_PER_SECOND + header.stamp.nanosec


def _pump(node, deadline, predicate):
    while rclpy.ok() and monotonic() < deadline:
        if predicate():
            return True
        rclpy.spin_once(node, timeout_sec=min(0.2, max(0.0, deadline - monotonic())))
    return predicate()


def _ekf_parameters(node, deadline):
    client = node.create_client(GetParameters, f'/{EKF}/get_parameters')
    try:
        if not _pump(node, deadline, client.service_is_ready):
            raise RuntimeError('Wheel/IMU EKF parameter service is unavailable')
        names = ['odom0', 'odom0_config', 'imu0', 'imu0_config']
        future = client.call_async(GetParameters.Request(names=names))
        if not _pump(node, deadline, future.done) or future.result() is None:
            raise RuntimeError('Wheel/IMU EKF parameters were not received')
        odom, odom_config, imu, imu_config = future.result().values
        wheel_axes = list(odom_config.bool_array_value)
        gyro_axes = list(imu_config.bool_array_value)
        if (odom.string_value not in ('odom', WHEEL_TOPIC) or len(wheel_axes) != 15 or
                not any(wheel_axes[6:9]) or imu.string_value != IMU_TOPIC or
                len(gyro_axes) != 15 or not gyro_axes[11]):
            raise RuntimeError('EKF is not configured to fuse wheel twist and calibrated gyro Z rate')
        return wheel_axes
    finally:
        node.destroy_client(client)


def _has_ekf(endpoints):
    return any(endpoint.node_namespace == '/' and endpoint.node_name == EKF for endpoint in endpoints)


def wait_for_fusion(node, timeout):
    """Return a fused odometry stamp newer than freshly observed wheel and IMU inputs."""
    deadline = monotonic() + timeout
    wheel_axes = _ekf_parameters(node, deadline)
    first = {}
    latest = {}

    def record(topic, header):
        stamp = _stamp(header)
        now = node.get_clock().now().nanoseconds
        if stamp > 0 and -NS_PER_SECOND // 10 <= now - stamp <= NS_PER_SECOND:
            first.setdefault(topic, stamp)
            latest[topic] = max(stamp, latest.get(topic, 0))

    def wheel(message):
        twist = message.twist.twist
        values = (twist.linear.x, twist.linear.y, twist.linear.z,
                  twist.angular.x, twist.angular.y, twist.angular.z)
        if all(isfinite(value) for value, enabled in zip(values, wheel_axes[6:12]) if enabled):
            record(WHEEL_TOPIC, message.header)

    def gyro(message):
        if message.angular_velocity_covariance[0] >= 0 and isfinite(message.angular_velocity.z):
            record(IMU_TOPIC, message.header)

    def output(message):
        pose, twist = message.pose.pose, message.twist.twist
        if (message.header.frame_id == ODOM_FRAME and message.child_frame_id == 'base_footprint' and
                all(isfinite(value) for value in (pose.position.x, pose.position.y, pose.orientation.z,
                                                 pose.orientation.w, twist.linear.x, twist.angular.z))):
            record(FUSED_TOPIC, message.header)

    def ready():
        now = node.get_clock().now().nanoseconds
        if any(topic not in latest or now - latest[topic] > NS_PER_SECOND // 2
               for topic in (WHEEL_TOPIC, IMU_TOPIC, FUSED_TOPIC)):
            return False
        return (latest[FUSED_TOPIC] > max(first[WHEEL_TOPIC], first[IMU_TOPIC]) and
                _has_ekf(node.get_subscriptions_info_by_topic(WHEEL_TOPIC)) and
                _has_ekf(node.get_subscriptions_info_by_topic(IMU_TOPIC)) and
                _has_ekf(node.get_publishers_info_by_topic(FUSED_TOPIC)))

    subscriptions = [
        node.create_subscription(Odometry, WHEEL_TOPIC, wheel, qos_profile_sensor_data),
        node.create_subscription(Imu, IMU_TOPIC, gyro, qos_profile_sensor_data),
        node.create_subscription(Odometry, FUSED_TOPIC, output, qos_profile_sensor_data),
    ]
    try:
        if not _pump(node, deadline, ready):
            now = node.get_clock().now().nanoseconds
            ages = {topic: round((now - latest[topic]) / NS_PER_SECOND, 2) if topic in latest else None
                    for topic in (WHEEL_TOPIC, IMU_TOPIC, FUSED_TOPIC)}
            raise RuntimeError(f'Wheel/IMU fusion did not become ready. Sample ages in seconds {ages}')
        return latest[FUSED_TOPIC]
    finally:
        for subscription in subscriptions:
            node.destroy_subscription(subscription)


def _wait_for_amcl(node, threshold, deadline):
    stamps = {}

    def pose_callback(message):
        pose = message.pose.pose
        if message.header.frame_id == 'map' and all(isfinite(value) for value in (
                pose.position.x, pose.position.y, pose.orientation.z, pose.orientation.w)):
            stamps['pose'] = _stamp(message.header)

    def tf_callback(message):
        for edge in message.transforms:
            if edge.header.frame_id == 'map' and edge.child_frame_id == ODOM_FRAME:
                stamps['tf'] = _stamp(edge.header)

    def ready():
        now = node.get_clock().now().nanoseconds
        pose = stamps.get('pose', 0)
        transform = stamps.get('tf', 0)
        return (0 < pose <= now and
                transform > threshold and -2 * NS_PER_SECOND <= now - transform < NS_PER_SECOND)

    pose = node.create_subscription(PoseWithCovarianceStamped, AMCL_POSE, pose_callback,
                                    QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    transform = node.create_subscription(TFMessage, '/tf', tf_callback, qos_profile_sensor_data)
    try:
        if not _pump(node, deadline, ready):
            raise RuntimeError('No AMCL pose and current map-to-odometry transform after fusion')
    finally:
        node.destroy_subscription(transform)
        node.destroy_subscription(pose)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--timeout', type=float, default=900.0)
    parser.add_argument('--amcl', action='store_true', help='also verify AMCL pose and current map TF')
    args = parser.parse_args()
    if not isfinite(args.timeout) or args.timeout <= 0:
        parser.error('--timeout must be a positive finite number of seconds')

    deadline = monotonic() + args.timeout
    rclpy.init(args=[])
    node = rclpy.create_node('s100_patrol_fusion_ready')
    try:
        stamp = wait_for_fusion(node, max(0.0, deadline - monotonic()))
        print('Wheel odometry and calibrated IMU are active in EKF with fresh fused output.', flush=True)
        if args.amcl:
            _wait_for_amcl(node, stamp, min(deadline, monotonic() + 40.0))
            print('AMCL pose and current map-to-odometry transform are available.', flush=True)
    except RuntimeError as error:
        raise SystemExit(str(error)) from error
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
