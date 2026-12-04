"""S100 navigation and independent stopped-pose checks."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
from pathlib import Path
from time import monotonic

import rclpy
from action_msgs.msg import GoalStatus, GoalStatusArray
from action_msgs.srv import CancelGoal
from geometry_msgs.msg import PoseStamped, Twist
from nav2_msgs.action import NavigateThroughPoses, NavigateToPose
from nav_msgs.msg import Odometry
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

from .telemetry import BASE_FRAME, MAP_FRAME, ODOM_TOPIC, yaw


PARKING = (0.0368, 0.0176, -0.3271)
RGB_TOPIC = "/camera/color/image_raw"
BASE_VELOCITY_TOPIC = "/homeguard_drive/base_velocity"
THROUGH_POSES_TREE = Path(__file__).with_name("navigate_through_poses.xml")
DEFAULT_RGB_SIZE = (640, 480)
MAX_GOAL_YAW_ERROR = 0.25
ACTIVE = {GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING}
TERMINAL = {GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED, GoalStatus.STATUS_ABORTED}


@dataclass(frozen=True)
class Settled:
    stamp_ns: int
    pose: tuple
    wheel_samples: int


class NavigationError(RuntimeError):
    pass


class CaptureTimeout(NavigationError):
    pass


def verify_goal_heading(actual_yaw, target_yaw):
    error = abs(math.remainder(actual_yaw - target_yaw, math.tau))
    if not error <= MAX_GOAL_YAW_ERROR:
        raise NavigationError(
            f"实测朝向偏离目标 {math.degrees(error):.1f}°（允许 {math.degrees(MAX_GOAL_YAW_ERROR):.1f}°）"
        )


class Navigation:
    GOAL_TIMEOUT = 90

    def __init__(self, cancelled, event):
        self.cancelled = cancelled
        self.event = event
        self.context = Context()
        self.node = self.executor = self.listener = self.action = self.through_action = None
        self.odom = self.image = None
        self.moving_frame = self.moving_tick = None
        self.moving_rgb_stats = None
        self.in_transit = False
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
            # Match the native Astra receiver. Keep only the latest frame so
            # a slow inspection consumer cannot build a queue of stale RGB.
            rgb_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE)
            self.node.create_subscription(Image, RGB_TOPIC, self._frame, rgb_qos)
            for name in ("navigate_to_pose", "navigate_through_poses", "follow_waypoints"):
                self.node.create_subscription(
                    GoalStatusArray, f"/{name}/_action/status", lambda msg, topic=name: self._status(topic, msg),
                    QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        except BaseException:
            self.close()
            raise

    def _wheel(self, msg):
        t = msg.twist.twist
        self.odom = (Time.from_msg(msg.header.stamp).nanoseconds, math.hypot(t.linear.x, t.linear.y),
                     abs(t.angular.z))
        if self.in_transit and math.isfinite(t.linear.x):
            self.leg_wheel_samples.append(abs(t.linear.x))

    def _velocity_command(self, msg):
        if self.in_transit and math.isfinite(msg.linear.x):
            self.leg_command_samples.append(abs(msg.linear.x))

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
            command_peak = max(self.leg_command_samples, default=None)
            self.event("leg_speed_measured", leg=leg, goal_uuid=goal_uuid, source=ODOM_TOPIC,
                       peak_linear_mps=round(max(self.leg_wheel_samples), 3),
                       wheel_sample_count=len(self.leg_wheel_samples), command_source=BASE_VELOCITY_TOPIC,
                       command_peak_mps=round(command_peak, 3) if command_peak is not None else None,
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
        self.wait_stopped(interruptible=True, max_tf_age=.6)

    def navigate(self, target, leg, *, behavior_tree=""):
        self._confirm_departure()
        goal = NavigateToPose.Goal(pose=self._goal_pose(target), behavior_tree=behavior_tree)
        return self._navigate(self.action, "/navigate_to_pose", goal, target, leg)

    def navigate_through(self, targets, leg, *, behavior_tree="", feedback=None):
        if not targets:
            raise NavigationError("多目标导航至少需要一个目标")
        tree = behavior_tree or str(THROUGH_POSES_TREE.resolve(strict=True))
        self._confirm_departure()
        goal = NavigateThroughPoses.Goal(poses=[self._goal_pose(target) for target in targets],
                                         behavior_tree=tree)
        return self._navigate(self.through_action, "/navigate_through_poses", goal, targets[-1], leg,
                              points=targets, feedback=feedback)

    def _goal_pose(self, target):
        pose = PoseStamped()
        pose.header.frame_id = MAP_FRAME
        pose.header.stamp = self.node.get_clock().now().to_msg()
        pose.pose.position.x, pose.pose.position.y = target[:2]
        pose.pose.orientation.z = math.sin(target[2] / 2)
        pose.pose.orientation.w = math.cos(target[2] / 2)
        return pose

    def _navigate(self, action, action_name, goal, target, leg, *, points=(), feedback=None):
        if self.cancelled.is_set() or any(self.active_goals.values()):
            raise NavigationError("任务已取消或已有活动导航目标")
        uid = uuid4()
        extra = {"through_poses": points} if points else {}
        if goal.behavior_tree:
            extra["behavior_tree"] = goal.behavior_tree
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
            if self.moving_tick is not None:
                self.moving_tick()
            if result.done():
                return True
            if self.odom is None or not 0 <= self.node.get_clock().now().nanoseconds - self.odom[0] <= 0.4e9:
                raise NavigationError("行驶中的轮速数据失联")
            try:
                self.pose()
            except TransformException as exc:
                raise NavigationError("行驶中的定位 TF 失联") from exc
            return False

        try:
            self.event("goal_accepted", leg=leg, goal_uuid=str(uid))
            self.leg_wheel_samples.clear()
            self.leg_command_samples.clear()
            self.in_transit = True
            try:
                self._wait(goal_finished, self.GOAL_TIMEOUT * max(1, len(points)), "导航超时", interruptible=True)
            finally:
                self.in_transit = False
                self._log_leg_speed(leg, str(uid))
        except Exception as exc:
            try:
                self.event("cancel_requested", leg=leg, goal_uuid=str(uid), reason=str(exc))
            finally:
                try:
                    self._future(handle.cancel_goal_async(), 4, "未收到取消回执")
                except Exception as cancel_error:
                    self.event("cancel_receipt_unconfirmed", leg=leg, goal_uuid=str(uid), reason=str(cancel_error))
                terminal = self._future(result, 6, "未收到导航终态，需现场检查停车")
                self._confirm_terminal_stop(terminal.status, leg, str(uid))
            raise NavigationError(str(exc)) from exc
        status = result.result().status
        stop = self._confirm_terminal_stop(status, leg, str(uid))
        if status != GoalStatus.STATUS_SUCCEEDED:
            raise NavigationError(f"导航动作结束，状态 {status}")
        if self.cancelled.is_set():
            raise NavigationError("任务已取消，轮速停稳已确认")
        verify_goal_heading(stop.pose[2], target[2])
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
