"""Velocity limits, clearance and command expiry for RKNN person following."""

from math import cos, hypot, isfinite, sin, tan, radians

from geometry_msgs.msg import Twist, TwistStamped
from rclpy.duration import Duration
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import Bool


VOICE_COMMAND = '/homeguard_drive/voice_follow_velocity'
VOICE_AVAILABLE = '/homeguard_drive/voice_follow_available'
BASE_COMMAND = '/homeguard_drive/base_velocity'
BASE_FRAME = 'base_footprint'
SELECTOR_NODE = 'homeguard_velocity_selector'
MAX_LINEAR = .08
MAX_YAW = .35
COMMAND_AGE = .20
COMMAND_NS = round(COMMAND_AGE * 1_000_000_000)


def command_qos():
    return QoSProfile(depth=1, durability=DurabilityPolicy.VOLATILE, lifespan=Duration(nanoseconds=COMMAND_NS))


def fresh_scan(scan):
    if scan is None or not scan.ranges:
        return False
    available = 0
    for value in scan.ranges:
        if value == float('inf') or (isfinite(value) and scan.range_min <= value <= scan.range_max and value > 0):
            available += 1
        elif isfinite(value) and 0 < value < scan.range_min:
            return False
    return available >= len(scan.ranges) * .65


class Steering:
    def __init__(self):
        self.sample = None
        self.error = self.rate = 0.

    def command(self, target, sample, target_distance):
        error = target.lateral / target.distance
        if self.sample is not None and sample > self.sample:
            raw_rate = (error - self.error) / (sample - self.sample)
            self.rate = .65 * self.rate + .35 * max(-.6, min(.6, raw_rate))
        self.sample, self.error = sample, error

        turn = 0.
        if abs(error) > tan(radians(4)):
            # The original controller uses lateral offset divided by depth and its change.
            output = 1.65 * error + .15 * self.rate
            magnitude = max(.12, min(MAX_YAW, output if error > 0 else -output))
            turn = magnitude if error > 0 else -magnitude
        distance_speed = min(MAX_LINEAR, max(0., .32 * (target.distance - target_distance)))
        forward = distance_speed * max(0., 1. - abs(error) / tan(radians(15)))
        message = Twist()
        message.linear.x, message.angular.z = forward, turn
        return message


def swept_obstacle(points, bounds, linear, angular):
    """Check the padded footprint over the next 1.5 seconds of an arc."""
    rear, front, right, left = bounds
    pad = .012
    radius = hypot(max(front, -rear) + pad, max(left, -right) + pad) + abs(linear) * 1.5
    candidates = [(x, y) for x, y in points if x * x + y * y <= radius * radius]
    for sample in range(16):
        time = sample * .1
        angle = angular * time
        c, s = cos(angle), sin(angle)
        if abs(angular) < 1e-6:
            dx, dy = linear * time, 0.
        else:
            dx, dy = linear * s / angular, linear * (1. - c) / angular
        if any(rear - pad <= c * (x - dx) + s * (y - dy) <= front + pad
               and right - pad <= -s * (x - dx) + c * (y - dy) <= left + pad for x, y in candidates):
            return True
    return False


class VoiceVelocityGate:
    """Accept commands from one voice session while the selector can own the chassis."""

    def __init__(self, node):
        self.node = node
        self.owner = None
        self.command = None
        self.received = None
        self.blocked = False
        self.available = node.create_publisher(Bool, VOICE_AVAILABLE, command_qos())
        self.subscription = node.create_subscription(TwistStamped, VOICE_COMMAND, self.receive, command_qos())

    def current_owner(self):
        endpoints = self.node.get_publishers_info_by_topic(VOICE_COMMAND)
        if len(endpoints) == 1:
            publisher = endpoints[0]
            if (publisher.node_name == 's100_voice_motion' and publisher.node_namespace == '/'
                    and publisher.topic_type == 'geometry_msgs/msg/TwistStamped' and any(publisher.endpoint_gid)
                    and publisher.qos_profile.durability == DurabilityPolicy.VOLATILE
                    and 0 < publisher.qos_profile.lifespan.nanoseconds <= COMMAND_NS):
                return tuple(publisher.endpoint_gid)
        return None

    def update_owner(self):
        owner = self.current_owner()
        if owner != self.owner:
            if self.received is not None:
                self.blocked = True
            self.command = self.received = None
            # A temporary loss of discovery must not rearm an interrupted publisher.
            if owner is not None:
                self.blocked = False
                self.owner = owner
        return owner is not None

    def clear_chassis_path(self):
        publishers = self.node.get_publishers_info_by_topic(BASE_COMMAND)
        subscribers = self.node.get_subscriptions_info_by_topic(BASE_COMMAND)
        return (len(publishers) == 1 and publishers[0].node_name == SELECTOR_NODE
                and publishers[0].node_namespace == '/'
                and any(item.node_name == 'wheeltec_robot' and item.node_namespace == '/' for item in subscribers))

    def receive(self, message):
        if not self.update_owner() or self.blocked:
            return
        stamp = message.header.stamp
        sent = stamp.sec * 1_000_000_000 + stamp.nanosec
        now = self.node.get_clock().now().nanoseconds
        linear, angular = message.twist.linear, message.twist.angular
        if (message.header.frame_id != BASE_FRAME or not 0 <= now - sent < COMMAND_NS
                or (self.received is not None and not 0 <= now - self.received < COMMAND_NS)
                or not 0. <= linear.x <= MAX_LINEAR or not -MAX_YAW <= angular.z <= MAX_YAW
                or any(value != 0. for value in (linear.y, linear.z, angular.x, angular.y))):
            self.command = None
            self.blocked = True
            return
        if self.received is not None and sent <= self.received:
            return
        self.command = message.twist
        self.received = sent

    def select(self, busy):
        present = self.update_owner()
        age = None if self.received is None else self.node.get_clock().now().nanoseconds - self.received
        safe = present and not busy and self.clear_chassis_path()
        if self.received is not None and (not safe or not 0 <= age < COMMAND_NS):
            self.blocked = True
            self.command = None
        available = safe and not self.blocked
        self.available.publish(Bool(data=available))
        return self.command if available else None
