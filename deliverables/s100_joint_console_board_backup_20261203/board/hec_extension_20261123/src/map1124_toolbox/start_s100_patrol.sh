#!/usr/bin/env bash
set -eo pipefail

if [[ $# != 0 && $# != 3 ]]; then
    printf 'Usage: %s [map_x_m map_y_m yaw_rad]\n' "$0" >&2
    exit 2
fi

source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1
toolbox=$(cd -- "$(dirname -- "$0")" && pwd)
root=$(cd -- "$toolbox/../.." && pwd)
profile=$root/Intermediate_file/s100_fast_obstacle_replan_20261128
waypoints=$root/Intermediate_file/s100_nav2_single_goal_20261125/waypoints.launch.py
tf_runtime=$toolbox/tf2_runtime_arm64
export LD_LIBRARY_PATH="$tf_runtime${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export ROS_LOG_DIR="$profile/boot_logs"

localization=s100-parking-localization.service
navigation=s100-jetrover-navigation.service
follower=s100-waypoint-follower.service
rviz=s100-patrol-rviz.service
runner='source /opt/ros/humble/setup.bash && source "$HOME/wheeltec_ros2/install/setup.bash" && exec "$@"'
exec 9>"$profile/patrol_start.lock"
flock -n 9 || { printf '%s\n' 'S100 patrol is already starting.' >&2; exit 1; }

active() { systemctl --user is-active --quiet "$1"; }

run_service() {
    local unit=$1
    shift
    systemd-run --user --collect --unit="$unit" --working-directory="$profile" \
        --setenv=ROS_DOMAIN_ID=42 --setenv=ROS_LOCALHOST_ONLY=1 \
        --setenv="ROS_LOG_DIR=$profile/boot_logs" --setenv="LD_LIBRARY_PATH=$LD_LIBRARY_PATH" \
        "$@" 9>&-
}

wait_active() {
    local node=$1 unit=$2 deadline=$((SECONDS + 40))
    while ((SECONDS < deadline)) && active "$unit"; do
        if timeout 4 ros2 lifecycle get "$node" 2>/dev/null | grep -qx 'active \[3\]'; then return 0; fi
        sleep 1
    done
    printf '%s did not become active. See journalctl --user -u %s.\n' "$node" "$unit" >&2
    return 1
}

if active s100-single-goal-navigation.service; then
    printf '%s\n' 'Another S100 navigation service is running.' >&2
    exit 1
fi
if active "$navigation" && [[ $(systemctl --user show --value -p WorkingDirectory "$navigation") != "$profile" ]]; then
    printf '%s\n' 'A different navigation profile is running.' >&2
    exit 1
fi

if ! active "$localization"; then
    pose=()
    if [[ $# == 3 ]]; then pose=("initial_x:=$1" "initial_y:=$2" "initial_yaw:=$3"); fi
    run_service "$localization" /bin/bash -c "$runner" _ ros2 launch \
        "$toolbox/s100_parking_localization.launch.py" show_rviz:=false odometry_mode:=wheel_imu \
        initialize_after_fused_odometry:=true "${pose[@]}"
elif [[ $# == 3 ]]; then
    printf '%s\n' 'Localization is already running. Set a new initial pose in RViz while stopped.' >&2
    exit 2
fi

printf '%s\n' 'Waiting for wheel/IMU fusion and the AMCL map pose. Keep the S100 stationary during calibration.'
python3 -B "$toolbox/patrol_fusion_ready.py" --timeout 925 --amcl

if ! active "$navigation"; then
    run_service "$navigation" /bin/bash -c "$runner" _ ros2 launch "$profile/single_goal.launch.py" \
        planner_profile:=jetrover astra_fusion:=false show_rviz:=false \
        final_backup_test:=true fast_obstacle_replan:=true
fi
if ! active "$follower"; then
    run_service "$follower" /bin/bash -c "$runner" _ ros2 launch "$waypoints"
fi
if ! active "$rviz"; then
    display_options=()
    while IFS= read -r setting; do display_options+=("--setenv=$setting"); done < <(
        systemctl --user show-environment | grep -E '^(DISPLAY|XAUTHORITY)=' || true
    )
    run_service "$rviz" --setenv=QT_QPA_PLATFORM=xcb "${display_options[@]}" \
        /bin/bash -c "$runner" _ rviz2 -d "$toolbox/s100_navigation.rviz" -f map \
        --ros-args -r __node:=s100_single_goal_rviz
fi

wait_active /bt_navigator "$navigation"
wait_active /waypoint_follower "$follower"
systemctl --user is-active --quiet "$rviz"
printf '%s\n' 'S100 patrol is ready in RViz.'
