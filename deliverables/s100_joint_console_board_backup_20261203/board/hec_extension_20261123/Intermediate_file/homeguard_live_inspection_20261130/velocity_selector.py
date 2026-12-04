"""Keep the keyboard and Nav2 behind one S100 velocity publisher."""

from math import isfinite
from time import monotonic

from action_msgs.msg import GoalStatus, GoalStatusArray
from geometry_msgs.msg import Twist
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile


NAVIGATION = "/map1124_parking/disabled/cmd_vel"
KEYBOARD = "/homeguard_drive/keyboard_velocity"
BASE = "/homeguard_drive/base_velocity"
ACTIVE = {GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING}


class VelocitySelector(Node):
    def __init__(self):
        super().__init__("homeguard_velocity_selector")
        self.navigation = None
        self.keyboard = None
        self.keyboard_can_move = True
        self.goals = {}
        self.output = self.create_publisher(Twist, BASE, 1)
        self.create_subscription(Twist, NAVIGATION, self.receive_navigation, 1)
        self.create_subscription(Twist, KEYBOARD, self.receive_keyboard, 1)
        history = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        for action in ("navigate_to_pose", "navigate_through_poses", "follow_path"):
            self.create_subscription(GoalStatusArray, f"/{action}/_action/status",
                                     lambda msg, name=action: self.receive_status(name, msg), history)
        self.create_timer(0.05, self.tick)

    def navigation_active(self):
        return any(self.goals.values())

    def receive_status(self, action, message):
        self.goals[action] = any(goal.status in ACTIVE for goal in message.status_list)
        if self.navigation_active():
            self.keyboard = None

    def receive_navigation(self, message):
        self.navigation = (monotonic(), message)
        if message.linear.x or message.angular.z:
            self.keyboard = None

    def receive_keyboard(self, message):
        moving = bool(message.linear.x or message.angular.z)
        auto_has_command = (self.navigation is not None and monotonic()-self.navigation[0] <= 0.25
                            and (self.navigation[1].linear.x or self.navigation[1].angular.z))
        if not moving:
            self.keyboard_can_move = True
            self.keyboard = None
        elif self.navigation_active() or auto_has_command:
            self.keyboard_can_move = False
            self.keyboard = None
        elif self.keyboard_can_move:
            self.keyboard = (monotonic(), message)

    def tick(self):
        now = monotonic()
        command = Twist()
        if self.navigation is not None and now-self.navigation[0] <= 0.25:
            command = self.navigation[1]
        if not (self.navigation_active() or command.linear.x or command.angular.z):
            if self.keyboard is not None and now-self.keyboard[0] <= 0.25:
                key = self.keyboard[1]
                if isfinite(key.linear.x) and isfinite(key.angular.z) and key.linear.x >= 0.0:
                    command = Twist()
                    command.linear.x = min(0.08, key.linear.x)
                    command.angular.z = max(-0.35, min(0.35, key.angular.z))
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
