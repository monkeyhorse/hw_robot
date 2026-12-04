#!/usr/bin/env bash
set -eo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
workspace="$HOME/hec_extension_20261123"
toolbox="$workspace/src/map1124_toolbox"
profile="$workspace/Intermediate_file/homeguard_recorded_route_retest_20261129/original_profile.launch.py"
logs="$workspace/Intermediate_file/homeguard_live_inspection_20261130"
observation=homeguard-phase1-odom-tf.service
localization=homeguard-live-localization.service
navigation=homeguard-live-navigation.service
selector=homeguard-live-velocity.service
gui=homeguard-joint-console-phase2.service

mkdir -p "$logs"
exec 9>"$logs/live_start.lock"
flock -n 9 || exit 0
source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1
export PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}"
while IFS= read -r entry; do
    case "$entry" in DISPLAY=*|XAUTHORITY=*|XDG_RUNTIME_DIR=*|WAYLAND_DISPLAY=*) export "$entry";; esac
done < <(systemctl --user show-environment)
export DBUS_SESSION_BUS_ADDRESS="unix:path=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/bus"

active() { systemctl --user is-active --quiet "$1"; }
start_unit() {
    local unit=$1
    shift
    systemd-run --user --collect --unit="$unit" \
        --setenv=ROS_DOMAIN_ID=42 --setenv=ROS_LOCALHOST_ONLY=1 --setenv=PYTHONDONTWRITEBYTECODE=1 \
        --setenv="ROS_LOG_DIR=$logs/$unit" --setenv="PYTHONPATH=$PYTHONPATH" \
        --setenv="LD_LIBRARY_PATH=$toolbox/tf2_runtime_arm64:${LD_LIBRARY_PATH:-}" "$@" 9>&-
}

if active "$gui" && active "$localization" && active "$navigation" && active "$selector"; then
    exec "$root/open_phase2.sh"
fi
for unit in "$localization" "$navigation" "$selector"; do
    if active "$unit"; then
        echo "已有实车服务在运行，请先检查当前会话：$unit" >&2
        exit 1
    fi
done
if active "$gui"; then
    settings=$(systemctl --user show "$gui" -p Environment --value)
    [[ " $settings " == *' HOMEGUARD_PHASE2_MOTION=0 '* ]]
fi
if active "$observation"; then
    pose=$(python3 -B - <<'PY'
from threading import Event
from homeguard_phase1.phase2_nav import Navigation

nav = Navigation(Event(), lambda *args, **kwargs: None)
try:
    print("HOMEGUARD_START_POSE", *nav.wait_stopped().pose)
finally:
    nav.close()
PY
    )
    read -r prefix x y yaw <<< "$(grep '^HOMEGUARD_START_POSE ' <<< "$pose")"
else
    read -r x y yaw < "$HOME/homeguard/parking_initial_pose.txt"
fi
test -n "$yaw"
test -f "$profile"
test -n "$DISPLAY"
command -v gnome-terminal >/dev/null

rollback() {
    local status=$?
    trap - EXIT
    if ((status)); then
        systemctl --user stop "$gui" "$navigation" "$selector" "$localization" 2>/dev/null || true
        "$root/open_phase2.sh" || true
    fi
    exit "$status"
}
trap rollback EXIT
systemctl --user stop "$gui" "$observation" 2>/dev/null || true
for port in /dev/wheeltec_controller /dev/wheeltec_lidar; do
    test -c "$port"
    if fuser "$port" 2>/dev/null; then echo "串口仍被占用：$port" >&2; exit 1; fi
done

runner='source /opt/ros/humble/setup.bash && source "$HOME/wheeltec_ros2/install/setup.bash" && exec "$@"'
start_unit "$selector" /bin/bash -c "$runner" _ /usr/bin/python3 -B -m homeguard_phase1.velocity_selector
start_unit "$localization" /bin/bash -c "$runner" _ ros2 launch "$toolbox/s100_parking_localization.launch.py" \
    readonly_base:=false show_rviz:=false odometry_mode:=wheel_imu base_velocity_topic:=/homeguard_drive/base_velocity \
    "initial_x:=$x" "initial_y:=$y" "initial_yaw:=$yaw"
python3 -B "$toolbox/patrol_fusion_ready.py" --timeout 45 --amcl
start_unit "$navigation" /bin/bash -c "$runner" _ ros2 launch "$profile" \
    show_rviz:=false planner_profile:=s100 speed_profile:=baseline astra_fusion:=false short_backup_replan:=false
nav_pid=$(systemctl --user show "$navigation" -p MainPID --value)
deadline=$((SECONDS + 40))
until journalctl --user -b -u "$navigation" "_PID=$nav_pid" --no-pager -o cat | grep 'Managed nodes are active' >/dev/null; do
    if ! active "$navigation" || ((SECONDS >= deadline)); then
        echo '实车 Nav2 未进入 active，检查导航服务日志。' >&2
        exit 1
    fi
    sleep 1
done

timeout 34 python3 -B - <<'PY'
from threading import Event
from homeguard_phase1.phase2_nav import Navigation

nav = Navigation(Event(), lambda *args, **kwargs: None)
try:
    print("HOMEGUARD_LIVE_READY", nav.preflight(require_camera=False).pose)
finally:
    nav.close()
PY

systemd-run --user --collect --unit="$gui" --setenv=HOMEGUARD_FULLSCREEN_ENTRY=1 \
    --setenv=HOMEGUARD_PHASE2_STATS=1 --setenv=HOMEGUARD_PHASE2_MOTION=1 \
    --setenv=HOMEGUARD_ROS_DOMAIN_ID=42 --setenv="ROS_LOG_DIR=$logs/$gui" "$root/run_phase2.sh" 9>&-
gnome-terminal --title='HOMEGUARD 键盘遥控' -- /bin/bash -c "$runner" _ ros2 run wheeltec_robot_keyboard wheeltec_keyboard \
    --ros-args -r cmd_vel:=/homeguard_drive/keyboard_velocity 9>&-
