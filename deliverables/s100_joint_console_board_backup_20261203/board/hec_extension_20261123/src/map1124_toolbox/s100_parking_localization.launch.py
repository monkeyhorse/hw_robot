"""Restore the S100 parked localization and its on-board RViz display."""

import math
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import mkdtemp
from time import monotonic

import yaml

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    EmitEvent,
    ExecuteProcess,
    GroupAction,
    IncludeLaunchDescription,
    LogInfo,
    OpaqueFunction,
    RegisterEventHandler,
    SetEnvironmentVariable,
)
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node, SetRemap


ROS_ENV = {'ROS_DOMAIN_ID': '42', 'ROS_LOCALHOST_ONLY': '1'}
MAP_SERVER = '/map1124_preview/map_server'
MAP_TOPIC = '/map1124_preview/map'
AMCL_POSE_TOPIC = '/map1124_localization/amcl_pose'
AMCL = '/map1124_localization/amcl'
SCAN = '/map1124_toolbox/scan'
LOCKED_INPUTS = {
    name: '/map1124_parking/disabled' + name
    for name in ('/cmd_vel', '/red_vel', '/robot_recharge_flag', '/set_charge')
}


def _load_config(source: Path) -> dict:
    with source.open(encoding="utf-8-sig") as stream:
        config = yaml.safe_load(stream)
    if not isinstance(config, dict):
        raise ValueError(f"Expected a YAML mapping in {source}")
    return config


def _write_config(record: Path, name: str, config: dict) -> Path:
    record.mkdir(parents=True, exist_ok=True)
    destination = record / name
    contents = yaml.safe_dump(config, allow_unicode=True, sort_keys=False)
    with destination.open("x", encoding="utf-8") as stream:
        stream.write(contents)
    return destination


def build_map_config(src_map: Path, record: Path) -> Path:
    config = _load_config(src_map)
    image = (src_map.parent / config["image"]).resolve(strict=True)
    if not image.is_file():
        raise ValueError(f"Expected a map image file at {image}")
    config["image"] = str(image)
    if (image.name == "map1124_toolbox.pgm" and config.get("mode", "trinary") == "trinary"
            and not config.get("negate", 0)):
        # In this saved PGM, gray 205 denotes unknown, with occupancy 50/255.
        config["free_thresh"] = 0.19
    return _write_config(record, "map1124_preview.yaml", config)


def build_ekf_config(vendor_ekf: Path, record: Path, odometry_mode: str = 'wheel') -> Path:
    config = _load_config(vendor_ekf)
    params = config["ekf_filter_node"]["ros__parameters"]
    if params.get("odom0") not in ("odom", "/odom") or params.get("world_frame") != "odom_combined":
        raise ValueError(f"Unexpected wheel odometry topic or world frame in {vendor_ekf}")
    if len(params.get("odom0_config", [])) != 15:
        raise ValueError(f"Missing 15-axis wheel odometry selection in {vendor_ekf}")
    # Preserve the manufacturer's wheel inputs, noise matrices and timing parameters.
    for key in list(params):
        sensor = key.split("_", 1)[0]
        if sensor != "odom0" and re.fullmatch(r"(?:imu|pose|twist|odom)\d+", sensor):
            del params[key]
    if odometry_mode == 'wheel':
        return _write_config(record, "ekf_wheels_only.yaml", config)
    if odometry_mode != 'wheel_imu':
        raise ValueError(f'Unknown odometry mode: {odometry_mode}')
    # The driver starts this stream after accepting a stationary gyro bias.
    # Yaw and yaw rate originate from the same gyro. Fuse its Z rate only.
    params['imu0'] = '/imu/gyro_calibrated'
    params['imu0_config'] = [i == 11 for i in range(15)]
    params['imu0_queue_size'] = 10
    return _write_config(record, "ekf_wheel_imu.yaml", config)


def build_rviz_config(template: Path, record: Path) -> Path:
    config = _load_config(template)
    manager = config["Visualization Manager"]
    existing = {display["Class"]: display for display in manager["Displays"]}
    wanted = (
        ("Map", "Topic", "/map1124_preview/map", "Transient Local", "Reliable"),
        ("LaserScan", "Topic", "/scan", "Volatile", "Best Effort"),
        ("RobotModel", "Description Topic", "/map1124_model/robot_description", "Transient Local", "Reliable"),
    )
    displays = []
    for plugin, prop, topic, durability, reliability in wanted:
        kind = f"rviz_default_plugins/{plugin}"
        if kind not in existing:
            raise ValueError(f"Required RViz display {kind} is missing in {template}")
        display = existing[kind]
        display.update({"Enabled": True, "Value": True})
        display[prop] = {"Value": topic, "Depth": 5, "History Policy": "Keep Last",
                         "Durability Policy": durability, "Reliability Policy": reliability}
        if plugin == "Map":
            display.update({"Name": "Saved map", "Alpha": 0.76,
                            "Update Topic": {"Value": "/map1124_preview/map_updates"}})
        if plugin == "RobotModel":
            display.update({"Description Source": "Topic", "Visual Enabled": True, "TF Prefix": ""})
        displays.append(display)
    displays.append({
        "Class": "rviz_default_plugins/PoseWithCovariance", "Name": "AMCL Pose",
        "Enabled": True, "Value": True, "Shape": "Arrow", "Color": "0; 200; 255",
        "Topic": {"Value": AMCL_POSE_TOPIC, "Depth": 5, "History Policy": "Keep Last",
                  "Durability Policy": "Transient Local", "Reliability Policy": "Reliable"},
        "Covariance": {"Value": False},
    })
    frames = {name: {"Value": True} for name in ("map", "odom_combined", "base_footprint", "laser")}
    displays.append({
        "Class": "rviz_default_plugins/TF", "Name": "TF", "Enabled": True, "Value": True,
        "Show Arrows": True, "Show Axes": True, "Show Names": True, "Marker Scale": 0.55,
        "Frame Timeout": 10, "Update Interval": 0, "Frames": {"All Enabled": False, **frames},
    })
    manager["Displays"] = displays
    manager["Global Options"]["Fixed Frame"] = "map"
    manager["Views"]["Current"].update({"Class": "rviz_default_plugins/TopDownOrtho",
                                        "Target Frame": "map", "Scale": 145, "X": 0.9, "Y": 0.2, "Angle": 0})
    config["Window Geometry"].update({"Width": 1380, "Height": 900, "X": 85, "Y": 65})
    return _write_config(record, "map1124_toolbox_localization.rviz", config)


def desktop_environment() -> dict:
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", "unix:path=" + env["XDG_RUNTIME_DIR"] + "/bus")
    session = subprocess.run(["systemctl", "--user", "show-environment"], env=env,
                             capture_output=True, text=True, timeout=6, check=True)
    settings = dict(line.split("=", 1) for line in session.stdout.splitlines() if "=" in line)
    if not settings.get("DISPLAY"):
        raise RuntimeError("车端图形桌面没有登记 DISPLAY。请先用 wheeltec 登录小车桌面。")
    env["DISPLAY"] = settings["DISPLAY"]
    for name in ("XAUTHORITY", "WAYLAND_DISPLAY"):
        env.pop(name, None)
        if settings.get(name):
            env[name] = settings[name]
    env["QT_QPA_PLATFORM"] = "xcb"
    env.pop("LIBGL_ALWAYS_INDIRECT", None)
    env.pop("LIBGL_ALWAYS_SOFTWARE", None)
    probe = subprocess.run(["xdpyinfo"], env=env, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, text=True, timeout=6)
    if probe.returncode:
        raise RuntimeError(f"无法访问小车桌面 {env['DISPLAY']}。{probe.stderr.strip()}")
    return env


def include_launch(path):
    if not path.is_file():
        raise FileNotFoundError(path)
    return IncludeLaunchDescription(PythonLaunchDescriptionSource(str(path)))


def check_ports():
    for port in ('/dev/wheeltec_controller', '/dev/wheeltec_lidar'):
        if not Path(port).is_char_device():
            raise RuntimeError(f'Missing S100 serial device: {port}')
        result = subprocess.run(['fuser', port], capture_output=True, text=True, timeout=6)
        if result.returncode != 1 or result.stderr.strip():
            detail = ' '.join((result.stdout + ' ' + result.stderr).split())
            raise RuntimeError(f'Serial device is busy or could not be checked: {port} {detail}')


def finish_seeding(event, context, *, rviz):
    if context.is_shutdown:
        return []
    if event.returncode:
        return [EmitEvent(event=Shutdown(reason='Parking localization did not become ready.'))]
    if rviz is None:
        return [LogInfo(msg='Parked pose received. Localization is ready.')]
    return [LogInfo(msg='Parked pose received. Opening RViz on the S100 desktop.'), rviz]


def stop_session(event, context, *, name):
    if context.is_shutdown:
        return []
    return [EmitEvent(event=Shutdown(reason=f'{name} exited ({event.returncode}).'))]


def prepare(context):
    workspace = Path(LaunchConfiguration('workspace').perform(context)).expanduser().resolve()
    pose = tuple(float(LaunchConfiguration(arg).perform(context))
                 for arg in ('initial_x', 'initial_y', 'initial_yaw'))
    if not all(math.isfinite(value) for value in pose):
        raise ValueError('The initial pose must contain finite numbers in metres and radians.')

    check_ports()
    show_rviz = LaunchConfiguration('show_rviz').perform(context) == 'true'
    driver = Path(get_package_share_directory('turn_on_wheeltec_robot'))
    root = workspace / 'Intermediate_file' / 'map1124_toolbox'
    adapter = root / 'n10p_fixed_scan.py'
    if not adapter.is_file():
        raise FileNotFoundError(adapter)
    for package in ('robot_localization', 'nav2_map_server', 'nav2_amcl', 'tf2_ros'):
        get_package_share_directory(package)
    runtime = workspace / 'Intermediate_file' / 's100_parking_localization'
    runtime.mkdir(parents=True, exist_ok=True)
    record = Path(mkdtemp(prefix='session_', dir=runtime))
    selected_map = LaunchConfiguration('map_yaml').perform(context)
    saved_map = (Path(selected_map).expanduser().resolve(strict=True) if selected_map else
                 workspace / 'output' / 'map1124_toolbox' / 'map1124_toolbox.yaml')
    map_config = build_map_config(saved_map, record)
    odometry_mode = LaunchConfiguration('odometry_mode', default='wheel').perform(context)
    wait_for_imu = LaunchConfiguration('initialize_after_fused_odometry', default='false').perform(context) == 'true'
    if wait_for_imu and odometry_mode != 'wheel_imu':
        raise ValueError('initialize_after_fused_odometry requires wheel_imu mode')
    ekf_config = build_ekf_config(driver / 'config' / 'ekf.yaml', record, odometry_mode)

    readonly_base = LaunchConfiguration('readonly_base').perform(context) == 'true'
    base_velocity_topic = LaunchConfiguration('base_velocity_topic').perform(context)
    if readonly_base:
        relay = Path(__file__).with_name('s100_readonly_base.py')
        if not relay.is_file():
            raise FileNotFoundError(relay)
        base = ExecuteProcess(cmd=[sys.executable, '-u', str(relay)], output='screen')
    else:
        base = GroupAction([
            *(SetRemap(src=topic, dst=base_velocity_topic if topic == '/cmd_vel' else inactive)
              for topic, inactive in LOCKED_INPUTS.items()),
            include_launch(driver / 'launch' / 'base_serial.launch.py'),
        ])
    lidar = include_launch(driver / 'launch' / 'wheeltec_lidar.launch.py')
    model = include_launch(root / 'map1124_s100_model.launch.py')
    ekf = Node(
        package='robot_localization', executable='ekf_node', name='ekf_filter_node',
        parameters=[str(ekf_config)], remappings=[('/odometry/filtered', '/odom_combined')],
        # Humble adds shared memory to its localhost-only defaults. Select loopback
        # explicitly so this participant uses UDP for both discovery and sensor data.
        additional_env={
            'FASTRTPS_DEFAULT_PROFILES_FILE': str(Path(__file__).with_name('ekf_loopback_udp.xml').resolve(strict=True)),
            'ROS_LOCALHOST_ONLY': '0',
        },
        output='screen',
    )
    gyro_tf = Node(
        package='tf2_ros', executable='static_transform_publisher', name='map1124_gyro_tf',
        arguments=['--frame-id', 'base_footprint', '--child-frame-id', 'gyro_link'],
    )
    laser_tf = Node(
        package='tf2_ros', executable='static_transform_publisher', name='map1124_laser_tf',
        arguments=['--x', '0.10115', '--z', '0.23618', '--frame-id', 'base_footprint',
                   '--child-frame-id', 'laser'],
    )
    scan_adapter = ExecuteProcess(cmd=[sys.executable, '-u', str(adapter)], output='screen')
    map_server = Node(
        package='nav2_map_server', executable='map_server', name='map_server',
        namespace='map1124_preview', output='screen',
        parameters=[{'yaml_filename': str(map_config), 'topic_name': 'map', 'frame_id': 'map'}],
    )
    localizer = Node(
        package='nav2_amcl', executable='amcl', name='amcl', namespace='map1124_localization',
        output='screen', remappings=[('map', MAP_TOPIC)], parameters=[{
            'map_topic': MAP_TOPIC, 'scan_topic': SCAN, 'global_frame_id': 'map',
            'odom_frame_id': 'odom_combined', 'base_frame_id': 'base_footprint',
            'tf_broadcast': True, 'transform_tolerance': 1.0, 'set_initial_pose': False,
            'max_beams': 100, 'min_particles': 800, 'max_particles': 3000, 'resample_interval': 1,
        }],
    )
    seed = ExecuteProcess(
        cmd=[sys.executable, str(Path(__file__).resolve()), '--initialize', *map(str, pose),
             *(['--wait-fused'] if wait_for_imu else [])],
        output='screen',
    )
    rviz = None
    if show_rviz:
        desktop = desktop_environment()
        rviz_config = build_rviz_config(root / 'map1124_toolbox.rviz', record)
        rviz = Node(
            package='rviz2', executable='rviz2', name='map1124_localization_rviz',
            arguments=['-d', str(rviz_config), '-f', 'map'],
            env={**desktop, **ROS_ENV, 'ROS_LOG_DIR': str(record)}, output='screen',
        )
    critical = ((ekf, 'Odometry EKF'), (map_server, 'Map Server'), (localizer, 'AMCL'),
                (scan_adapter, 'Scan adapter'))
    if readonly_base:
        critical += ((base, 'Read-only controller relay'),)
    return [
        *(SetEnvironmentVariable(name=name, value=value) for name, value in ROS_ENV.items()),
        SetEnvironmentVariable(name='ROS_LOG_DIR', value=str(record)),
        LogInfo(msg=f'Parking localization ROS domain 42 (local only). Session files: {record}'),
        LogInfo(msg=f'Odometry mode: {odometry_mode}'),
        RegisterEventHandler(OnProcessExit(
            target_action=seed, on_exit=lambda event, ctx: finish_seeding(event, ctx, rviz=rviz))),
        *(RegisterEventHandler(OnProcessExit(
            target_action=action, on_exit=lambda event, ctx, name=name: stop_session(event, ctx, name=name)))
          for action, name in critical),
        base, lidar, ekf, gyro_tf, laser_tf, model, scan_adapter, map_server, localizer, seed,
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('workspace', default_value='/home/wheeltec/hec_extension_20261123'),
        DeclareLaunchArgument('map_yaml', default_value='', description='Saved map YAML to load.'),
        DeclareLaunchArgument('readonly_base', default_value='false', choices=['true', 'false'],
                              description='Receive S100 telemetry through an O_RDONLY serial relay.'),
        DeclareLaunchArgument('base_velocity_topic', default_value=LOCKED_INPUTS['/cmd_vel'],
                              description='Velocity input when the physical controller is enabled.'),
        DeclareLaunchArgument('odometry_mode', default_value='wheel_imu', choices=['wheel', 'wheel_imu']),
        DeclareLaunchArgument('initialize_after_fused_odometry', default_value='false',
                              choices=['true', 'false'], description='Wait for wheel and gyro inputs before seeding AMCL.'),
        DeclareLaunchArgument('show_rviz', default_value='true', choices=['true', 'false'],
                              description='Open RViz after localization is ready.'),
        DeclareLaunchArgument('initial_x', default_value='0.0368', description='Initial map x in metres'),
        DeclareLaunchArgument('initial_y', default_value='0.0176', description='Initial map y in metres'),
        DeclareLaunchArgument('initial_yaw', default_value='-0.3271', description='Initial map yaw in radians'),
        OpaqueFunction(function=prepare),
    ])


def initialize(x, y, yaw, *, require_fusion=False):
    from geometry_msgs.msg import PoseWithCovarianceStamped
    from lifecycle_msgs.msg import State, Transition
    from lifecycle_msgs.srv import ChangeState, GetState
    from nav_msgs.msg import OccupancyGrid, Odometry
    import rclpy
    from rclpy.qos import QoSProfile, DurabilityPolicy, qos_profile_sensor_data
    from rclpy.time import Time
    from sensor_msgs.msg import LaserScan
    from tf2_ros import Buffer, TransformListener

    rclpy.init(args=[])
    node = rclpy.create_node('map1124_parking_initializer')
    buffer = Buffer()
    listener = TransformListener(buffer, node)
    received = {}
    durable = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)

    def subscribe(message, topic, qos):
        node.create_subscription(message, topic, lambda msg: received.__setitem__(topic, msg), qos)

    def await_condition(predicate, label, timeout=20):
        deadline = monotonic() + timeout
        while not predicate():
            if not rclpy.ok():
                raise RuntimeError(f'Interrupted while waiting for {label}.')
            if monotonic() >= deadline:
                raise TimeoutError(f'Timed out waiting for {label}.')
            rclpy.spin_once(node, timeout_sec=0.2)

    def activate(target):
        client = node.create_client(ChangeState, target + '/change_state')
        if not client.wait_for_service(timeout_sec=15):
            raise RuntimeError(f'Missing lifecycle service for {target}.')
        stages = ((Transition.TRANSITION_CONFIGURE, State.PRIMARY_STATE_INACTIVE),
                  (Transition.TRANSITION_ACTIVATE, State.PRIMARY_STATE_ACTIVE))
        for transition, expected_state in stages:
            request = ChangeState.Request()
            request.transition.id = transition
            future = client.call_async(request)
            try:
                await_condition(future.done, f'{target} transition {transition}', timeout=12)
            except TimeoutError:
                client.remove_pending_request(future)
                # The node can finish a transition even if DDS loses its reply.
                state_client = node.create_client(GetState, target + '/get_state')
                try:
                    if not state_client.wait_for_service(timeout_sec=4):
                        raise
                    state = state_client.call_async(GetState.Request())
                    await_condition(state.done, f'{target} lifecycle state', timeout=4)
                    current = state.result().current_state
                    if current.id != expected_state:
                        raise
                    print(f'{target} reached {current.label} after a missed reply.', flush=True)
                finally:
                    node.destroy_client(state_client)
            else:
                if not future.result().success:
                    raise RuntimeError(f'{target} rejected lifecycle transition {transition}.')

    try:
        subscribe(OccupancyGrid, MAP_TOPIC, durable)
        subscribe(LaserScan, SCAN, qos_profile_sensor_data)
        subscribe(Odometry, '/odom', qos_profile_sensor_data)
        pose_topic = AMCL_POSE_TOPIC
        subscribe(PoseWithCovarianceStamped, pose_topic, durable)
        publisher = node.create_publisher(PoseWithCovarianceStamped, '/map1124_localization/initialpose', 5)
        activate(MAP_SERVER)
        activate(AMCL)
        await_condition(
            lambda: publisher.get_subscription_count() > 0 and
            all(topic in received for topic in (MAP_TOPIC, SCAN, '/odom')) and
            buffer.can_transform('odom_combined', 'laser', Time()),
            'loaded map, scan, wheel odometry and sensor TF',
        )
        if require_fusion:
            from patrol_fusion_ready import wait_for_fusion

            print('Waiting for calibrated IMU and wheel odometry before initializing AMCL.', flush=True)
            wait_for_fusion(node, timeout=900)
        velocity = received['/odom'].twist.twist
        wheel_speed = (velocity.linear.x, velocity.linear.y, velocity.angular.z)
        if not all(math.isfinite(value) and abs(value) <= 0.01 for value in wheel_speed):
            raise RuntimeError('Wheel odometry indicates motion. Park before initializing.')

        initial = PoseWithCovarianceStamped()
        if require_fusion:
            initial.header.stamp = buffer.lookup_transform('odom_combined', 'base_footprint', Time()).header.stamp
        else:
            initial.header.stamp = node.get_clock().now().to_msg()
        initial.header.frame_id = 'map'
        initial.pose.pose.position.x, initial.pose.pose.position.y = x, y
        initial.pose.pose.orientation.z = math.sin(yaw / 2)
        initial.pose.pose.orientation.w = math.cos(yaw / 2)
        initial.pose.covariance[0] = initial.pose.covariance[7] = 0.12 ** 2
        initial.pose.covariance[35] = math.radians(5.0) ** 2
        publisher.publish(initial)
        await_condition(lambda: pose_topic in received and
                        buffer.can_transform('map', 'map1124_model_base_link', Time()),
                        'AMCL pose and map-to-model TF')
        print('AMCL initialized from the parked pose with position and heading covariance.', flush=True)
    finally:
        listener.unregister()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    if len(sys.argv) not in (5, 6) or sys.argv[1] != '--initialize' or sys.argv[5:] not in ([], ['--wait-fused']):
        raise SystemExit('Start this file using ros2 launch <path to launch file>.')
    initialize(*map(float, sys.argv[2:5]), require_fusion=len(sys.argv) == 6)
