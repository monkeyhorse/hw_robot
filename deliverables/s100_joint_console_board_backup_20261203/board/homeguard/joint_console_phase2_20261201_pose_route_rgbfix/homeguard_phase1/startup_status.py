"""Read live sensor updates after opening the existing Homeguard console."""

import argparse
from math import isfinite
from time import monotonic

from nav2_msgs.msg import Costmap
from nav_msgs.msg import Odometry
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image, LaserScan


def valid_scan(message):
    return any(isfinite(distance) and 0 < distance and message.range_min <= distance <= message.range_max
               for distance in message.ranges)


def valid_odometry(message):
    twist = message.twist.twist
    return bool(message.header.frame_id) and all(map(isfinite, (twist.linear.x, twist.angular.z)))


def valid_costmap(message):
    return bool(message.data) and message.metadata.size_x * message.metadata.size_y == len(message.data)


def valid_color(message):
    return message.width > 0 and message.height > 0 and bool(message.data)


TOPICS = (
    ("激光雷达", "/scan", LaserScan, valid_scan, 1.0),
    ("里程计", "/odom", Odometry, valid_odometry, 0.8),
    ("局部代价地图", "/local_costmap/costmap_raw", Costmap, valid_costmap, 3.0),
    ("摄像头", "/camera/color/image_raw", Image, valid_color, 1.5),
)


def missing_updates(seen, now):
    return [name for name, _, _, _, max_age in TOPICS if name not in seen or now - seen[name] > max_age]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=12.0)
    args = parser.parse_args()
    rclpy.init(args=[])
    node = None
    try:
        node = rclpy.create_node("homeguard_startup_status", enable_rosout=False, start_parameter_services=False)
        seen = {}

        def update(message, name, valid):
            if valid(message):
                seen[name] = monotonic()
            else:
                seen.pop(name, None)

        for name, topic, message_type, valid, _ in TOPICS:
            node.create_subscription(
                message_type, topic, lambda msg, name=name, valid=valid: update(msg, name, valid),
                qos_profile_sensor_data,
            )
        deadline = monotonic() + args.timeout
        while monotonic() < deadline and missing_updates(seen, monotonic()):
            rclpy.spin_once(node, timeout_sec=0.15)
        missing = missing_updates(seen, monotonic())
        if missing:
            print(f"HOMEGUARD_STARTUP_WAIT 仍在等待{'、'.join(missing)}的数据。", flush=True)
        else:
            print("HOMEGUARD_STARTUP_READY 雷达、里程计、局部代价地图和摄像头已有数据。", flush=True)
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
