"""ROS action and stop-confirmation adapters for mobile single-point navigation."""

import logging
from math import cos, isfinite, sin
from time import monotonic

from .rviz_topics import PREVIEW_NS
from .web_patrol_map import _project


LOG = logging.getLogger(__name__)
MAX_PATH_VERTICES = 1024


class UnconfirmedNavigation(RuntimeError):
    """The goal may still own motion, so its interlock must remain held."""


def _path_projection(grid, path):
    if path.header.frame_id != "map" or not path.poses:
        raise RuntimeError("规划未返回当前地图上的路线")
    vertices = []
    for pose in path.poses:
        position = pose.pose.position
        if (pose.header.frame_id not in ("", "map") or not isfinite(position.x) or not isfinite(position.y)
                or (vertex := _project(grid, position.x, position.y)) is None):
            raise RuntimeError("规划路线含无效位姿或超出当前地图范围")
        vertices.append(vertex)
    if len(vertices) <= MAX_PATH_VERTICES:
        return vertices
    last = len(vertices) - 1
    return [vertices[index * last // (MAX_PATH_VERTICES - 1)] for index in range(MAX_PATH_VERTICES)]


def _compute_path(grid, start, target, *, armed, cancelled):
    import rclpy
    from action_msgs.msg import GoalStatus
    from geometry_msgs.msg import PoseStamped
    from nav2_msgs.action import ComputePathToPose
    from rclpy.action import ActionClient
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.signals import SignalHandlerOptions

    context = Context()
    node = executor = client = handle = result = None
    rclpy.init(args=[], context=context, signal_handler_options=SignalHandlerOptions.NO)
    try:
        node = rclpy.create_node("homeguard_mobile_planner", context=context,
                                 enable_rosout=False, start_parameter_services=False)
        executor = SingleThreadedExecutor(context=context)
        executor.add_node(node)
        namespace = "" if armed else PREVIEW_NS
        client = ActionClient(node, ComputePathToPose, namespace + "/compute_path_to_pose")

        def wait(ready, seconds, message, *, interruptible=True):
            deadline = monotonic() + seconds
            while context.ok() and monotonic() < deadline:
                if interruptible and cancelled.is_set():
                    raise RuntimeError("路线预览已取消")
                if ready():
                    return
                executor.spin_once(timeout_sec=0.05)
            raise RuntimeError(message)

        def message_pose(pose):
            message = PoseStamped()
            message.header.frame_id = "map"
            message.header.stamp = node.get_clock().now().to_msg()
            message.pose.position.x, message.pose.position.y = pose[:2]
            message.pose.orientation.z = sin(pose[2] / 2)
            message.pose.orientation.w = cos(pose[2] / 2)
            return message

        wait(client.server_is_ready, 3, "车机路径规划服务尚未就绪")
        goal = ComputePathToPose.Goal(start=message_pose(start), goal=message_pose(target),
                                      use_start=True, planner_id="GridBased")
        pending = client.send_goal_async(goal)
        wait(pending.done, 3, "未收到路径规划接纳回执", interruptible=False)
        handle = pending.result()
        if not handle.accepted:
            raise RuntimeError("车机规划器拒绝了目标")
        result = handle.get_result_async()
        wait(result.done, 8, "车机路径规划超时")
        reply = result.result()
        if reply.status != GoalStatus.STATUS_SUCCEEDED:
            raise RuntimeError("当前代价地图没有可行路径")
        return _path_projection(grid, reply.result.path)
    finally:
        if handle is not None and handle.accepted and (result is None or not result.done()):
            try:
                cancellation = handle.cancel_goal_async()
                wait(cancellation.done, 1, "规划取消回执超时", interruptible=False)
            except Exception:
                LOG.warning("HOMEGUARD could not confirm pure planning cancellation", exc_info=True)
        if client is not None:
            client.destroy()
        if executor is not None:
            executor.shutdown()
        if node is not None:
            node.destroy_node()
        if context.ok():
            context.try_shutdown()


class NavigationCheck:
    def __init__(self, cancelled, verify):
        self.cancelled = cancelled
        self.verify = verify
        self.error = None
        self.next_check = 0.0

    def is_set(self):
        # The planner and deployed supervisor check this on their executor thread.
        if self.cancelled.is_set() or self.error is not None:
            return True
        now = monotonic()
        if now >= self.next_check:
            self.next_check = now + 0.2
            try:
                self.verify()
            except (ValueError, RuntimeError, OSError) as exc:
                self.error = str(exc)
        return self.error is not None


def _execute_navigation(target, *, cancelled, verify, accepted):
    from action_msgs.msg import GoalStatus

    from .phase2_nav import Navigation, NavigationError

    goal_id = None
    goal_accepted = rejected = stopped = False
    terminal = None
    guard = NavigationCheck(cancelled, verify)
    navigation = None

    def on_event(event, **values):
        nonlocal goal_id, goal_accepted, rejected, stopped, terminal
        reported_id = values.get("goal_uuid")
        if event == "goal_sent":
            if cancelled.is_set():
                raise NavigationError("已取消，车机未提交运动目标")
            verify(navigation.pose())
            goal_id = reported_id
        elif goal_id is not None and reported_id == goal_id:
            if event == "goal_accepted":
                goal_accepted = True
                accepted()
            elif event == "goal_rejected":
                rejected = True
            elif event == "action_terminal":
                terminal = values.get("status")
            elif event == "stop_confirmed":
                stopped = True

    try:
        if guard.is_set():
            raise NavigationError(guard.error or "已取消，车机未提交运动目标")
        navigation = Navigation(guard, on_event)
        navigation.preflight(require_camera=False)
        navigation.navigate(target, "mobile_single_point")
        if terminal == GoalStatus.STATUS_SUCCEEDED and stopped:
            return "arrived"
        raise NavigationError("未收到完整的导航终态及停稳证据")
    except Exception as exc:
        # The older supervisor raises this explicit rejection after inspecting the goal handle.
        rejected = rejected or (not goal_accepted and isinstance(exc, NavigationError)
                                and str(exc) == "Nav2 拒绝目标")
        confirmed = terminal in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED,
                                 GoalStatus.STATUS_ABORTED) and stopped
        if goal_id is not None and not rejected and not confirmed:
            LOG.warning("HOMEGUARD mobile goal %s has unconfirmed terminal stop: %s", goal_id, exc)
            raise UnconfirmedNavigation("未确认导航终态及停稳，已保留行驶保护，需现场检查") from exc
        if cancelled.is_set() and (goal_id is None or rejected or terminal == GoalStatus.STATUS_CANCELED):
            return "cancelled"
        if cancelled.is_set() and terminal == GoalStatus.STATUS_SUCCEEDED and stopped:
            raise RuntimeError("动作已先结束并停稳，未确认取消") from exc
        if guard.error:
            raise RuntimeError(guard.error) from exc
        if isinstance(exc, (NavigationError, ValueError)):
            raise RuntimeError(str(exc)) from exc
        LOG.exception("HOMEGUARD mobile supervisor error")
        raise RuntimeError("车机导航服务发生异常") from exc
    finally:
        if navigation is not None:
            try:
                navigation.close()
            except Exception:
                LOG.exception("HOMEGUARD mobile navigation ROS cleanup failed")
