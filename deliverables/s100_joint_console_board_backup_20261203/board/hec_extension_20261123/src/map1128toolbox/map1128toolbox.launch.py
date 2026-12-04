"""Start a fresh SLAM Toolbox session on the S100."""

from functools import partial
from pathlib import Path
import re
from runpy import run_path
import sys
from tempfile import mkdtemp

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, LogInfo, OpaqueFunction, RegisterEventHandler
from launch.actions import SetEnvironmentVariable
from launch.event_handlers import OnProcessExit
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
import yaml


NAME = 'map1128toolbox'


def prepare(context):
    workspace = Path(__file__).resolve().parents[2]
    name = LaunchConfiguration('map_name').perform(context)
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,47}', name):
        raise ValueError('Map name must start with a letter and contain only letters, digits and underscores.')
    destination = workspace / 'output' / name
    if destination.exists() or destination.is_symlink():
        raise RuntimeError(f'Map name already exists: {destination}')

    shared = run_path(str(workspace / 'src/map1124_toolbox/s100_parking_localization.launch.py'))
    shared['check_ports']()
    include = shared['include_launch']
    previous = workspace / 'Intermediate_file/map1124_toolbox'
    scan_script = previous / 'n10p_fixed_scan.py'
    if not scan_script.is_file():
        raise FileNotFoundError(scan_script)
    driver = Path(get_package_share_directory('turn_on_wheeltec_robot'))
    base = include(driver / 'launch/base_serial.launch.py')
    lidar = include(driver / 'launch/wheeltec_lidar.launch.py')
    model = include(previous / 'map1124_s100_model.launch.py')

    vendor = Path(get_package_share_directory('wheeltec_slam_toolbox'))
    params = vendor / 'config/mapper_params_online_async.yaml'
    with params.open(encoding='utf-8') as stream:
        config = yaml.safe_load(stream)
    if config['slam_toolbox']['ros__parameters'].get('map_file_name'):
        raise RuntimeError(f'Expected a fresh mapping configuration in {params}')

    runtime = workspace / 'Intermediate_file' / name
    runtime.mkdir(parents=True, exist_ok=True)
    record = Path(mkdtemp(prefix='session_', dir=runtime))
    ekf_config = shared['build_ekf_config'](driver / 'config/ekf.yaml', record, 'wheel_imu')
    ekf = Node(
        package='robot_localization', executable='ekf_node', name='ekf_filter_node',
        parameters=[str(ekf_config)], remappings=[('/odometry/filtered', '/odom_combined')],
        output='screen',
    )
    gyro = Node(
        package='tf2_ros', executable='static_transform_publisher', name=name + '_gyro_tf',
        arguments=['--frame-id', 'base_footprint', '--child-frame-id', 'gyro_link'],
    )
    laser = Node(
        package='tf2_ros', executable='static_transform_publisher', name=name + '_laser_tf',
        arguments=['--x', '0.10115', '--z', '0.23618', '--frame-id', 'base_footprint',
                   '--child-frame-id', 'laser'],
    )
    scan_topic = f'/{name}/scan'
    scan = ExecuteProcess(
        cmd=[sys.executable, '-u', str(scan_script), '--ros-args',
             '-r', f'__node:={name}_fixed_scan', '-r', f'/map1124_toolbox/scan:={scan_topic}'],
        output='screen',
    )
    slam = Node(
        package='slam_toolbox', executable='async_slam_toolbox_node', name='slam_toolbox',
        parameters=[str(params), {
            'use_sim_time': False, 'mode': 'mapping', 'odom_frame': 'odom_combined',
            'base_frame': 'base_footprint', 'map_frame': 'map', 'scan_topic': scan_topic,
        }],
        output='screen',
    )
    critical = ((ekf, 'Odometry EKF'), (scan, 'N10P scan adapter'), (slam, 'SLAM Toolbox'))
    return [
        *(SetEnvironmentVariable(name=name, value=value) for name, value in shared['ROS_ENV'].items()),
        SetEnvironmentVariable(name='ROS_LOG_DIR', value=str(record)),
        LogInfo(msg=f'{name} mapping session files: {record}'),
        *(RegisterEventHandler(OnProcessExit(
            target_action=action, on_exit=partial(shared['stop_session'], name=name),
        )) for action, name in critical),
        base, lidar, ekf, gyro, laser, model, scan, slam,
    ]


def generate_launch_description():
    return LaunchDescription([DeclareLaunchArgument('map_name', default_value=NAME),
                              OpaqueFunction(function=prepare)])
