"""Keep Nav2 and the supervised manual controls behind one S100 velocity publisher."""

from math import isfinite
from os import environ
from time import monotonic

from action_msgs.msg import GoalStatus, GoalStatusArray
from geometry_msgs.msg import Twist
import rclpy
from rclpy.duration import Duration
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile

from .follow_velocity import VoiceVelocityGate


NAVIGATION = "/map1124_parking/disabled/cmd_vel"
KEYBOARD = "/homeguard_drive/keyboard_velocity"
MOBILE_FORWARD = "/homeguard_drive/mobile_forward_velocity"
BASE = "/homeguard_drive/base_velocity"
ACTIVE = {GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING}
MOBILE_NODE = "homeguard_family_console"
FORWARD_SPEEDS = (0.10, 0.20, 0.30)
MOBILE_LIFESPAN_NS = 250_000_000
COMMAND_AGE = MOBILE_LIFESPAN_NS / 1_000_000_000


class VelocitySelector(Node):
    def __init__(self):
        super().__init__("homeguard_velocity_selector")
        self.navigation = None
        self.keyboard = None
        self.keyboard_can_move = True
        self.mobile_speed = 0.0
        self.mobile_seen = None
        self.mobile_gid = None
        self.mobile_enable_at = 0.0
        self.mobile_enabled = environ.get("ROS_LOCALHOST_ONLY") == "1"
        self.goals = {}
        self.output = self.create_publisher(Twist, BASE, 1)
        self.voice_follow = VoiceVelocityGate(self) if environ.get("ROS_LOCALHOST_ONLY") == "1" else None
        self.create_subscription(Twist, NAVIGATION, self.receive_navigation, 1)
        self.create_subscription(Twist, KEYBOARD, self.receive_keyboard, 1)
        if self.mobile_enabled:
            self.create_subscription(Twist, MOBILE_FORWARD, self.receive_mobile, QoSProfile(
                depth=1, durability=DurabilityPolicy.VOLATILE, lifespan=Duration(nanoseconds=MOBILE_LIFESPAN_NS)))
        history = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        for action in ("navigate_to_pose", "navigate_through_poses", "follow_path", "follow_waypoints",
                       "drive_on_heading", "spin", "homeguard_heading_spin", "backup", "wait", "assisted_teleop"):
            self.create_subscription(GoalStatusArray, f"/{action}/_action/status",
                                     lambda msg, name=action: self.receive_status(name, msg), history)
        self.create_timer(0.05, self.tick)

    def navigation_active(self):
        return any(self.goals.values())

    def receive_status(self, action, message):
        self.goals[action] = any(goal.status in ACTIVE for goal in message.status_list)
        if self.navigation_active():
            self.keyboard = None
            self.disarm_mobile(monotonic())

    def receive_navigation(self, message):
        self.navigation = (monotonic(), message)
        if message.linear.x or message.angular.z:
            self.keyboard = None
            self.disarm_mobile(self.navigation[0])

    def receive_keyboard(self, message):
        now = monotonic()
        moving = bool(message.linear.x or message.angular.z)
        if not moving:
            self.keyboard_can_move = True
            self.keyboard = None
        elif self.navigation_active() or self.navigation_command(now):
            self.keyboard_can_move = False
            self.keyboard = None
        elif self.keyboard_can_move:
            self.keyboard = (now, message)
            self.disarm_mobile(now)

    def navigation_command(self, now):
        if self.navigation is not None and now - self.navigation[0] <= COMMAND_AGE:
            message = self.navigation[1]
            if message.linear.x or message.angular.z:
                return message
        return None

    def keyboard_current(self, now):
        return self.keyboard is not None and now - self.keyboard[0] <= COMMAND_AGE

    def expected_mobile_gid(self):
        try:
            publishers = self.get_publishers_info_by_topic(MOBILE_FORWARD)
        except RuntimeError:
            return None
        if len(publishers) != 1:
            return None
        endpoint = publishers[0]
        qos = endpoint.qos_profile
        if (endpoint.node_name == MOBILE_NODE and endpoint.node_namespace == "/"
                and endpoint.topic_type == "geometry_msgs/msg/Twist" and any(endpoint.endpoint_gid)
                and qos.durability == DurabilityPolicy.VOLATILE
                and 0 < qos.lifespan.nanoseconds <= MOBILE_LIFESPAN_NS):
            return tuple(endpoint.endpoint_gid)
        return None

    def refresh_mobile_owner(self, now):
        gid = self.expected_mobile_gid()
        if self.mobile_gid != gid:
            self.mobile_gid = gid
            self.disarm_mobile(now)
        return gid is not None

    def disarm_mobile(self, now):
        self.mobile_speed = 0.0
        self.mobile_seen = None
        # Let queued samples age out before accepting a neutral frame to rearm.
        self.mobile_enable_at = now + COMMAND_AGE

    def expire_mobile(self, now):
        if self.mobile_seen is not None and now >= self.mobile_seen + COMMAND_AGE:
            if self.mobile_speed:
                self.disarm_mobile(now)
            else:
                self.mobile_seen = None

    def receive_mobile(self, message):
        now = monotonic()
        if not self.refresh_mobile_owner(now):
            return
        self.expire_mobile(now)
        if self.navigation_active() or self.navigation_command(now) or self.keyboard_current(now):
            self.disarm_mobile(now)
            return
        if now < self.mobile_enable_at:
            return
        linear, angular = message.linear, message.angular
        if (linear.x not in (0.0, *FORWARD_SPEEDS)
                or any(value != 0.0 for value in (linear.y, linear.z, angular.x, angular.y, angular.z))
                or (self.mobile_speed and linear.x and linear.x != self.mobile_speed)):
            self.disarm_mobile(now)
        elif not linear.x or self.mobile_seen is not None:
            self.mobile_speed = linear.x
            self.mobile_seen = now

    def tick(self):
        now = monotonic()
        if self.mobile_enabled:
            self.refresh_mobile_owner(now)
        self.expire_mobile(now)
        command = Twist()
        if self.navigation is not None and now - self.navigation[0] <= COMMAND_AGE:
            command = self.navigation[1]
        if self.navigation_active() or command.linear.x or command.angular.z:
            self.disarm_mobile(now)
        elif self.keyboard_current(now):
            self.disarm_mobile(now)
            key = self.keyboard[1]
            if isfinite(key.linear.x) and isfinite(key.angular.z) and key.linear.x >= 0.0:
                command = Twist()
                command.linear.x = min(0.08, key.linear.x)
                command.angular.z = max(-0.35, min(0.35, key.angular.z))
        elif self.mobile_speed:
            command = Twist()
            command.linear.x = self.mobile_speed
        if self.voice_follow is not None:
            busy = (self.navigation_active() or command.linear.x or command.angular.z
                    or self.keyboard_current(now))
            voice_command = self.voice_follow.select(busy)
            if voice_command is not None:
                command = voice_command
        self.output.publish(command)


def main():
    rclpy.init()
    node = VelocitySelector()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        if rclpy.ok():
            node.output.publish(Twist())
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
