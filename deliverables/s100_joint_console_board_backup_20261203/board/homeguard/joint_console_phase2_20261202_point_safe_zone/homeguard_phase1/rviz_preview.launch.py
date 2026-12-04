"""Start only planning and grid production for the parked HOMEGUARD session."""

from pathlib import Path

from launch import LaunchDescription
from launch_ros.actions import Node


PREFIX = "/homeguard_preview"


def generate_launch_description():
    profile = str(Path(__file__).with_name("rviz_preview.yaml"))
    nodes = ["planner_server", "controller_server"]
    return LaunchDescription([
        Node(package="nav2_planner", executable="planner_server", namespace=PREFIX,
             parameters=[profile], output="screen"),
        Node(package="nav2_controller", executable="controller_server", namespace=PREFIX,
             remappings=[("cmd_vel", f"{PREFIX}/unconnected_velocity"),
                         ("follow_path", f"{PREFIX}/unconnected_follow_path")],
             parameters=[profile], output="screen"),
        Node(package="nav2_lifecycle_manager", executable="lifecycle_manager", name="lifecycle_manager",
             namespace=PREFIX, parameters=[{"autostart": True, "node_names": nodes}], output="screen"),
    ])
