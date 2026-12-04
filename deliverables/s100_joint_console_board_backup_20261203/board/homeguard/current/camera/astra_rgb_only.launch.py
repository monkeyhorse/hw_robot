"""Astra S color-only preview using the installed vendor settings."""
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import ComposableNodeContainer
from launch_ros.descriptions import ComposableNode
import yaml


def generate_launch_description():
    params_file = Path(get_package_share_directory('astra_camera')) / 'params/astra_mini_params.yaml'
    params = yaml.safe_load(params_file.read_text(encoding='utf-8'))
    params.update(enable_color=True, enable_ir=False, enable_depth=False)
    camera = ComposableNode(
        package='astra_camera',
        plugin='astra_camera::OBCameraNodeFactory',
        name='camera',
        namespace='camera',
        parameters=[params],
    )
    return LaunchDescription([ComposableNodeContainer(
        name='astra_rgb_only_container',
        namespace='',
        package='rclcpp_components',
        executable='component_container',
        composable_node_descriptions=[camera],
        output='screen',
    )])
