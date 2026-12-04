#!/usr/bin/env bash
set -eo pipefail

root=$(cd -- "$(dirname -- "$0")/../.." && pwd)
toolbox="$root/src/map1124_toolbox"
nav="$root/Intermediate_file/s100_nav2_single_goal_20261125"
run="$root/Intermediate_file/s100_patrol_rgbd_20261126"
mkdir -p "$run"
source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1 ROS_LOG_DIR="$run/verification"
if systemctl --user is-active --quiet s100-jetrover-navigation.service; then
    echo 'JetRover navigation already owns the patrol nodes in ROS domain 42.' >&2
    exit 2
fi
if (( $# > 0 )) && systemctl --user is-active --quiet s100-single-goal-navigation.service; then
    echo 'Stop the existing navigation session before applying new launch arguments.' >&2
    exit 2
fi
common=(--user --collect --setenv=ROS_DOMAIN_ID=42 --setenv=ROS_LOCALHOST_ONLY=1)
nav_tf=()
if [[ -d "$toolbox/tf2_runtime_arm64" ]]; then
    nav_tf+=(--setenv="S100_NAV_TF2_LIBDIR=$toolbox/tf2_runtime_arm64")
fi
ros_shell='source /opt/ros/humble/setup.bash && source "$HOME/wheeltec_ros2/install/setup.bash" && exec "$@"'

start_ros() {
    local unit=$1
    shift
    if ! systemctl --user is-active --quiet "$unit.service"; then
        systemd-run "${common[@]}" --unit="$unit" --working-directory="$root" \
            --setenv=ROS_LOG_DIR="$run/$unit" /bin/bash -c "$ros_shell" _ "$@"
    fi
}

wait_active() {
    local node=$1 unit=$2
    for attempt in {1..12}; do
        if timeout 4 ros2 lifecycle get "$node" 2>/dev/null | grep -Fqx 'active [3]'; then
            printf 'active %s\n' "$node"
            return
        fi
        if ! systemctl --user is-active --quiet "$unit"; then break; fi
        sleep 1
    done
    journalctl --user -u "$unit" -n 50 --no-pager >&2
    return 1
}

if ! systemctl --user is-active --quiet s100-parking-localization; then
    if fuser /dev/wheeltec_controller /dev/wheeltec_lidar >/dev/null 2>&1; then
        echo 'Localization is stopped and a robot device is in use.' >&2
        exit 2
    fi
    start_ros s100-parking-localization ros2 launch "$toolbox/s100_parking_localization.launch.py" \
        odometry_mode:=wheel_imu show_rviz:=false
fi
wait_active /map1124_localization/amcl s100-parking-localization
wait_active /map1124_preview/map_server s100-parking-localization

start_ros s100-astra-rgbd-test ros2 launch "$toolbox/s100_astra_rgbd.launch.py" enable_color:=false
start_ros s100-astra-preview-tf ros2 run tf2_ros static_transform_publisher \
    --x .168160 --y .000078 --z .3347 --roll .0166 --pitch .038 --yaw 0 \
    --frame-id base_footprint --child-frame-id camera_link
start_ros s100-astra-depth-filter python3 -B "$root/src/s100_patrol_recovery/scripts/depth_obstacle_points.py" \
    --ros-args -p input_format:=depth_image -p input_topic:=/camera/depth/image_raw \
    -p depth_image_reliability:=reliable
# Open space can produce no in-range depth. The patrol costmaps require LiDAR.
timeout 12 ros2 topic echo --once --field header --qos-reliability best_effort /scan >/dev/null

display=$(systemctl --user show-environment | sed -n 's/^DISPLAY=//p')
auth=$(systemctl --user show-environment | sed -n 's/^XAUTHORITY=//p')
if [[ -z "$display" || ! -r "$auth" ]] || ! DISPLAY="$display" XAUTHORITY="$auth" xdpyinfo >/dev/null; then
    echo 'The robot desktop display is unavailable.' >&2
    exit 2
fi

if systemctl --user is-active --quiet s100-astra-fusion-preview; then
    systemctl --user stop s100-astra-fusion-preview.service
fi
if ! systemctl --user is-active --quiet s100-single-goal-navigation; then
    # Wheel yaw is weakly weighted during motion until the calibrated gyro is publishing.
    printf 'Waiting for calibrated gyro before starting navigation. Keep the chassis stationary.\n'
    timeout 240 ros2 topic echo --once --field header --qos-reliability best_effort \
        /imu/gyro_calibrated sensor_msgs/msg/Imu >/dev/null
    systemd-run "${common[@]}" "${nav_tf[@]}" --unit=s100-single-goal-navigation --working-directory="$nav" \
        --setenv="DISPLAY=$display" --setenv="XAUTHORITY=$auth" --setenv=QT_QPA_PLATFORM=xcb \
        /bin/bash "$nav/start_navigation.sh" navigation_mode:=patrol speed_profile:=stage_045 \
        astra_fusion:=true show_rviz:=true "$@"
fi
wait_active /bt_navigator s100-single-goal-navigation
start_ros s100-waypoint-follower ros2 launch "$nav/waypoints.launch.py"
wait_active /waypoint_follower s100-waypoint-follower
