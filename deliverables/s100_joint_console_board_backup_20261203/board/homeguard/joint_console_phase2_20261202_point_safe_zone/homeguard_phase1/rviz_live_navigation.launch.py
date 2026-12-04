"""Run the archived S100 patrol navigation through the HOMEGUARD base input."""

import importlib.util
from pathlib import Path

import yaml


def generate_launch_description():
    storage = Path.home() / "hec_extension_20261123/Intermediate_file"
    stage = storage / "homeguard_chat_navigation_20261130"
    probe_prefix = storage / "s100_unified_backup_20261130/install/s100_patrol_bt"
    spec = importlib.util.spec_from_file_location("homeguard_archived_s100", stage / "single_goal.launch.py")
    launch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launch)
    launch.BASE_TOPIC = "/homeguard_drive/base_velocity"
    policy = launch.load_module("s100_backup_policy", probe_prefix / "share/s100_patrol_bt/config/backup_policy.py")

    def prepare(directory, mode, commissioning, speed_profile, *, astra_fusion, short_backup_replan,
                planner_profile, final_backup_test, fast_obstacle_replan):
        if ((mode, commissioning, speed_profile, planner_profile) != ("patrol", "", "baseline", "jetrover")
                or not final_backup_test or not fast_obstacle_replan or astra_fusion or short_backup_replan):
            raise ValueError("Expected the archived JetRover patrol profile with fast replan and final backup")
        settings = yaml.safe_load((directory / "reference_navigation.yaml").read_text())
        bt = settings["bt_navigator"]["ros__parameters"]
        bt["default_nav_to_pose_bt_xml"] = str(Path(__file__).with_name("waypoint_return.xml").resolve(strict=True))
        bt["default_nav_through_poses_bt_xml"] = str((stage / "multiple_goals_disabled.xml").resolve(strict=True))

        policy.enable_planner_probes(settings)

        # Keep HOMEGUARD's deployed costmap geometry and inflation settings.
        global_map = settings["global_costmap"]["global_costmap"]["ros__parameters"]
        local_map = settings["local_costmap"]["local_costmap"]["ros__parameters"]
        global_map["robot_radius"] = 0.20
        global_map["inflation_layer"].update(inflation_radius=0.15, cost_scaling_factor=3.0)
        local_map["inflation_layer"].update(inflation_radius=0.10, cost_scaling_factor=3.0)
        path = stage / "navigation_jetrover.yaml"
        pending = path.with_suffix(".yaml.tmp")
        pending.write_text(yaml.safe_dump(settings, sort_keys=False))
        pending.replace(path)
        return str(path), True

    launch.prepare_parameters = prepare
    launch.launch_nodes = policy.with_probe_runtime(launch.launch_nodes, probe_prefix)
    return launch.generate_launch_description()
