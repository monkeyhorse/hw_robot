"""Keep the stock RViz Nav2 panel on a private, supervised action namespace."""

from math import cos, isfinite, sin
from threading import Event, Lock, Thread
from time import monotonic
import traceback

from .motion_interlock import release_motion, try_claim_motion
from .obstacle_layers import yaw
from .rviz_topics import PREVIEW_NS, RVIZ_NS, RVIZ_PLAN_TOPIC
from .site_mapping import in_progress


class RvizActions:
    def __init__(self, reader, report, *, armed=False):
        self.reader = reader
        self.report = report
        self.armed = armed
        self.ready = Event()
        self.authorized = Event()
        self.stopping = Event()
        self.cancelled = Event()
        self.lock = Lock()
        self.reserved = False
        self.motion_claim = None
        self.paused = False
        self.worker = Thread(target=self.run, name="homeguard-rviz-nav", daemon=True)

    def enabled(self):
        return (not self.stopping.is_set() and not self.paused and not in_progress() and
                (self.authorized.is_set() if self.armed else self.ready.is_set()))

    def authorize(self, enabled):
        with self.lock:
            if enabled:
                if self.stopping.is_set() or in_progress():
                    return False
                if self.motion_claim is None:
                    self.motion_claim = try_claim_motion()
                if self.motion_claim is None:
                    return False
                self.authorized.set()
                return True
            self.authorized.clear()
            self.cancelled.set()
            self.release_if_idle()
            return True

    def release_if_idle(self):
        if not self.reserved and not self.authorized.is_set():
            release_motion(self.motion_claim)
            self.motion_claim = None

    def stop(self):
        self.stopping.set()
        self.authorize(False)
        if self.worker.is_alive():
            self.worker.join(timeout=24)

    def poses(self, request):
        from .inspection_points import live_map_id

        snapshot = self.reader.snapshot()
        live_map_id(snapshot)
        if snapshot.pose is None:
            raise ValueError("等待有效定位")
        messages = request.poses if hasattr(request, "poses") else [request.pose]
        if not messages or getattr(request, "behavior_tree", ""):
            raise ValueError("目标为空或包含自定义行为树")
        grid = snapshot.grid
        c, s = cos(grid.yaw), sin(grid.yaw)
        targets = []
        for item in messages:
            p, q = item.pose.position, item.pose.orientation
            if item.header.frame_id != "map" or not all(map(isfinite, (p.x, p.y, q.x, q.y, q.z, q.w))):
                raise ValueError("目标位姿无效")
            dx, dy = p.x-grid.x, p.y-grid.y
            if not (0 <= c*dx+s*dy < grid.width*grid.resolution and
                    0 <= -s*dx+c*dy < grid.height*grid.resolution):
                raise ValueError("目标位于地图外")
            targets.append((p.x, p.y, yaw(q)))
        return grid.map_id, messages, targets

    def run(self):
        try:
            self._spin()
        except Exception as exc:
            traceback.print_exc()
            self.report(f"导航面板启动失败 · {exc}")

    def _spin(self):
        import rclpy
        from action_msgs.msg import GoalStatus
        from geometry_msgs.msg import PoseWithCovarianceStamped
        from nav2_msgs.action import (ComputePathThroughPoses, ComputePathToPose, FollowWaypoints,
                                      NavigateThroughPoses, NavigateToPose)
        from nav2_msgs.srv import ManageLifecycleNodes
        from nav_msgs.msg import Path
        from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
        from rclpy.callback_groups import ReentrantCallbackGroup
        from rclpy.context import Context
        from rclpy.executors import MultiThreadedExecutor
        from rclpy.qos import DurabilityPolicy, QoSProfile
        from rclpy.signals import SignalHandlerOptions
        from std_srvs.srv import Trigger

        context = Context()
        rclpy.init(args=[], context=context, signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node("supervised_navigation", namespace=RVIZ_NS, context=context,
                                 start_parameter_services=False)
        group = ReentrantCallbackGroup()
        plan_pub = node.create_publisher(Path, RVIZ_PLAN_TOPIC, QoSProfile(
            depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        initial_pub = node.create_publisher(PoseWithCovarianceStamped, "/map1124_localization/initialpose", 1)
        planner = ActionClient(node, ComputePathToPose, PREVIEW_NS+"/compute_path_to_pose", callback_group=group)
        multi_planner = ActionClient(node, ComputePathThroughPoses, PREVIEW_NS+"/compute_path_through_poses", callback_group=group)

        def empty_plan():
            path = Path()
            path.header.frame_id = "map"
            path.header.stamp = node.get_clock().now().to_msg()
            plan_pub.publish(path)

        def wait(predicate, timeout):
            end = monotonic() + timeout
            while monotonic() < end:
                if self.cancelled.wait(.025):
                    raise RuntimeError("导航已取消")
                if predicate():
                    return
            raise RuntimeError("规划请求超时")

        def preview(messages):
            empty_plan()
            action = planner if len(messages) == 1 else multi_planner
            request = (ComputePathToPose.Goal(goal=messages[0], planner_id="GridBased") if len(messages) == 1
                       else ComputePathThroughPoses.Goal(goals=messages, planner_id="GridBased"))
            wait(action.server_is_ready, 4)
            accepted = action.send_goal_async(request)
            wait(accepted.done, 5)
            handle = accepted.result()
            if not handle.accepted:
                raise RuntimeError("规划器拒绝了目标")
            result = handle.get_result_async()
            try:
                wait(result.done, 10)
            except RuntimeError:
                handle.cancel_goal_async()
                raise
            reply = result.result()
            if reply.status != GoalStatus.STATUS_SUCCEEDED or len(reply.result.path.poses) < 2:
                raise RuntimeError("当前代价地图没有可行路径")
            plan_pub.publish(reply.result.path)
            print(f"HOMEGUARD_RVIZ_PLAN goals={len(messages)} vertices={len(reply.result.path.poses)}", flush=True)

        def reserve(request):
            with self.lock:
                if self.reserved or not self.enabled():
                    return GoalResponse.REJECT
                try:
                    self.poses(request)
                except ValueError as exc:
                    self.report(str(exc))
                    return GoalResponse.REJECT
                self.cancelled.clear()
                self.reserved = True
                return GoalResponse.ACCEPT

        def cancel(_):
            self.cancelled.set()
            return CancelResponse.ACCEPT

        def execute(kind, handle):
            output = kind.Result()
            navigation = None
            completed = 0
            total = 0
            try:
                map_id, messages, targets = self.poses(handle.request)
                total = len(targets)
                if self.cancelled.is_set() or not self.enabled():
                    raise RuntimeError("导航请求已关闭")
                self.report("正在执行实车导航" if self.armed else "正在计算导航路线")
                if self.armed:
                    from .inspection_points import live_map_id
                    from .phase2_nav import Navigation

                    navigation = Navigation(self.cancelled, lambda *_args, **_values: None)
                    navigation.preflight(require_camera=False)

                    def verify_route():
                        if live_map_id(self.reader.snapshot()) != map_id or not self.authorized.is_set():
                            raise RuntimeError("地图或实车导航授权已变化")

                    if kind is NavigateThroughPoses:
                        verify_route()
                        self.report(f"正在一次提交 {total} 个目标")

                        def forward_feedback(message):
                            verify_route()
                            handle.publish_feedback(message.feedback)

                        navigation.navigate_through(targets, "rviz_through_poses", feedback=forward_feedback)
                    else:
                        for index, pose in enumerate(targets):
                            verify_route()
                            self.report(f"正在前往航点 {index + 1}/{total} · 已完成 {completed}/{total}"
                                        if total > 1 else "正在前往单点目标")
                            if kind is FollowWaypoints:
                                feedback = kind.Feedback()
                                feedback.current_waypoint = index
                                handle.publish_feedback(feedback)
                            navigation.navigate(pose, f"rviz_{index+1}")
                            completed += 1
                else:
                    preview(messages)
                handle.succeed()
                if not self.armed:
                    self.report("规划完成 · 仅预览路线")
                elif kind is NavigateThroughPoses:
                    self.report(f"多目标导航完成 · 共提交 {total} 个目标 · 终点已停稳")
                elif total > 1:
                    self.report(f"路线导航完成 · 全部 {total}/{total} 个航点已到达并停稳")
                else:
                    self.report("单点导航完成 · 已到达目标并停稳")
            except Exception as exc:
                if kind is FollowWaypoints:
                    output.missed_waypoints = list(range(completed, len(handle.request.poses)))
                if handle.is_cancel_requested:
                    handle.canceled()
                else:
                    handle.abort()
                if self.armed and total > 1 and kind is FollowWaypoints:
                    self.report(f"路线未完成 · 已完成 {completed}/{total} 个航点 · {exc}")
                else:
                    self.report(str(exc))
            finally:
                try:
                    if navigation is not None:
                        navigation.close()
                finally:
                    with self.lock:
                        self.reserved = False
                        self.release_if_idle()
            return output

        def manage(request, response):
            with self.lock:
                if request.command in (request.PAUSE, request.RESET, request.SHUTDOWN):
                    self.paused = True
                    self.cancelled.set()
                    empty_plan()
                    response.success = True
                elif request.command in (request.STARTUP, request.RESUME):
                    self.paused = False
                    response.success = self.enabled()
            return response

        def active(_, response):
            response.success = self.enabled()
            return response

        def localization(_, response):
            state = self.reader.snapshot()
            response.success = state.grid is not None and state.pose is not None
            return response

        def set_initial_pose(msg):
            with self.lock:
                state = self.reader.snapshot()
                if (self.armed or self.reserved or msg.header.frame_id != "map" or not state.stationary or
                        monotonic()-state.observed_at > .6):
                    self.report("停车观测模式下停稳后可设置初始位姿")
                    return
                initial_pub.publish(msg)
            self.report("已提交初始位姿 · 等待定位收敛")

        node.create_service(ManageLifecycleNodes, "lifecycle_manager_navigation/manage_nodes", manage, callback_group=group)
        node.create_service(Trigger, "lifecycle_manager_navigation/is_active", active, callback_group=group)
        node.create_service(Trigger, "lifecycle_manager_localization/is_active", localization, callback_group=group)
        node.create_subscription(PoseWithCovarianceStamped, "initialpose", set_initial_pose, 1, callback_group=group)
        servers = [ActionServer(node, kind, name, goal_callback=reserve, cancel_callback=cancel,
                                execute_callback=lambda goal, action=kind: execute(action, goal), callback_group=group)
                   for kind, name in ((NavigateToPose, "navigate_to_pose"),
                                      (NavigateThroughPoses, "navigate_through_poses"),
                                      (FollowWaypoints, "follow_waypoints"))]
        executor = MultiThreadedExecutor(num_threads=4, context=context)
        executor.add_node(node)
        print(f"HOMEGUARD_RVIZ_ACTIONS ready armed={int(self.armed)}", flush=True)
        try:
            while not self.stopping.is_set() or self.reserved:
                executor.spin_once(timeout_sec=.1)
        finally:
            executor.shutdown()
            for server in servers:
                server.destroy()
            planner.destroy()
            multi_planner.destroy()
            node.destroy_node()
            context.try_shutdown()
