"""Read S100 navigation telemetry without creating an action client or velocity publisher."""

from dataclasses import dataclass, replace
from hashlib import sha256
from math import hypot, isfinite
import os
from struct import pack
from threading import Event, Lock, Thread
from time import monotonic

from .obstacle_layers import MAP_FRAME, SCAN_TOPIC, ObstacleLayers, ObstacleReader, stamp_seconds, yaw
from .route_markers import ROUTE_MARKERS_TOPIC, route_markers
from .rviz_topics import PREVIEW_NS

MAP_TOPIC = "/map1124_preview/map"
ODOM_TOPIC = "/odom"
PLAN_TOPIC = "/plan"
NAV_STATUS_TOPIC = "/navigate_to_pose/_action/status"
THROUGH_STATUS_TOPIC = "/navigate_through_poses/_action/status"
BASE_FRAME = "base_footprint"
ODOM_MAX_AGE = 1.0
TF_MAX_AGE = 1.5
PLAN_MAX_AGE = 3.0
STATIONARY_DURATION = 0.6
STATIONARY_LIMIT = 0.01
ODOM_SAMPLE_GAP = 0.25

# ROS OccupancyGrid stores -1 as unknown and 0–100 as percentage occupied.
CELL_GRAY = bytes([250 - round(value * 2.25) for value in range(101)]
                  + [132] * 155)


@dataclass(frozen=True)
class Grid:
    width: int
    height: int
    resolution: float
    x: float
    y: float
    yaw: float
    pixels: bytes
    map_id: str = ""


@dataclass(frozen=True)
class Telemetry:
    grid: Grid | None = None
    pose: tuple | None = None
    odom: tuple | None = None
    scan_publishers: int = 0
    nav2_visible: bool = False
    error: str = ""
    observed_at: float = 0.0
    stationary: bool = False
    plan: tuple = ()
    obstacles: ObstacleLayers = ObstacleLayers()


class TelemetryReader:
    def __init__(self, *, publish_route=True):
        self._lock = Lock()
        self._snapshot = Telemetry()
        self._publish_route = publish_route
        self._route_preview = (None, (), None)
        self._stop = Event()
        self._worker = Thread(target=self._run, name="homeguard-nav-monitor", daemon=True)

    def start(self):
        self._worker.start()

    def close(self):
        self._stop.set()
        self._worker.join(timeout=3)

    def snapshot(self):
        with self._lock:
            return self._snapshot

    def set_route_preview(self, waypoints, destination):
        def coords(point):
            return tuple(float(point[key]) for key in ("x", "y", "yaw"))

        preview = (waypoints[0]["map_id"], tuple(map(coords, waypoints)), coords(destination)
                   if destination is not None else None) if waypoints else (None, (), None)
        with self._lock:
            self._route_preview = preview

    def _run(self):
        try:
            self._spin()
        except Exception as exc:
            with self._lock:
                self._snapshot = Telemetry(error=str(exc))

    def _spin(self):
        import rclpy
        from action_msgs.msg import GoalStatus, GoalStatusArray
        from nav_msgs.msg import OccupancyGrid, Odometry, Path
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
        from rclpy.signals import SignalHandlerOptions
        from rclpy.time import Time
        from tf2_ros import Buffer, TransformException, TransformListener
        from visualization_msgs.msg import MarkerArray

        grid = None
        odom = None
        seen_odom = 0.0
        odom_stamp = 0.0
        stationary_since = None
        plan = ()
        plan_stamp = plan_received = plan_cutoff = 0.0
        goal_stamp = 0.0
        goal_state = None
        preview = None

        def on_map(msg):
            nonlocal grid, plan, plan_cutoff
            info = msg.info
            if (msg.header.frame_id != MAP_FRAME or info.width * info.height != len(msg.data)
                    or not info.width or not info.height or not info.resolution > 0):
                return
            cells = bytes(memoryview(msg.data))
            encoded = cells.translate(CELL_GRAY)
            origin = info.origin
            geometry = (info.width, info.height, info.resolution, origin.position.x,
                        origin.position.y, yaw(origin.orientation))
            map_id = sha256(pack("<IIdddd", *geometry) + cells).hexdigest()
            if grid is not None and grid.map_id != map_id:
                plan = ()
                plan_cutoff = node.get_clock().now().nanoseconds * 1e-9
                obstacles.clear()
                if preview is not None:
                    preview.clear()
            grid = Grid(*geometry, encoded, map_id)

        def on_odom(msg):
            nonlocal odom, seen_odom, odom_stamp, stationary_since
            twist = msg.twist.twist
            values = (twist.linear.x, twist.linear.y, twist.angular.z)
            stamp = stamp_seconds(msg.header.stamp)
            if stamp <= odom_stamp:
                return
            now = monotonic()
            if not all(map(isfinite, values)):
                odom = stationary_since = None
                seen_odom, odom_stamp = now, stamp
                return
            vx, vy, wz = values
            if hypot(vx, vy) > STATIONARY_LIMIT or abs(wz) > STATIONARY_LIMIT:
                stationary_since = None
            elif stationary_since is None or max(now - seen_odom, stamp - odom_stamp) > ODOM_SAMPLE_GAP:
                stationary_since = stamp
            odom, seen_odom, odom_stamp = (vx, wz), now, stamp

        def on_plan(msg):
            nonlocal plan, plan_stamp, plan_received
            stamp = stamp_seconds(msg.header.stamp)
            ros_now = node.get_clock().now().nanoseconds * 1e-9
            if (grid is None or msg.header.frame_id != MAP_FRAME or not stamp
                    or stamp < max(plan_stamp, plan_cutoff) or not -.25 <= ros_now - stamp <= PLAN_MAX_AGE
                    or goal_state == GoalStatus.STATUS_CANCELING):
                return
            points = tuple((pose.pose.position.x, pose.pose.position.y) for pose in msg.poses
                           if pose.header.frame_id in ("", MAP_FRAME))
            if len(points) != len(msg.poses) or not all(isfinite(x) and isfinite(y) for x, y in points):
                return
            plan = points if len(points) >= 2 else ()
            plan_stamp, plan_received = stamp, monotonic()

        def on_nav_status(msg):
            nonlocal goal_stamp, goal_state, plan_cutoff, plan
            if not msg.status_list:
                return
            latest = max(msg.status_list, key=lambda status: stamp_seconds(status.goal_info.stamp))
            stamp = stamp_seconds(latest.goal_info.stamp)
            if not stamp or stamp < goal_stamp or (stamp, latest.status) == (goal_stamp, goal_state):
                return
            new_goal = stamp > goal_stamp
            goal_stamp, goal_state = stamp, latest.status
            if goal_state in (GoalStatus.STATUS_CANCELING, GoalStatus.STATUS_SUCCEEDED,
                              GoalStatus.STATUS_CANCELED, GoalStatus.STATUS_ABORTED):
                plan = ()
                plan_cutoff = max(plan_cutoff, node.get_clock().now().nanoseconds * 1e-9)
            elif new_goal:
                plan_cutoff = max(plan_cutoff, goal_stamp)
                if plan_stamp < plan_cutoff:
                    plan = ()

        context = Context()
        rclpy.init(args=[], context=context, signal_handler_options=SignalHandlerOptions.NO)
        node = None
        executor = None
        try:
            node = rclpy.create_node("homeguard_phase1_telemetry", context=context,
                                     enable_rosout=False, start_parameter_services=False)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            buffer = Buffer()
            listener = TransformListener(buffer, node, spin_thread=False)
            obstacles = ObstacleReader(node, buffer)
            if os.environ.get("HOMEGUARD_PHASE2") == "1" and os.environ.get("HOMEGUARD_PHASE2_MOTION") != "1":
                preview = ObstacleReader(node, buffer, namespace=PREVIEW_NS, sensors=False)
            route_pub = None
            if self._publish_route:
                route_pub = node.create_publisher(MarkerArray, ROUTE_MARKERS_TOPIC,
                                                  QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
            shown_route = None
            node.create_subscription(OccupancyGrid, MAP_TOPIC, on_map,
                                     QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
            node.create_subscription(Odometry, ODOM_TOPIC, on_odom, qos_profile_sensor_data)
            node.create_subscription(Path, PLAN_TOPIC, on_plan, QoSProfile(depth=1))
            for topic in (NAV_STATUS_TOPIC, THROUGH_STATUS_TOPIC):
                node.create_subscription(GoalStatusArray, topic, on_nav_status,
                                         QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
            next_update = 0.0
            while not self._stop.is_set() and context.ok():
                executor.spin_once(timeout_sec=0.1)
                now = monotonic()
                if now < next_update:
                    continue
                next_update = now + 0.15
                ros_now = node.get_clock().now().nanoseconds * 1e-9
                pose = None
                try:
                    transform = buffer.lookup_transform(MAP_FRAME, BASE_FRAME, Time())
                    tf_age = ros_now - stamp_seconds(transform.header.stamp)
                    if -2.0 <= tf_age <= TF_MAX_AGE:
                        t = transform.transform
                        pose = (t.translation.x, t.translation.y, yaw(t.rotation))
                        if not all(isfinite(value) for value in pose):
                            pose = None
                except TransformException:
                    pass
                fresh_odom = (odom if now - seen_odom <= ODOM_MAX_AGE
                              and -0.25 <= ros_now - odom_stamp <= ODOM_MAX_AGE else None)
                if grid is not None and not node.count_publishers(MAP_TOPIC):
                    grid = None
                    obstacles.clear()
                    if preview is not None:
                        preview.clear()
                with self._lock:
                    route_map, route, destination = self._route_preview
                visible_route = (route, destination) if grid is not None and grid.map_id == route_map else ((), None)
                if route_pub is not None and shown_route != visible_route:
                    route_pub.publish(route_markers(*visible_route))
                    shown_route = visible_route
                if plan and (grid is None or pose is None or now - plan_received > PLAN_MAX_AGE
                             or ros_now - plan_stamp > PLAN_MAX_AGE or not node.count_publishers(PLAN_TOPIC)):
                    plan = ()
                still = (fresh_odom is not None and now - seen_odom <= ODOM_SAMPLE_GAP
                         and stationary_since is not None
                         and odom_stamp - stationary_since >= STATIONARY_DURATION)
                layers = obstacles.snapshot(ros_now, grid is not None)
                if preview is not None:
                    parked = preview.snapshot(ros_now, grid is not None)
                    keys = ("global_costmap", "local_costmap", "footprint", "global_inflation", "local_inflation")
                    layers = replace(layers, **{key: getattr(parked, key) or getattr(layers, key) for key in keys})
                snapshot = Telemetry(
                    grid=grid, pose=pose, odom=fresh_odom, scan_publishers=node.count_publishers(SCAN_TOPIC),
                    nav2_visible=("bt_navigator", "/") in node.get_node_names_and_namespaces(),
                    observed_at=now, stationary=still,
                    plan=plan, obstacles=layers,
                )
                with self._lock:
                    self._snapshot = snapshot
            listener.unregister()
        finally:
            if executor is not None:
                executor.shutdown()
            if node is not None:
                node.destroy_node()
            if context.ok():
                context.try_shutdown()
