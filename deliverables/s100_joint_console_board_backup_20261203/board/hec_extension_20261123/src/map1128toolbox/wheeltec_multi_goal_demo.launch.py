"""Run the original WHEELTEC Nav2 planners and multi-goal tree on map1128toolbox."""

from copy import deepcopy
import os
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
import yaml


DEFAULT_OUTBOUND_SPEED = 0.40
DEFAULT_OUTBOUND_REVERSE_SPEED = 0.10
DEFAULT_RETURN_SPEED = 0.30
DEFAULT_OUTBOUND_ANGULAR_LIMIT = 1.0


def write_short_backup_tree(source, destination):
    tree = ET.parse(source)
    recovery = tree.find(".//RecoveryNode[@name='NavigateRecovery']")
    recovery.set("number_of_retries", "8")
    pipeline = recovery.find("PipelineSequence")
    rate = pipeline.find("RateController")
    planner_retry = rate.find("RecoveryNode")
    planner, clear_global = list(planner_retry)
    rate.remove(planner_retry)
    rate.append(planner)

    # A failed replan writes an empty path. Halt FollowPath before clearing
    # the map, then retry the whole pipeline after two global update periods.
    recovery.remove(pipeline)
    retry = ET.Element("RecoveryNode", name="RetryAfterMapUpdate", number_of_retries="1")
    recovery.insert(0, retry)
    retry.append(pipeline)
    refresh = ET.SubElement(retry, "Sequence", name="RefreshGlobalMap")
    refresh.append(clear_global)
    ET.SubElement(refresh, "Wait", wait_duration="2")
    actions = recovery.find(".//RoundRobin[@name='RecoveryActions']")
    ET.SubElement(actions.find("Sequence"), "Wait", wait_duration="2")
    spin = actions.find("Spin")
    index = list(actions).index(spin)
    actions.remove(spin)
    observe = ET.Element("Sequence", name="TurnAndObserve")
    actions.insert(index, observe)
    spin.set("spin_dist", "0.5236")
    observe.append(spin)
    ET.SubElement(observe, "Wait", wait_duration="2")
    for backup in tree.iter("BackUp"):
        backup.set("backup_dist", "0.10")
        backup.set("time_allowance", "3.0")
    for follow in tree.iter("FollowPath"):
        follow.attrib.setdefault("goal_checker_id", "goal_checker")
    ET.indent(tree, space="  ")
    tree.write(destination, encoding="utf-8")
    return str(destination.resolve())


def start_navigation(context):
    session = Path(LaunchConfiguration("session_directory").perform(context))
    vendor_share = Path(get_package_share_directory("wheeltec_nav2"))
    tree_share = Path(get_package_share_directory("nav2_bt_navigator")) / "behavior_trees"
    vendor_config = vendor_share / "param/wheeltec_params/param_brushless_senior_diff.yaml"
    config = yaml.safe_load(vendor_config.read_text())
    controller = config["controller_server"]["ros__parameters"]
    controller["FollowPath"].update(
        vx_max=DEFAULT_OUTBOUND_SPEED, vx_min=-DEFAULT_OUTBOUND_REVERSE_SPEED,
        wz_max=DEFAULT_OUTBOUND_ANGULAR_LIMIT,
    )
    controller["goal_checker"]["yaw_goal_tolerance"] = 0.20
    controller["goal_checker_plugins"] = ["goal_checker", "patrol_reapproach_goal_checker"]
    controller["patrol_reapproach_goal_checker"] = {
        **controller["goal_checker"],
        "xy_goal_tolerance": 0.08,
        "stateful": False,
    }
    controller["controller_plugins"].append("FollowPathReturn")
    controller["FollowPathReturn"] = deepcopy(controller["FollowPath"])
    controller["FollowPathReturn"].update(vx_max=DEFAULT_RETURN_SPEED, vx_min=-DEFAULT_RETURN_SPEED)
    # Used only for the short, previously traversed departure retreat.
    controller["controller_plugins"].append("DepartureRetreat")
    controller["DepartureRetreat"] = {
        "plugin": "nav2_regulated_pure_pursuit_controller::RegulatedPurePursuitController",
        "desired_linear_vel": 0.05, "lookahead_dist": 0.12,
        "use_velocity_scaled_lookahead_dist": False, "allow_reversing": True,
        "use_rotate_to_heading": False, "use_collision_detection": True,
        "regulated_linear_scaling_min_speed": 0.035, "min_approach_linear_velocity": 0.035,
        "approach_velocity_scaling_dist": 0.08,
    }
    controller["goal_checker_plugins"].append("departure_retreat_checker")
    controller["departure_retreat_checker"] = {
        **controller["goal_checker"], "xy_goal_tolerance": 0.015,
        "yaw_goal_tolerance": 0.5, "stateful": False,
    }
    navigator = config["bt_navigator"]["ros__parameters"]
    for mode in ("to_pose", "through_poses"):
        navigator[f"default_nav_{mode}_bt_xml"] = write_short_backup_tree(
            tree_share / f"navigate_{mode}_w_replanning_and_recovery.xml",
            session / f"navigate_{mode}_short_backup.xml",
        )
    global_map = config["global_costmap"]["global_costmap"]["ros__parameters"]
    global_map["static_layer"]["map_topic"] = "/map1124_preview/map"
    planner = config["planner_server"]["ros__parameters"]
    planner["planner_plugins"].append("PatrolReapproachGrid")
    planner["PatrolReapproachGrid"] = deepcopy(planner["GridBased"])
    planner["PatrolReapproachGrid"]["tolerance"] = 0.05

    config["velocity_smoother"] = {"ros__parameters": {
        "odom_topic": "/odom_combined",
    }}
    config["behavior_server"] = {"ros__parameters": {
        "max_rotational_vel": 0.35, "min_rotational_vel": 0.16, "rotational_acc_lim": 0.45,
        "global_frame": "odom_combined",
        "robot_base_frame": "base_footprint",
    }}
    generated = session / "navigation_parameters.yaml"
    generated.write_text(yaml.safe_dump(config, sort_keys=False))
    raw_velocity = "/wheeltec_multi_demo/cmd_vel_raw"
    family_drive = os.environ.get("HOMEGUARD_FAMILY_DRIVE") == "1"
    base_velocity = "/map1124_parking/disabled/cmd_vel" if family_drive else "/homeguard_drive/base_velocity"
    software = [
        ("nav2_controller", "controller_server", [("cmd_vel", raw_velocity)]),
        ("nav2_smoother", "smoother_server", []),
        ("nav2_planner", "planner_server", []),
        ("nav2_behaviors", "behavior_server", [("cmd_vel", base_velocity)]),
        ("nav2_bt_navigator", "bt_navigator", []),
        ("nav2_waypoint_follower", "waypoint_follower", []),
        ("nav2_velocity_smoother", "velocity_smoother", [
            ("cmd_vel", raw_velocity), ("cmd_vel_smoothed", base_velocity),
        ]),
    ]
    nodes = [
        Node(package=package, executable=name, name=name, output="screen",
             parameters=[str(generated), {"use_sim_time": False}], remappings=remaps)
        for package, name, remaps in software
    ]
    heading_behavior = "homeguard_heading_behavior"
    nodes.append(Node(
        package="nav2_behaviors", executable="behavior_server", name=heading_behavior, output="screen",
        parameters=[{
            **config["behavior_server"]["ros__parameters"],
            "use_sim_time": False,
            "behavior_plugins": ["homeguard_heading_spin"],
            "homeguard_heading_spin.plugin": "nav2_behaviors/Spin",
            "max_rotational_vel": 0.20,
            "min_rotational_vel": 0.16,
            "rotational_acc_lim": 0.45,
        }],
        remappings=[("cmd_vel", base_velocity)],
    ))
    if family_drive:
        nodes.append(ExecuteProcess(cmd=[sys.executable, "-B", "-m", "homeguard_phase1.velocity_selector"],
                                    output="screen"))
    nodes.append(Node(
        package="nav2_lifecycle_manager", executable="lifecycle_manager",
        name="lifecycle_manager_navigation", output="screen",
        parameters=[{"use_sim_time": False, "autostart": True,
                      "node_names": [name for _, name, _ in software] + [heading_behavior]}],
    ))
    return nodes


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("session_directory"),
        OpaqueFunction(function=start_navigation),
    ])
