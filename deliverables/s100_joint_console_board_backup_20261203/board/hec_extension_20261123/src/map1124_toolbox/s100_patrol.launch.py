"""Start the S100 localization, Nav2 RViz, and patrol services as one session."""

import atexit
import fcntl
import math
import os
from pathlib import Path
import runpy
import shutil
import sys
from time import monotonic

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, LogInfo, OpaqueFunction
from launch.actions import RegisterEventHandler
from launch.event_handlers import OnProcessExit
from launch.substitutions import LaunchConfiguration


ROS_ENV = {"ROS_DOMAIN_ID": "42", "ROS_LOCALHOST_ONLY": "1"}
LOCALIZATION = ("/map1124_preview/map_server", "/map1124_localization/amcl")
NAVIGATION = (
    "/planner_server", "/controller_server", "/velocity_smoother", "/bt_navigator",
    "/global_costmap/global_costmap", "/local_costmap/local_costmap",
)
FOLLOWER = "/waypoint_follower"
BASE_COMMAND = "/map1124_parking/disabled/cmd_vel"


def start_session(context):
    def value(name):
        return LaunchConfiguration(name).perform(context)

    workspace = Path(value("workspace")).expanduser().resolve()
    sources = workspace / "src/map1124_toolbox"
    nav_dir = workspace / "Intermediate_file/s100_nav2_single_goal_20261125"
    parking = sources / "s100_parking_localization.launch.py"
    nav = nav_dir / "single_goal.launch.py"
    follower = nav_dir / "waypoints.launch.py"
    show_rviz = value("show_rviz") == "true"
    reuse = value("reuse_localization") == "true"
    show_history = value("history_preview") == "true"
    history_script = sources / "s100_history_preview.py"
    timeout = float(value("ready_timeout"))
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("ready_timeout must be a positive number of seconds")

    commissioning = value("reverse_commissioning")
    reverse_args = []
    if commissioning:
        if not show_history:
            raise ValueError("The guarded historical retreat requires history_preview:=true")
        commissioning_path = Path(commissioning).expanduser().resolve()
        if not commissioning_path.is_file():
            raise FileNotFoundError(f"Reverse commissioning file not found: {commissioning_path}")
        reverse_args.append(f"reverse_commissioning:={commissioning_path}")

    required = [parking, nav, follower]
    if show_history:
        required.append(history_script)
    if show_rviz:
        required.append(sources / "s100_navigation.rviz")
    overlay = workspace / "Intermediate_file/s100_patrol_return_20261126/install"
    required.append(overlay / "lib/nav2_waypoint_follower/waypoint_follower")
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing existing S100 patrol files:\n" + "\n".join(missing))
    ros2 = shutil.which("ros2")
    if ros2 is None:
        raise RuntimeError("Source ROS 2 Humble and the WHEELTEC workspace before launching")

    logs = workspace / "Intermediate_file/s100_patrol_one_launch"
    logs.mkdir(parents=True, exist_ok=True)
    lock = (logs / "launch.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        lock.close()
        raise RuntimeError("Another S100 patrol session already holds the startup lock") from exc
    atexit.register(lock.close)

    env = {**os.environ, **ROS_ENV, "ROS_LOG_DIR": str(logs)}
    nav_env = env
    if show_rviz:
        desktop = runpy.run_path(str(parking))["desktop_environment"]()
        nav_env = {**desktop, **ROS_ENV, "ROS_LOG_DIR": str(logs)}

    def child(name, path, *arguments, process_env=env):
        return ExecuteProcess(
            cmd=[ros2, "launch", str(path), *arguments],
            name=name, cwd=str(path.parent), env=process_env, output="screen",
        )

    def probe(stage):
        return ExecuteProcess(
            cmd=[sys.executable, str(Path(__file__).resolve()), stage, str(timeout),
                 str(int(reuse)), str(int(show_rviz))],
            name=f"patrol_check_{stage}", env=env, output="screen",
        )

    navigation = child(
        "s100_navigation", nav, "navigation_mode:=patrol",
        f"speed_profile:={value('speed_profile')}", f"show_rviz:={value('show_rviz')}",
        *reverse_args,
        process_env=nav_env,
    )
    waypoints = child("s100_waypoints", follower)
    services = [navigation, waypoints]
    localization = []
    if not reuse:
        parking_process = child(
            "s100_parking", parking, f"workspace:={workspace}", "show_rviz:=false",
            *(f"{name}:={value(name)}" for name in ("odometry_mode", "initial_x", "initial_y", "initial_yaw")),
        )
        localization.append(parking_process)
        services.append(parking_process)

    preflight, localized, navigating, ready = (
        probe(stage) for stage in ("preflight", "localization", "navigation", "waypoints")
    )
    preview = []
    if show_history:
        preview.append(ExecuteProcess(
            cmd=[sys.executable, str(history_script)],
            name="s100_history_preview", env=env, output="screen",
        ))

    def watch(process, stage, next_actions=None):
        def on_exit(event, launch_context):
            if launch_context.is_shutdown:
                return []
            if next_actions is None or event.returncode:
                raise RuntimeError(f"S100 {stage} exited with status {event.returncode}")
            return next_actions

        return RegisterEventHandler(OnProcessExit(target_action=process, on_exit=on_exit))

    return [
        *(watch(process, "child launch") for process in services),
        watch(preflight, "preflight", [*localization, *preview, localized]),
        watch(localized, "localization readiness check", [navigation, navigating]),
        watch(navigating, "navigation readiness check", [waypoints, ready]),
        watch(ready, "waypoint readiness check", [
            LogInfo(msg="S100 patrol ready. Choose waypoints in the on-board RViz and start when ready."),
        ]),
        preflight,
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("workspace", default_value=str(Path(__file__).resolve().parents[2])),
        DeclareLaunchArgument("show_rviz", default_value="true", choices=["true", "false"]),
        DeclareLaunchArgument("reuse_localization", default_value="false", choices=["true", "false"]),
        DeclareLaunchArgument("odometry_mode", default_value="wheel_imu", choices=["wheel", "wheel_imu"]),
        DeclareLaunchArgument("initial_x", default_value="0.0368"),
        DeclareLaunchArgument("initial_y", default_value="0.0176"),
        DeclareLaunchArgument("initial_yaw", default_value="-0.3271"),
        DeclareLaunchArgument("speed_profile", default_value="baseline",
                              choices=["baseline", "stage_020", "stage_025", "stage_030"]),
        DeclareLaunchArgument("reverse_commissioning", default_value=""),
        DeclareLaunchArgument("history_preview", default_value="true", choices=["true", "false"]),
        DeclareLaunchArgument("ready_timeout", default_value="60"),
        OpaqueFunction(function=start_session),
    ])


def check_ros(stage, timeout, reuse, show_rviz):
    """Observe readiness through ROS services and topics without sending goals."""
    import rclpy
    from geometry_msgs.msg import PoseWithCovarianceStamped
    from lifecycle_msgs.msg import State
    from lifecycle_msgs.srv import GetState
    from nav_msgs.msg import Odometry
    from rcl_interfaces.msg import ParameterType
    from rcl_interfaces.srv import GetParameters
    from rclpy.action import get_action_names_and_types
    from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
    from rclpy.time import Time
    from sensor_msgs.msg import LaserScan
    from tf2_ros import Buffer, TransformListener

    rclpy.init(args=[])
    node = rclpy.create_node(f"s100_patrol_check_{stage}")
    try:
        if stage == "preflight":
            conflicts = set(NAVIGATION + (FOLLOWER,))
            if not reuse:
                conflicts.update(LOCALIZATION)
            # Allow DDS discovery before deciding that an older session is absent.
            until = monotonic() + 2.0
            while monotonic() < until:
                rclpy.spin_once(node, timeout_sec=0.1)
                nodes = {f"{namespace.rstrip('/')}/{name}"
                         for name, namespace in node.get_node_names_and_namespaces()}
                if nodes & conflicts:
                    raise RuntimeError("Existing S100 nodes must be stopped or reused: "
                                       + ", ".join(sorted(nodes & conflicts)))
            return

        targets = {"localization": LOCALIZATION, "navigation": NAVIGATION,
                   "waypoints": (FOLLOWER,)}[stage]
        clients = {name: node.create_client(GetState, f"{name}/get_state") for name in targets}
        pending = {}
        active = set()
        observations = {}
        if stage == "localization":
            tf = Buffer()
            listener = TransformListener(tf, node)
            pose_qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
            for msg, topic, qos in (
                (LaserScan, "/scan", qos_profile_sensor_data),
                (Odometry, "/odom", qos_profile_sensor_data),
                (PoseWithCovarianceStamped, "/map1124_localization/amcl_pose", pose_qos),
            ):
                node.create_subscription(
                    msg, topic, lambda sample, key=topic: observations.update({key: (monotonic(), sample)}), qos,
                )
        if stage == "waypoints":
            parking = node.create_client(GetParameters, f"{FOLLOWER}/get_parameters")
            parking_request = None

        until = monotonic() + timeout
        waiting = []
        while monotonic() < until and rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.1)
            for name, client in clients.items():
                if name in pending and pending[name].done():
                    response = pending.pop(name).result()
                    if response.current_state.id == State.PRIMARY_STATE_ACTIVE:
                        active.add(name)
                if name not in active and name not in pending and client.service_is_ready():
                    pending[name] = client.call_async(GetState.Request())
            waiting = [f"{name} active" for name in sorted(set(targets) - active)]
            if stage == "localization":
                if not tf.can_transform("map", "base_footprint", Time()):
                    waiting.append("map → base_footprint TF")
                if "/map1124_localization/amcl_pose" not in observations:
                    waiting.append("initialized AMCL pose")
                for topic in ("/scan", "/odom"):
                    if topic not in observations or monotonic() - observations[topic][0] > 1.0:
                        waiting.append(f"fresh {topic}")
                if "/odom" in observations:
                    twist = observations["/odom"][1].twist.twist
                    if not (abs(twist.linear.x) < 0.005 and abs(twist.angular.z) < 0.01):
                        waiting.append("stationary wheel odometry")
            elif stage == "navigation":
                publishers = node.get_publishers_info_by_topic(BASE_COMMAND)
                subscribers = node.get_subscriptions_info_by_topic(BASE_COMMAND)
                if [item.node_name for item in publishers] != ["velocity_smoother"] or (
                    [item.node_name for item in subscribers] != ["wheeltec_robot"]
                ):
                    waiting.append("single velocity smoother → chassis connection")
                if show_rviz and "s100_single_goal_rviz" not in node.get_node_names():
                    waiting.append("navigation RViz")
            else:
                actions = dict(get_action_names_and_types(node))
                if "nav2_msgs/action/FollowWaypoints" not in actions.get("/follow_waypoints", []):
                    waiting.append("/follow_waypoints action")
                if parking_request is None and parking.service_is_ready():
                    parking_request = parking.call_async(GetParameters.Request(names=["parking_pose"]))
                if parking_request is None or not parking_request.done():
                    waiting.append("default parking pose")
                else:
                    values = parking_request.result().values
                    if (len(values) != 1 or values[0].type != ParameterType.PARAMETER_DOUBLE_ARRAY
                            or len(values[0].double_array_value) != 3):
                        raise RuntimeError("Waypoint follower has no valid parking_pose; check the patched overlay")
            if not waiting:
                print(f"S100 {stage} ready", flush=True)
                return
        raise RuntimeError(f"S100 {stage} timed out waiting for: {', '.join(waiting)}")
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    try:
        check_ros(sys.argv[1], float(sys.argv[2]), bool(int(sys.argv[3])), bool(int(sys.argv[4])))
    except KeyboardInterrupt:
        sys.exit(130)
