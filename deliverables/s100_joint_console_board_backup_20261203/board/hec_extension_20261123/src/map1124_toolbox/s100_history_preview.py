"""Publish a read-only retreat preview when a navigation goal is aborted."""

from collections import deque
from dataclasses import dataclass
import math


RETREAT_DISTANCE = 0.20


@dataclass(frozen=True)
class Pose:
    stamp: float
    x: float
    y: float
    yaw: float


class TrajectoryHistory:
    def __init__(self):
        self.frame = ""
        self._poses = deque(maxlen=300)
        self._latest = None

    def _reset(self, pose=None, frame=""):
        self._poses.clear()
        self._latest = pose
        self.frame = frame
        if pose is not None:
            self._poses.append(pose)

    def observe(self, pose, frame):
        if not frame or pose.stamp <= 0 or not all(
            math.isfinite(value) for value in (pose.stamp, pose.x, pose.y, pose.yaw)
        ):
            self._reset()
            return
        previous = self._latest
        if previous is None or frame != self.frame:
            self._reset(pose, frame)
            return
        elapsed = pose.stamp - previous.stamp
        if elapsed < -0.75:
            self._reset(pose, frame)
            return
        if elapsed <= 0:
            return
        if elapsed > 0.75 or math.hypot(pose.x - previous.x, pose.y - previous.y) > 0.18:
            self._reset(pose, frame)
            return

        anchor = self._poses[-1]
        dx, dy = pose.x - anchor.x, pose.y - anchor.y
        distance = math.hypot(dx, dy)
        turn = abs(math.remainder(pose.yaw - anchor.yaw, math.tau))
        self._latest = pose
        if distance < 0.02:
            if turn > 0.15:
                self._reset(pose, frame)
            return
        forward = dx * math.cos(anchor.yaw) + dy * math.sin(anchor.yaw)
        if forward < 0.3 * distance or turn > 0.45:
            self._reset(pose, frame)
            return
        self._poses.append(pose)

    def candidate(self, now):
        latest = self._latest
        if latest is None or not -0.05 <= now - latest.stamp <= 0.5:
            return []
        path = [latest]
        distance = 0.0
        for pose in reversed(self._poses):
            if now - pose.stamp > 25:
                break
            step = math.hypot(pose.x - path[-1].x, pose.y - path[-1].y)
            if step < 0.005:
                continue
            remaining = RETREAT_DISTANCE - distance
            if step >= remaining - 1e-9:
                if step <= remaining + 1e-9:
                    return [*path, pose]
                origin = path[-1]
                fraction = remaining / step
                return [*path, Pose(
                    origin.stamp + fraction * (pose.stamp - origin.stamp),
                    origin.x + fraction * (pose.x - origin.x),
                    origin.y + fraction * (pose.y - origin.y),
                    origin.yaw + fraction * math.remainder(pose.yaw - origin.yaw, math.tau),
                )]
            distance += step
            path.append(pose)
        return []


def main():
    import rclpy
    from action_msgs.msg import GoalStatus, GoalStatusArray
    from geometry_msgs.msg import PoseStamped
    from nav_msgs.msg import Odometry, Path
    from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data

    rclpy.init()
    node = rclpy.create_node("s100_history_preview")
    history = TrajectoryHistory()
    retained = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    publisher = node.create_publisher(Path, "/s100_patrol/history_retreat_preview", retained)
    history_publisher = node.create_publisher(Path, "/s100_patrol/history_retreat_candidate", retained)
    started = node.get_clock().now().nanoseconds
    last_event = None

    def path_message(now, poses):
        path = Path()
        path.header.frame_id = history.frame or "odom_combined"
        path.header.stamp = now.to_msg()
        for pose in poses:
            item = PoseStamped()
            item.header = path.header
            item.pose.position.x, item.pose.position.y = pose.x, pose.y
            item.pose.orientation.z = math.sin(pose.yaw / 2)
            item.pose.orientation.w = math.cos(pose.yaw / 2)
            path.poses.append(item)
        return path

    def publish_candidate():
        now = node.get_clock().now()
        history_publisher.publish(path_message(now, history.candidate(now.nanoseconds / 1e9)))

    def on_odometry(message):
        stamp = message.header.stamp
        position = message.pose.pose.position
        q = message.pose.pose.orientation
        norm = q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w
        yaw = (math.atan2(2*(q.w*q.z + q.x*q.y), norm - 2*(q.y*q.y + q.z*q.z))
               if 0.98 <= norm <= 1.02 else math.nan)
        history.observe(Pose(stamp.sec + stamp.nanosec / 1e9, position.x, position.y, yaw),
                        message.header.frame_id)

    def on_status(message):
        nonlocal last_event
        if not message.status_list:
            return
        def goal_time(status):
            stamp = status.goal_info.stamp
            return stamp.sec * 1_000_000_000 + stamp.nanosec

        latest = max(message.status_list, key=goal_time)
        event = (goal_time(latest), bytes(latest.goal_info.goal_id.uuid), latest.status)
        if event[0] < started or event == last_event:
            return
        last_event = event
        now = node.get_clock().now()
        candidate = []
        if latest.status == GoalStatus.STATUS_ABORTED:
            candidate = history.candidate(now.nanoseconds / 1e9)
            node.get_logger().info(
                f"Navigation aborted; historical retreat preview has {len(candidate)} poses.")
        publisher.publish(path_message(now, candidate))

    try:
        node.create_subscription(Odometry, "/odom_combined", on_odometry, qos_profile_sensor_data)
        node.create_subscription(
            GoalStatusArray, "/navigate_to_pose/_action/status", on_status, retained)
        node.create_timer(0.1, publish_candidate)
        node.get_logger().info("Recording odometry for retreat previews. Motion output is disabled.")
        rclpy.spin(node)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
