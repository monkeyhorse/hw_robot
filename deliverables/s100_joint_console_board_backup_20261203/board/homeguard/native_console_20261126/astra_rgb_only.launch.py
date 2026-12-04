"""Astra S color-only preview using the installed vendor settings."""
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import ComposableNodeContainer
from launch_ros.descriptions import ComposableNode
import yaml


def camera_container(context):
    params_file = Path(get_package_share_directory('astra_camera')) / 'params/astra_mini_params.yaml'
    params = yaml.safe_load(params_file.read_text(encoding='utf-8'))
    params.update(enable_color=True, enable_ir=False, enable_depth=False)
    for name in ('color_width', 'color_height', 'color_fps'):
        params[name] = int(LaunchConfiguration(name).perform(context))
    camera = ComposableNode(
        package='astra_camera',
        plugin='astra_camera::OBCameraNodeFactory',
        name='camera',
        namespace='camera',
        parameters=[params],
    )
    return [ComposableNodeContainer(
        name='astra_rgb_only_container',
        namespace='',
        package='rclcpp_components',
        executable='component_container',
        # The profile supplies loopback UDP and SHM explicitly instead of the RMW defaults.
        additional_env={
            'FASTRTPS_DEFAULT_PROFILES_FILE': str(Path(__file__).with_name('astra_fastdds.xml')),
            'ROS_LOCALHOST_ONLY': '0',
        },
        composable_node_descriptions=[camera],
        output='screen',
    )]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('color_width', default_value='640'),
        DeclareLaunchArgument('color_height', default_value='480'),
        DeclareLaunchArgument('color_fps', default_value='30'),
        OpaqueFunction(function=camera_container),
    ])
