"""S100 navigation and independent stopped-pose checks."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
from pathlib import Path
from time import monotonic

import rclpy
from action_msgs.msg import GoalStatus, GoalStatusArray
from action_msgs.srv import CancelGoal
from builtin_interfaces.msg import Duration
from geometry_msgs.msg import PoseStamped, Twist
from nav2_msgs.action import ComputePathThroughPoses, ComputePathToPose, NavigateThroughPoses, NavigateToPose, Spin
from nav_msgs.msg import Odometry, Path as NavigationPath
from rcl_interfaces.srv import GetParameters
from rclpy.action import ActionClient
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from rclpy.signals import SignalHandlerOptions
from rclpy.time import Time
from sensor_msgs.msg import Image
from tf2_ros import Buffer, TransformException, TransformListener
from unique_identifier_msgs.msg import UUID
from uuid import uuid4

from .heading_correction import HeadingClearance, SPIN_ACTION
from .telemetry import BASE_FRAME, MAP_FRAME, ODOM_TOPIC, yaw


PARKING = (0.0368, 0.0176, -0.3271)
RGB_TOPIC = "/camera/color/image_raw"
BASE_VELOCITY_TOPIC = "/homeguard_drive/base_velocity"
THROUGH_POSES_TREE = Path(__file__).with_name("navigate_through_poses.xml")
REAPPROACH_TREE = Path(__file__).with_name("patrol_reapproach.xml")
DEFAULT_RGB_SIZE = (640, 480)
MAX_GOAL_YAW_ERROR = 0.25
MAX_HEADING_CORRECTION = math.radians(25)
HEADING_POSITION_TOLERANCE = 0.15
MAX_REAPPROACH_DISTANCE = 0.50
REAPPROACH_TIMEOUT = 20
ARRIVAL_REAPPROACH_TIMEOUT = 25
ARRIVAL_REAPPROACH_RETRIES = 5
ARRIVAL_REAPPROACH_TREE = Path(__file__).with_name("arrival_reapproach_once.xml")
HEADING_SPIN_SECONDS = 5
ACTIVE = {GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING}
TERMINAL = {GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED, GoalStatus.STATUS_ABORTED}


@dataclass(frozen=True)
class Settled:
    stamp_ns: int
    pose: tuple
    wheel_samples: int


class NavigationError(RuntimeError):
    pass


class DepartureObstructed(NavigationError):
    pass


class DepartureMotionDetected(NavigationError):
    pass


def departure_arcs(angle):
    """Try the two full turns first, then the arcs that leave least error."""
    full = (angle, angle-math.copysign(math.tau, angle))
    yield from full
    # Shortening either full turn by the same amount leaves the same error.
    step = math.radians(30)
    residual = step
    while residual <= abs(angle)-step+1e-9:
        for arc in full:
            amount = abs(arc) - residual
            if amount >= step-1e-9:
                yield math.copysign(amount, arc)
        residual += step


class ReverseTravel:
    """Measure confirmed reverse intervals from consecutive stamped wheel samples."""
    def __init__(self):
        self.last = None
        self.streak = self.longest = self.distance = 0.

    def observe(self, stamp, vx):
        if self.last is not None:
            old_stamp, old_vx = self.last
            dt = (stamp-old_stamp)*1e-9
            if 0 < dt <= .25 and max(old_vx, vx) < -.015:
                self.streak += dt
                self.longest = max(self.longest, self.streak)
                self.distance += -.5*(old_vx+vx)*dt
            else:
                self.streak = 0.
        self.last = stamp, vx


class TurnWheelMotion:
    """Wheel evidence from before a spin through cancellation and confirmed standstill."""

    def __init__(self, odom):
        self.stamp, self.speed, _ = odom
        self.travel = self.fast_seconds = self.longest_fast = 0.
        self.peak = self.speed
        self.continuous = math.isfinite(self.speed)

    def observe(self, stamp, speed):
        dt = (stamp - self.stamp) * 1e-9
        if dt == 0:
            return
        if dt < 0 or dt > .4 or not math.isfinite(speed):
            self.continuous = False
            return
        self.travel += .5 * (self.speed + speed) * dt
        self.fast_seconds = self.fast_seconds + dt if speed > .03 else 0.
        self.longest_fast = max(self.longest_fast, self.fast_seconds)
        self.peak = max(self.peak, speed)
        self.stamp, self.speed = stamp, speed

    def minor_motion(self):
        return self.continuous and self.travel <= .025 and self.longest_fast < .20 and self.peak <= .08


class ActionAborted(NavigationError):
    pass


class ReapproachTimeout(NavigationError):
    pass


class ReapproachIncomplete(NavigationError):
    """A confirmed, stationary attempt still outside the inspection tolerance."""


class CaptureTimeout(NavigationError):
    pass


class HeadingOutsideTolerance(NavigationError):
    pass


def verify_goal_heading(actual_yaw, target_yaw):
    error = abs(math.remainder(actual_yaw - target_yaw, math.tau))
    if not math.isfinite(error):
        raise NavigationError("实测朝向无效")
    if error > MAX_GOAL_YAW_ERROR:
        raise HeadingOutsideTolerance(
            f"实测朝向偏离目标 {math.degrees(error):.1f}°（允许 {math.degrees(MAX_GOAL_YAW_ERROR):.1f}°）"
        )


def departure_turn(path, pose, min_angle=math.radians(120)):
    """Measure the initial route direction at up to 1.2 m of path length."""
    if path.header.frame_id != MAP_FRAME or not path.poses:
        return None
    x, y, heading = pose
    previous = path.poses[0].pose.position
    if math.hypot(previous.x - x, previous.y - y) > 0.25:
        return None
    remaining = 1.2
    px, py = previous.x, previous.y
    for stamped in path.poses[1:]:
        point = stamped.pose.position
        dx, dy = point.x - px, point.y - py
        distance = math.hypot(dx, dy)
        if not math.isfinite(distance):
            return None
        if distance >= remaining:
            px += dx * remaining / distance
            py += dy * remaining / distance
            break
        px, py = point.x, point.y
        remaining -= distance
    if not math.isfinite(px + py) or math.hypot(px - x, py - y) < 0.35:
        return None
    angle = math.remainder(math.atan2(py - y, px - x) - heading, math.tau)
    return angle if abs(angle) >= min_angle else None


class Navigation:
    GOAL_TIMEOUT = 90

    def __init__(self, cancelled, event):
        self.cancelled = cancelled
        self.event = event
        self.context = Context()
        self.node = self.executor = self.listener = self.action = self.through_action = None
        self.odom = self.image = None
        self.turn_wheels = None
        self.retreat_trail = None
        self.latest_plan = None
        self.angular_command = self.wheel_yaw_rate = None
        self.moving_frame = self.moving_tick = None
        self.moving_rgb_stats = None
        self.in_transit = False
        self.leg_reverse = ReverseTravel()
        self.leg_wheel_samples = []
        self.leg_command_samples = []
        self.rgb_input_size = DEFAULT_RGB_SIZE
        self.active_goals = {}
        rclpy.init(args=[], context=self.context, signal_handler_options=SignalHandlerOptions.NO)
        try:
            self.node = rclpy.create_node("homeguard_phase2_mission", context=self.context,
                                          enable_rosout=False, start_parameter_services=False)
            self.executor = SingleThreadedExecutor(context=self.context)
            self.executor.add_node(self.node)
            self.tf = Buffer()
            self.listener = TransformListener(self.tf, self.node, spin_thread=False)
            self.action = ActionClient(self.node, NavigateToPose, "/navigate_to_pose")
            self.through_action = ActionClient(self.node, NavigateThroughPoses, "/navigate_through_poses")
            self.node.create_subscription(Odometry, ODOM_TOPIC, self._wheel, qos_profile_sensor_data)
            self.node.create_subscription(Twist, BASE_VELOCITY_TOPIC, self._velocity_command, qos_profile_sensor_data)
            self.node.create_subscription(NavigationPath, "/plan", self._plan, qos_profile_sensor_data)
            # Match the native Astra receiver. Keep only the latest frame so
            # a slow inspection consumer cannot build a queue of stale RGB.
            rgb_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE)
            self.node.create_subscription(Image, RGB_TOPIC, self._frame, rgb_qos)
            for name in ("navigate_to_pose", "navigate_through_poses", "follow_waypoints", SPIN_ACTION[1:], "spin"):
                self.node.create_subscription(
                    GoalStatusArray, f"/{name}/_action/status", lambda msg, *, topic=name: self._status(topic, msg),
                    QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        except BaseException:
            self.close()
            raise

    def _wheel(self, msg):
        t = msg.twist.twist
        self.wheel_vx = t.linear.x
        self.odom = (Time.from_msg(msg.header.stamp).nanoseconds, math.hypot(t.linear.x, t.linear.y),
                     abs(t.angular.z))
        if self.turn_wheels is not None:
            self.turn_wheels.observe(self.odom[0], self.odom[1])
        self.wheel_yaw_rate = t.angular.z if math.isfinite(t.angular.z) else None
        if self.in_transit and math.isfinite(t.linear.x):
            self.leg_wheel_samples.append(t.linear.x)
            self.leg_reverse.observe(self.odom[0], t.linear.x)

    def _velocity_command(self, msg):
        if math.isfinite(msg.angular.z):
            self.angular_command = self.node.get_clock().now().nanoseconds, msg.angular.z
        if self.in_transit and math.isfinite(msg.linear.x):
            self.leg_command_samples.append(msg.linear.x)

    def _plan(self, msg):
        if msg.poses and msg.header.frame_id == MAP_FRAME:
            last = msg.poses[-1].pose
            self.latest_plan = (Time.from_msg(msg.header.stamp).nanoseconds, yaw(last.orientation))

    def _frame(self, msg):
        size_ok = (msg.width, msg.height) == self.rgb_input_size
        if size_ok:
            self.image = msg
        if not self.in_transit or self.moving_frame is None:
            return
        stats = self.moving_rgb_stats
        if stats is not None:
            stats["received"] = stats.get("received", 0) + 1
        stamp = Time.from_msg(msg.header.stamp).nanoseconds
        reason = self._moving_frame_reason(stamp, size_ok)
        if stats is not None:
            stats[reason] = stats.get(reason, 0) + 1
        if reason == "offered":
            self.moving_frame(msg, stamp)

    def _moving_frame_reason(self, stamp, size_ok):
        if not size_ok:
            return "wrong_size"
        if self.cancelled.is_set():
            return "cancelled"
        if self.odom is None:
            return "missing_odom"
        now = self.node.get_clock().now().nanoseconds
        wheel_stamp, linear, angular = self.odom
        if not 0 <= now - stamp <= 450_000_000:
            return "rgb_time_invalid"
        if not 0 <= now - wheel_stamp <= 400_000_000:
            return "odom_time_invalid"
        if abs(wheel_stamp - stamp) > 350_000_000:
            return "rgb_odom_unsynced"
        if not (linear > .02 or angular > .04):
            return "below_motion_threshold"
        return "offered"

    def moving_frame_pose(self, stamp_ns):
        try:
            return self.pose(Time(nanoseconds=stamp_ns, clock_type=self.node.get_clock().clock_type))
        except (TransformException, NavigationError):
            return None

    def set_rgb_input_size(self, size):
        self.rgb_input_size = size
        self.image = None

    def _status(self, topic, msg):
        self.active_goals[topic] = any(goal.status in ACTIVE for goal in msg.status_list)

    def _wait(self, ready, seconds, message, *, interruptible=False, timeout_error=NavigationError):
        deadline = monotonic() + seconds
        while self.context.ok() and monotonic() < deadline:
            if interruptible and self.cancelled.is_set():
                raise NavigationError("已取消，未开始下一动作")
            value = ready()
            if value is not None and value is not False:
                return value
            self.executor.spin_once(timeout_sec=0.05)
        raise timeout_error(message)

    def while_receiving(self, operation):
        """Run synchronous vision work while this thread continues receiving ROS data."""
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="homeguard-vision-prepare") as worker:
            future = worker.submit(operation)
            while not future.done() and self.context.ok():
                self.executor.spin_once(timeout_sec=.05)
            return future.result()

    def _future(self, future, seconds, message):
        self._wait(future.done, seconds, message)
        return future.result()

    def _param(self, target, name):
        client = self.node.create_client(GetParameters, target + "/get_parameters")
        try:
            self._wait(client.service_is_ready, 3, f"{target} 参数服务不可用")
            result = self._future(client.call_async(GetParameters.Request(names=[name])),
                                  3, f"无法读取 {target} {name}")
            if not result.values:
                raise NavigationError(f"缺少配置 {name}")
            return result.values[0]
        finally:
            self.node.destroy_client(client)

    def _log_leg_speed(self, leg, goal_uuid):
        if self.leg_wheel_samples:
            command_peak = max(map(abs, self.leg_command_samples), default=None)
            self.event("leg_speed_measured", leg=leg, goal_uuid=goal_uuid, source=ODOM_TOPIC,
                       peak_linear_mps=round(max(map(abs, self.leg_wheel_samples)), 3),
                       wheel_sample_count=len(self.leg_wheel_samples), command_source=BASE_VELOCITY_TOPIC,
                       command_peak_mps=round(command_peak, 3) if command_peak is not None else None,
                       longest_reverse_s=round(self.leg_reverse.longest, 2),
                       reverse_distance_m=round(self.leg_reverse.distance, 3),
                       peak_reverse_mps=round(-min(0., min(self.leg_wheel_samples)), 3),
                       command_reverse_peak_mps=round(-min(0., min(self.leg_command_samples)), 3)
                       if self.leg_command_samples else None,
                       command_sample_count=len(self.leg_command_samples))

    def pose(self, time=None, *, max_age=1.0):
        transform = self.tf.lookup_transform(MAP_FRAME, BASE_FRAME, time or Time())
        stamp = Time.from_msg(transform.header.stamp).nanoseconds
        if not -1.5e9 <= self.node.get_clock().now().nanoseconds - stamp <= max_age * 1e9:
            raise NavigationError("定位 TF 数据过期")
        t = transform.transform
        pose = (t.translation.x, t.translation.y, yaw(t.rotation))
        if not all(map(math.isfinite, pose)):
            raise NavigationError("定位 TF 无有效位姿")
        return pose

    def preflight(self, *, require_camera=True):
        if require_camera and self.retreat_trail is None:
            from .departure_retreat import RecentTrail
            self.retreat_trail = RecentTrail(self)
        port = self._param("/wheeltec_robot", "usart_port_name").string_value
        if port != "/dev/wheeltec_controller":
            raise NavigationError("底盘当前是串口只读观测，实车巡检不可用")
        self._wait(self.action.server_is_ready, 5, "Nav2 未就绪", interruptible=True)
        self._wait(self.through_action.server_is_ready, 5, "Nav2 多目标导航未就绪", interruptible=True)
        if require_camera:
            width, height = self.rgb_input_size
            self._wait(lambda: self.image, 3, f"未取得 {width}×{height} 相机数据", interruptible=True)
        return self.wait_stopped()

    def wait_stopped(self, *, interruptible=False, max_tf_age=1.0):
        after = self.node.get_clock().now().nanoseconds
        start = last = samples = 0

        def settled():
            nonlocal start, last, samples
            if self.odom is None:
                return None
            stamp, linear, angular = self.odom
            now = self.node.get_clock().now().nanoseconds
            if not 0 <= now - stamp <= 0.4e9:
                start = samples = 0
                return None
            if stamp <= max(after, last):
                return None
            if last and stamp - last > 0.25e9:
                start = samples = 0
            last = stamp
            if not (linear <= 0.01 and angular <= 0.01):
                start = samples = 0
                return None
            start = start or stamp
            samples += 1
            if samples < 5 or stamp - start < 0.6e9:
                return None
            try:
                pose = self.pose(max_age=max_tf_age)
            except (TransformException, NavigationError):
                return None
            return Settled(stamp, pose, samples)

        return self._wait(settled, 8, "未确认新鲜轮速停稳及定位，需现场检查",
                          interruptible=interruptible)

    def _confirm_departure(self):
        if self.cancelled.is_set() or any(self.active_goals.values()):
            raise NavigationError("任务已取消或已有活动导航目标")
        return self.wait_stopped(interruptible=True, max_tf_age=.6)

    def default_pose_tree(self):
        path = self._param("/bt_navigator", "default_nav_to_pose_bt_xml").string_value
        if not path or not Path(path).is_file():
            raise NavigationError("未找到 Nav2 的单目标导航行为树")
        return Path(path)

    def _departure_path(self, targets):
        poses = [self._goal_pose(target) for target in targets]
        if len(poses) == 1:
            action_type, name = ComputePathToPose, "/compute_path_to_pose"
            goal = action_type.Goal(goal=poses[0], planner_id="GridBased")
        else:
            action_type, name = ComputePathThroughPoses, "/compute_path_through_poses"
            goal = action_type.Goal(goals=poses, planner_id="GridBased")
        client = ActionClient(self.node, action_type, name)
        try:
            self._wait(client.server_is_ready, 2, "路径预规划服务不可用", interruptible=True)
            handle = self._future(client.send_goal_async(goal), 3, "预规划未应答")
            if not handle.accepted:
                raise NavigationError("预规划请求未接纳")
            result = handle.get_result_async()
            try:
                self._wait(result.done, 4, "路径预规划超时", interruptible=True)
            except NavigationError:
                handle.cancel_goal_async()
                raise
            outcome = result.result()
            if outcome.status != GoalStatus.STATUS_SUCCEEDED or not outcome.result.path.poses:
                raise NavigationError("未取得可行路径")
            return outcome.result.path
        finally:
            client.destroy()

    def _align_departure(self, targets, leg, stopped, *, after_retreat=False):
        # The outbound through-poses tree drops already reached vias within 0.7 m.
        while len(targets) > 1 and self._position_error(stopped.pose, targets[0]) <= 0.7:
            targets = targets[1:]
        try:
            path = self._departure_path(targets)
        except NavigationError as exc:
            if self.cancelled.is_set():
                raise
            self.event("departure_turn_skipped", leg=leg, reason=str(exc))
            return

        minimum = MAX_GOAL_YAW_ERROR if after_retreat else math.radians(120)
        if departure_turn(path, stopped.pose, minimum) is None:
            return
        spin_action = "/spin" if after_retreat else SPIN_ACTION
        client = ActionClient(self.node, Spin, spin_action)
        clearance = HeadingClearance(self.node, self.tf)
        try:
            if not client.wait_for_server(timeout_sec=1.):
                self.event("departure_turn_skipped", leg=leg, reason="低速旋转服务不可用")
                return
            stopped = self._confirm_departure()
            angle = departure_turn(path, stopped.pose, minimum)
            if angle is None:
                return

            requested_angle = angle
            def ready():
                for candidate in departure_arcs(requested_angle):
                    state, reason = clearance.clearance(candidate)
                    if state is None:
                        return None
                    if state:
                        return candidate, ""
                return None, reason

            try:
                angle, reason = self._wait(ready, 2, "未取得新鲜旋转净空", interruptible=True)
            except NavigationError as exc:
                if self.cancelled.is_set():
                    raise
                self.event("departure_turn_skipped", leg=leg, reason=str(exc))
                return
            can_retreat = not after_retreat and getattr(self, "retreat_trail", None) is not None
            if can_retreat:
                from .departure_retreat import try_retreat
                if try_retreat(self, clearance, requested_angle, leg):
                    return self._align_departure(targets, leg, self._confirm_departure(), after_retreat=True)
            if angle is None:
                self.event("departure_turn_skipped", leg=leg, reason=reason)
                return

            progress = 0.
            def feedback(message):
                nonlocal progress
                traveled = message.feedback.angular_distance_traveled
                if math.isfinite(traveled):
                    progress = max(0., traveled * math.copysign(1., angle))

            wheels = TurnWheelMotion(self.odom)
            max_shift = 0.

            def guard(pose):
                nonlocal max_shift
                if any(v for k, v in self.active_goals.items() if k != spin_action[1:]):
                    raise NavigationError("出发转向期间发现其他活动目标")
                if not wheels.continuous:
                    raise NavigationError("出发转向期间轮速采样不连续")
                shift = self._position_error(pose, stopped.pose)
                max_shift = max(max_shift, shift)
                if wheels.peak > .03 or wheels.travel > .10 or shift > .10:
                    self.event("departure_motion_guard", leg=leg, pose=pose, map_shift_m=round(shift, 3),
                               wheel_peak_mps=round(wheels.peak, 3), wheel_travel_m=round(wheels.travel, 3))
                    raise DepartureMotionDetected("出发转向位置或轮速越限，已请求停车")
                # Always include a short braking arc at the end of the commanded turn.
                remaining = math.copysign(max(.07, abs(angle) - progress), angle)
                clear, reason = clearance.clearance(remaining)
                if clear is None:
                    raise NavigationError(reason)
                if not clear:
                    raise DepartureObstructed(reason)

            seconds = math.ceil(abs(angle) / 0.16) + 4
            goal = Spin.Goal(target_yaw=angle, time_allowance=Duration(sec=seconds))
            target = (*stopped.pose[:2], math.remainder(stopped.pose[2] + angle, math.tau))
            details = dict(turn_deg=round(math.degrees(angle), 1),
                           requested_deg=round(math.degrees(requested_angle), 1))
            self.event("departure_turn_started", leg=leg, pose=stopped.pose, **details)
            self.turn_wheels = wheels
            try:
                end = self._run_action(client, spin_action, goal, target, leg + "_departure",
                                       seconds + 2, "出发转向超时", extra=details, motion_guard=guard, feedback=feedback)
            except DepartureMotionDetected:
                # _run_action already canceled the spin, observed a terminal result and
                # confirmed stationary wheels. Check that localization and sensors settled too.
                first_pose = self.pose(max_age=.6)
                settled = self._confirm_departure()
                def fresh_inputs():
                    state, why = clearance.clearance()
                    return (state, why) if state is not None else None
                _, reason = self._wait(fresh_inputs, 2, "预转已停稳，但未恢复新鲜雷达或代价地图",
                                       interruptible=True)
                shift = self._position_error(settled.pose, stopped.pose)
                stable = (self._position_error(first_pose, settled.pose) <= .04
                          and abs(math.remainder(first_pose[2] - settled.pose[2], math.tau)) <= .08)
                resume = wheels.minor_motion() and max(max_shift, shift) <= .25 and stable
                self.event("departure_motion_review", leg=leg, resume=resume, map_shift_m=round(shift, 3),
                           wheel_travel_m=round(wheels.travel, 3), wheel_peak_mps=round(wheels.peak, 3),
                           overspeed_seconds=round(wheels.longest_fast, 3), continuous=wheels.continuous,
                           stable_pose=stable, clearance_reason=reason)
                if not resume:
                    raise NavigationError("预转停车后仍无法排除底盘平移或定位异常，请现场检查")
                self.event("departure_turn_skipped", leg=leg, reason="预转已停稳，轮速和定位复核通过，重新规划")
                return
            except (DepartureObstructed, ActionAborted) as exc:
                # Both cases propagate only after the action is terminal and wheels are stopped.
                if can_retreat and isinstance(exc, DepartureObstructed):
                    latest = self._confirm_departure()
                    residual = math.remainder(stopped.pose[2]+requested_angle-latest.pose[2], math.tau)
                    if abs(residual) > MAX_GOAL_YAW_ERROR and try_retreat(self, clearance, residual, leg):
                        return self._align_departure(targets, leg, self._confirm_departure(), after_retreat=True)
                self.event("departure_turn_skipped", leg=leg, reason=str(exc))
                return
            error = math.degrees(math.remainder(target[2] - end.pose[2], math.tau))
            self.event("departure_turn_completed", leg=leg, pose=end.pose, error_deg=round(error, 1))
        finally:
            self.turn_wheels = None
            clearance.close()
            client.destroy()

    def navigate(self, target, leg, *, behavior_tree="", correct_heading=False, align_departure=True):
        stopped = self._confirm_departure()
        if correct_heading and align_departure:
            self._align_departure([target], leg, stopped)
        goal = NavigateToPose.Goal(pose=self._goal_pose(target), behavior_tree=behavior_tree)
        return self._navigate(self.action, "/navigate_to_pose", goal, target, leg, correct_heading=correct_heading)

    def navigate_corner(self, target, leg, *, guide, behavior_tree):
        targets = (guide, target)
        self._confirm_departure()
        try:
            self._departure_path(targets)
        except NavigationError as exc:
            if self.cancelled.is_set():
                raise
            self.event("corner_guide_unavailable", leg=leg, guide=guide, reason=str(exc))
            return self.navigate(target, leg, correct_heading=True)

        self.event("corner_guide_started", leg=leg, guide=guide, target=target)
        try:
            return self.navigate_through(targets, leg, behavior_tree=behavior_tree,
                                         correct_heading=True, timeout=self.GOAL_TIMEOUT)
        except ActionAborted:
            # An aborted Nav2 goal is terminal and _run_action has confirmed standstill.
            # Only retry an ordinary route if a fresh plan from here actually exists.
            self._confirm_departure()
            self._departure_path([target])
            self.event("corner_direct_retry", leg=leg, target=target)
            return self.navigate(target, leg, correct_heading=True, align_departure=False)

    def navigate_through(self, targets, leg, *, behavior_tree="", feedback=None, correct_heading=False,
                         timeout=None):
        if not targets:
            raise NavigationError("多目标导航至少需要一个目标")
        tree = behavior_tree or str(THROUGH_POSES_TREE.resolve(strict=True))
        stopped = self._confirm_departure()
        if correct_heading:
            self._align_departure(targets, leg, stopped)
        goal = NavigateThroughPoses.Goal(poses=[self._goal_pose(target) for target in targets],
                                         behavior_tree=tree)
        return self._navigate(self.through_action, "/navigate_through_poses", goal, targets[-1], leg,
                              points=targets, feedback=feedback, correct_heading=correct_heading, timeout=timeout)

    def _goal_pose(self, target):
        pose = PoseStamped()
        pose.header.frame_id = MAP_FRAME
        pose.header.stamp = self.node.get_clock().now().to_msg()
        pose.pose.position.x, pose.pose.position.y = target[:2]
        pose.pose.orientation.z = math.sin(target[2] / 2)
        pose.pose.orientation.w = math.cos(target[2] / 2)
        return pose

    def _navigate(self, action, action_name, goal, target, leg, *, points=(), feedback=None,
                  correct_heading=False, timeout=None):
        extra = {"through_poses": points} if points else {}
        if goal.behavior_tree:
            extra["behavior_tree"] = goal.behavior_tree
        if correct_heading:
            self.latest_plan = None
        stop = self._run_action(action, action_name, goal, target, leg,
                                timeout if timeout is not None else self.GOAL_TIMEOUT * max(1, len(points)), "导航超时",
                                extra=extra, feedback=feedback, log_navigation_pose=correct_heading)
        if correct_heading:
            return self._settle_inspection_arrival(stop, target, leg, arrival=True)
        verify_goal_heading(stop.pose[2], target[2])
        return stop

    @staticmethod
    def _position_error(pose, target):
        return math.hypot(pose[0] - target[0], pose[1] - target[1])

    def _reapproach(self, target, leg, *, arrival=False):
        retries = ARRIVAL_REAPPROACH_RETRIES if arrival else 0
        tree = ARRIVAL_REAPPROACH_TREE if arrival else REAPPROACH_TREE
        timeout = ARRIVAL_REAPPROACH_TIMEOUT if arrival else REAPPROACH_TIMEOUT
        try:
            for attempt in range(retries + 1):
                try:
                    return self._reapproach_once(target, leg, tree, timeout)
                except (ActionAborted, ReapproachIncomplete) as exc:
                    if attempt == retries:
                        raise
                    self.event("position_correction_retry", leg=leg, retry=attempt + 1,
                               max_retries=retries, timeout_s=timeout, reason=str(exc))
                    if self.cancelled.wait(1.0):
                        raise NavigationError("已取消，未开始下一动作") from exc
        except NavigationError as exc:
            self.event("position_correction_failed", leg=leg, reason=str(exc))
            raise NavigationError(f"巡检点位置调整未完成：{exc}") from exc

    def _reapproach_once(self, target, leg, tree, timeout):
        stopped = self._confirm_departure()
        distance = self._position_error(stopped.pose, target)
        if distance <= HEADING_POSITION_TOLERANCE:
            return stopped
        if distance > MAX_REAPPROACH_DISTANCE:
            raise NavigationError(f"停稳后距巡检点 {distance:.2f} 米，超出自动靠点范围")
        self.event("position_correction_started", leg=leg, pose=stopped.pose,
                   target=target, distance_m=round(distance, 3))
        behavior_tree = str(tree.resolve(strict=True))
        goal = NavigateToPose.Goal(pose=self._goal_pose(target), behavior_tree=behavior_tree)
        self.latest_plan = None
        stopped = self._run_action(self.action, "/navigate_to_pose", goal, target, leg + "_position",
                                   timeout, "重新靠点超时", timeout_error=ReapproachTimeout,
                                   extra={"behavior_tree": behavior_tree}, log_navigation_pose=True)
        distance = self._position_error(stopped.pose, target)
        if distance > HEADING_POSITION_TOLERANCE:
            raise ReapproachIncomplete(f"重新靠点后仍距巡检点 {distance:.2f} 米（允许 0.15 米）")
        self.event("position_correction_completed", leg=leg, pose=stopped.pose, target=target,
                   distance_m=round(distance, 3))
        return stopped

    def _settle_inspection_arrival(self, stop, target, leg, *, arrival=False):
        reapproached = self._position_error(stop.pose, target) > HEADING_POSITION_TOLERANCE
        if reapproached:
            stop = self._reapproach(target, leg, arrival=arrival)
        return self._correct_heading(stop, target, leg, reapproached=reapproached, arrival=arrival)

    def recover_capture_heading(self, target, leg):
        stopped = self._confirm_departure()
        return self._settle_inspection_arrival(stopped, target, leg)

    def _correct_heading(self, stop, target, leg, *, reapproached=False, arrival=False):
        angle = math.remainder(target[2] - stop.pose[2], math.tau)
        self.event("heading_checked", leg=leg, pose=stop.pose, target_yaw=target[2],
                   error_deg=round(math.degrees(angle), 2))
        if abs(angle) <= MAX_GOAL_YAW_ERROR:
            return stop
        if abs(angle) > MAX_HEADING_CORRECTION:
            verify_goal_heading(stop.pose[2], target[2])

        client = ActionClient(self.node, Spin, SPIN_ACTION)
        clearance = None
        try:
            self._wait(client.server_is_ready, 2, "低速补转服务不可用", interruptible=True)
            clearance = HeadingClearance(self.node, self.tf)

            def require_clearance(pose):
                if any(active for name, active in self.active_goals.items() if name != SPIN_ACTION[1:]):
                    raise NavigationError("发现其他活动导航目标，已停止补转")
                if not math.isfinite(self.odom[1]) or self.odom[1] > 0.03:
                    raise NavigationError("检测到车身平移，已停止补转")
                if self._position_error(pose, target) > HEADING_POSITION_TOLERANCE:
                    raise NavigationError("距离巡检点超过 0.15 米，无法在该位置补转")
                clear, reason = clearance.clearance()
                if not clear:
                    raise NavigationError(reason)

            latest = self._confirm_departure()
            if self._position_error(latest.pose, target) > HEADING_POSITION_TOLERANCE:
                if reapproached:
                    raise NavigationError("重新靠点后定位再次超出巡检点容差")
                latest = self._reapproach(target, leg, arrival=arrival)
            angle = math.remainder(target[2] - latest.pose[2], math.tau)
            if abs(angle) <= MAX_GOAL_YAW_ERROR:
                return latest
            if abs(angle) > MAX_HEADING_CORRECTION:
                verify_goal_heading(latest.pose[2], target[2])
            require_clearance(latest.pose)
            self.event("heading_correction_started", leg=leg, pose=latest.pose,
                       target_yaw=target[2], turn_deg=round(math.degrees(angle), 2))
            spin_goal = Spin.Goal(target_yaw=angle, time_allowance=Duration(sec=HEADING_SPIN_SECONDS))
            stop = self._run_action(client, SPIN_ACTION, spin_goal, target, leg + "_heading",
                                    HEADING_SPIN_SECONDS + 1, "低速补转超时",
                                    extra={"turn_deg": round(math.degrees(angle), 2)},
                                    motion_guard=require_clearance)
            if self._position_error(stop.pose, target) > HEADING_POSITION_TOLERANCE:
                raise NavigationError("补转后位置超出巡检点容差")
            verify_goal_heading(stop.pose[2], target[2])
            self.event("heading_correction_completed", leg=leg, pose=stop.pose, target_yaw=target[2],
                       error_deg=round(math.degrees(math.remainder(target[2] - stop.pose[2], math.tau)), 2))
            return stop
        except NavigationError as exc:
            self.event("heading_correction_failed", leg=leg, reason=str(exc))
            raise NavigationError(f"朝向补转未完成：{exc}") from exc
        finally:
            if clearance is not None:
                clearance.close()
            client.destroy()

    def _run_action(self, action, action_name, goal, target, leg, timeout, timeout_message, *, extra,
                    feedback=None, motion_guard=None, log_navigation_pose=False, timeout_error=NavigationError):
        if self.cancelled.is_set() or any(self.active_goals.values()):
            raise NavigationError("任务已取消或已有活动导航目标")
        uid = uuid4()
        self.event("goal_sent", leg=leg, goal_uuid=str(uid), target=target, **extra)
        goal_id = UUID(uuid=list(uid.bytes))
        pending = action.send_goal_async(goal, goal_uuid=goal_id, feedback_callback=feedback)
        try:
            handle = self._future(pending, 6, "未收到目标接纳回执，需现场检查停车")
        except NavigationError:
            # The action may have arrived even when its acknowledgement was lost.
            cancel_client = self.node.create_client(CancelGoal, action_name + "/_action/cancel_goal")
            try:
                self._wait(cancel_client.service_is_ready, 2, "取消服务不可用，需现场检查停车")
                request = CancelGoal.Request()
                request.goal_info.goal_id = goal_id
                self._future(cancel_client.call_async(request), 3, "未收到取消回执，需现场检查停车")
            finally:
                self.node.destroy_client(cancel_client)
            raise
        if not handle.accepted:
            self.event("goal_rejected", leg=leg, goal_uuid=str(uid))
            raise NavigationError("Nav2 拒绝目标")
        result = handle.get_result_async()

        def goal_finished():
            if motion_guard is None and self.moving_tick is not None:
                self.moving_tick()
            if result.done():
                return True
            if self.odom is None or not 0 <= self.node.get_clock().now().nanoseconds - self.odom[0] <= 0.4e9:
                raise NavigationError("行驶中的轮速数据失联")
            try:
                current = self.pose(max_age=.6 if motion_guard is not None else 1.)
            except TransformException as exc:
                raise NavigationError("行驶中的定位 TF 失联") from exc
            if motion_guard is not None:
                motion_guard(current)
            return False

        try:
            self.event("goal_accepted", leg=leg, goal_uuid=str(uid))
            self.leg_reverse = ReverseTravel()
            self.leg_wheel_samples.clear()
            self.leg_command_samples.clear()
            self.in_transit = motion_guard is None
            try:
                self._wait(goal_finished, timeout, timeout_message, interruptible=True, timeout_error=timeout_error)
            finally:
                self.in_transit = False
                self._log_leg_speed(leg, str(uid))
        except Exception as exc:
            try:
                self.event("cancel_requested", leg=leg, goal_uuid=str(uid), reason=str(exc))
            finally:
                try:
                    cancel_reply = self._future(handle.cancel_goal_async(), 4, "未收到取消回执")
                except Exception as cancel_error:
                    cancel_reply = None
                    self.event("cancel_receipt_unconfirmed", leg=leg, goal_uuid=str(uid), reason=str(cancel_error))
                terminal = self._future(result, 6, "未收到导航终态，需现场检查停车")
                self._confirm_terminal_stop(terminal.status, leg, str(uid))
            if (isinstance(exc, ReapproachTimeout) and terminal.status == GoalStatus.STATUS_CANCELED
                    and cancel_reply is not None and cancel_reply.return_code == CancelGoal.Response.ERROR_NONE
                    and any(bytes(g.goal_id.uuid) == uid.bytes for g in cancel_reply.goals_canceling)):
                # The stricter Nav2 action has ended. Re-evaluate the inspection
                # tolerance only from a fresh stationary pose with no active goal.
                stopped = self._confirm_departure()
                distance = self._position_error(stopped.pose, target)
                self.event("position_correction_timeout_review", leg=leg, pose=stopped.pose, target=target,
                           distance_m=round(distance, 3), within_position_tolerance=distance <= HEADING_POSITION_TOLERANCE)
                if (all(map(math.isfinite, stopped.pose)) and self.context.ok()
                        and not self.cancelled.is_set() and not any(self.active_goals.values())):
                    if distance <= HEADING_POSITION_TOLERANCE:
                        return stopped
                    raise ReapproachIncomplete(str(exc)) from exc
            if isinstance(exc, NavigationError):
                raise
            raise NavigationError(str(exc)) from exc
        status = result.result().status
        if log_navigation_pose and status == GoalStatus.STATUS_SUCCEEDED:
            try:
                current = self.pose()
            except (TransformException, NavigationError):
                current = None
            plan_stamp, plan_yaw = self.latest_plan or (None, None)
            self.event("navigation_success_pose", leg=leg, goal_uuid=str(uid), pose=current,
                       target_yaw=target[2], plan_end_yaw=plan_yaw, plan_stamp_ns=plan_stamp,
                       wheel_yaw_rate=self.wheel_yaw_rate, angular_command=self.angular_command)
        stop = self._confirm_terminal_stop(status, leg, str(uid))
        if status == GoalStatus.STATUS_ABORTED:
            raise ActionAborted(f"导航动作结束，状态 {status}")
        if status != GoalStatus.STATUS_SUCCEEDED:
            raise NavigationError(f"导航动作结束，状态 {status}")
        if self.cancelled.is_set():
            raise NavigationError("任务已取消，轮速停稳已确认")
        return stop

    def _confirm_terminal_stop(self, status, leg, goal_uuid):
        if status not in TERMINAL:
            raise NavigationError(f"未确认导航动作终态（状态 {status}），需现场检查停车")
        self.event("action_terminal", leg=leg, goal_uuid=goal_uuid, status=status)
        stop = self.wait_stopped()
        self.event("stop_confirmed", leg=leg, goal_uuid=goal_uuid, pose=stop.pose,
                   wheel_samples=stop.wheel_samples, stamp_ns=stop.stamp_ns)
        return stop

    def capture(self, stopped, *, after_ns=0, timeout=4):
        candidate = None

        def fresh_image():
            nonlocal candidate
            if self.image is None or self.odom is None:
                return None
            now = self.node.get_clock().now().nanoseconds
            wheel_stamp, linear, angular = self.odom
            if not 0 <= now - wheel_stamp <= 0.4e9 or not (linear <= 0.01 and angular <= 0.01):
                raise NavigationError("采集时轮速过期或车体离开停稳状态")
            if candidate is None:
                time = Time.from_msg(self.image.header.stamp)
                if time.nanoseconds <= max(stopped.stamp_ns, after_ns) or not 0 <= now - time.nanoseconds <= 0.75e9:
                    return None
                candidate = (self.image, time)
            image, time = candidate
            if now - time.nanoseconds > 0.75e9:
                candidate = None
                return None
            try:
                return image, self.pose(time)
            except (TransformException, NavigationError):
                return None

        return self._wait(fresh_image, timeout, "缺少停稳后的新帧或同一时刻 TF",
                          interruptible=True, timeout_error=CaptureTimeout)

    def close(self):
        if self.action is not None:
            self.action.destroy()
        if self.through_action is not None:
            self.through_action.destroy()
        if self.listener is not None:
            self.listener.unregister()
        if self.executor is not None:
            self.executor.shutdown()
        if self.node is not None:
            self.node.destroy_node()
        if self.context.ok():
            self.context.try_shutdown()
