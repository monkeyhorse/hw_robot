"""Start the Astra driver for the patrol depth projection."""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import ComposableNodeContainer
from launch_ros.descriptions import ComposableNode
from launch_ros.parameter_descriptions import ParameterValue
import yaml


def generate_launch_description():
    share = Path(get_package_share_directory("astra_camera"))
    params = yaml.safe_load((share / "params/astra_mini_params.yaml").read_text())
    params.update(
        enable_color=ParameterValue(LaunchConfiguration("enable_color"), value_type=bool),
        enable_depth=True,
        enable_ir=False,
        # The depth optical axes are fixed on this mount. Keep their calibrated geometry.
        tf_publish_rate=0.0,
    )
    return LaunchDescription([
        DeclareLaunchArgument("enable_color", default_value="true", choices=["true", "false"]),
        ComposableNodeContainer(
            name="s100_astra_rgbd_container",
            namespace="",
            package="rclcpp_components",
            executable="component_container",
            composable_node_descriptions=[ComposableNode(
                package="astra_camera", plugin="astra_camera::OBCameraNodeFactory",
                namespace="camera", name="camera", parameters=[params],
            )],
            output="screen",
        ),
    ])
