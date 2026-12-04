#!/usr/bin/env bash
set -eo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
workspace="$HOME/hec_extension_20261123"
toolbox="$workspace/src/map1124_toolbox"
profile="$workspace/src/map1128toolbox/wheeltec_multi_goal_demo.launch.py"
logs="$workspace/Intermediate_file/homeguard_live_inspection_20261130"
observation=homeguard-phase1-odom-tf.service
localization=homeguard-live-localization.service
navigation=homeguard-live-navigation.service
gui=homeguard-joint-console-phase2.service
source "$root/map_profile.sh"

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
check_localization_map() {
    local pid
    pid=$(systemctl --user show "$localization" -p MainPID --value)
    if ! grep -Fxzq -- "map_yaml:=$HOMEGUARD_MAP_YAML" "/proc/$pid/cmdline"; then
        printf '定位服务使用的地图与所选地图不符或无法确认（%s），请在现场建图页重新加载地图。\n' "$HOMEGUARD_MAP_YAML" >&2
        return 1
    fi
}
start_unit() {
    local unit=$1
    shift
    systemd-run --user --collect --unit="$unit" \
        --setenv="HOMEGUARD_FAMILY_DRIVE=${HOMEGUARD_FAMILY_DRIVE:-1}" \
        --setenv=ROS_DOMAIN_ID=42 --setenv=ROS_LOCALHOST_ONLY=1 --setenv=PYTHONDONTWRITEBYTECODE=1 \
        --setenv="ROS_LOG_DIR=$logs/$unit" --setenv="PYTHONPATH=$PYTHONPATH" \
        --setenv="LD_LIBRARY_PATH=$toolbox/tf2_runtime_arm64:${LD_LIBRARY_PATH:-}" "$@" 9>&-
}

start_console() {
    local motion="${1:-1}"
    systemd-run --user --collect --unit="$gui" --setenv=HOMEGUARD_FULLSCREEN_ENTRY=1 \
        --property=KillMode=mixed --property=TimeoutStopSec=30s \
        --setenv=HOMEGUARD_PHASE2_STATS=1 --setenv="HOMEGUARD_PHASE2_MOTION=$motion" \
        --setenv="HOMEGUARD_SITE_OPEN_RVIZ=${HOMEGUARD_SITE_OPEN_RVIZ:-0}" \
        --setenv="HOMEGUARD_SITE_OPEN_MAPPING=${HOMEGUARD_SITE_OPEN_MAPPING:-0}" \
        --setenv=HOMEGUARD_ROS_DOMAIN_ID=42 --setenv="ROS_LOG_DIR=$logs/$gui" "$root/run_phase2.sh" 9>&-
}

raise_console() {
    local pid
    pid=$(systemctl --user show "$gui" -p MainPID --value)
    if journalctl --user -u "$gui" "_PID=$pid" -o cat --no-pager -n 160 |
        grep -F 'PHASE2_WINDOW fullscreen=' >/dev/null; then
        systemctl --user kill --kill-who=main --signal=SIGUSR1 "$gui"
    fi
}

mapping_active() {
    [[ -f "$workspace/Intermediate_file/homeguard_site_mapping/session.json" ]] ||
        active homeguard-site-mapping.service ||
        timeout 4s ros2 node list --no-daemon 2>/dev/null | grep -E '/slam_toolbox$' >/dev/null
}

startup_status() {
    local wait_seconds=${1:-12} status
    if status="$(timeout "$((wait_seconds + 5))s" python3 -B -m homeguard_phase1.startup_status --timeout "$wait_seconds")"; then
        printf '%s\n' "$status" | tee "$logs/startup_status.txt"
    else
        printf '%s\n' 'HOMEGUARD_STARTUP_WAIT 暂时无法确认实时传感器数据。' | tee "$logs/startup_status.txt"
    fi
}

ports_available() {
    local port
    for port in /dev/wheeltec_controller /dev/wheeltec_lidar; do
        if [[ ! -c "$port" ]]; then
            printf '设备未就绪 %s\n' "$port"
            return 1
        fi
        if fuser "$port" >/dev/null 2>&1; then
            printf '串口仍被占用 %s\n' "$port"
            return 1
        fi
    done
}

if mapping_active; then
    if active "$gui"; then raise_console; else HOMEGUARD_SITE_OPEN_MAPPING=1 start_console 0; fi
    printf '%s\n' 'HOMEGUARD_STARTUP_MAPPING 建图正在运行，已打开联合控制台。'
    exit 0
fi

if [[ "${1:-}" == --console-only ]]; then
    if active "$localization" && active "$navigation"; then check_localization_map; fi
    if active "$gui"; then
        raise_console
    elif active "$localization" && active "$navigation"; then
        start_console 1
    else
        start_console 0
    fi
    exit 0
fi

if active homeguard-live-velocity.service; then
    echo "旧速度仲裁服务仍在运行，请先结束旧导航会话。"
    exit 1
fi
if active "$localization" && active "$navigation"; then
    check_localization_map
    if active "$gui"; then
        settings=$(systemctl --user show "$gui" -p Environment --value)
        if [[ " $settings " == *' HOMEGUARD_PHASE2_MOTION=1 '* &&
              " $settings " != *' HOMEGUARD_SITE_OPEN_MAPPING=1 '* ]]; then
            raise_console
            startup_status
            exit 0
        fi
        systemctl --user stop "$gui"
    fi
    start_console
    startup_status 45
    exit 0
fi
for unit in "$localization" "$navigation"; do
    if active "$unit"; then
        echo "已有实车服务在运行，请先检查当前会话：$unit" >&2
        exit 1
    fi
done
if active "$gui"; then
    settings=$(systemctl --user show "$gui" -p Environment --value)
    [[ " $settings " == *' HOMEGUARD_PHASE2_MOTION=0 '* || " $settings " == *' HOMEGUARD_SITE_OPEN_MAPPING=1 '* ]]
fi
was_observing=false
if active "$observation"; then
    was_observing=true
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
elif [[ -n "$HOMEGUARD_MAP_INITIAL_POSE" ]]; then
    read -r x y yaw <<< "$HOMEGUARD_MAP_INITIAL_POSE"
else
    read -r x y yaw < "$HOME/homeguard/parking_initial_pose.txt"
fi
test -n "$yaw"
test -f "$profile"
test -n "$DISPLAY"

if ! $was_observing && ! port_status="$(ports_available)"; then
    if active "$gui"; then raise_console; else start_console 0; fi
    printf 'HOMEGUARD_STARTUP_WAIT %s，实车服务暂未启动。\n' "$port_status" | tee "$logs/startup_status.txt"
    exit 0
fi

runner='source /opt/ros/humble/setup.bash && source "$HOME/wheeltec_ros2/install/setup.bash" && exec "$@"'
start_localization() {
    local unit=$1 readonly=$2
    start_unit "$unit" /bin/bash -c "$runner" _ ros2 launch "$toolbox/s100_parking_localization.launch.py" \
        "readonly_base:=$readonly" show_rviz:=false odometry_mode:=wheel_imu \
        base_velocity_topic:=/homeguard_drive/base_velocity "map_yaml:=$HOMEGUARD_MAP_YAML" \
        "initial_x:=$x" "initial_y:=$y" "initial_yaw:=$yaw"
}

rollback() {
    local status=$?
    trap - EXIT
    if ((status)); then
        systemctl --user stop "$gui" "$navigation" "$localization" 2>/dev/null || true
        if $was_observing; then start_localization "$observation" true || true; fi
        HOMEGUARD_SITE_OPEN_MAPPING=1 start_console 0 || true
    fi
    exit "$status"
}
trap rollback EXIT
systemctl --user stop "$gui" "$observation" 2>/dev/null || true
ports_available

start_localization "$localization" false
python3 -B "$toolbox/patrol_fusion_ready.py" --timeout 45 --amcl
start_unit "$navigation" /bin/bash -c "$runner" _ ros2 launch "$profile" "session_directory:=$logs"
nav_pid=$(systemctl --user show "$navigation" -p MainPID --value)
deadline=$((SECONDS + 40))
until journalctl --user -u "$navigation" "_PID=$nav_pid" --no-pager -o cat | grep 'Managed nodes are active' >/dev/null; do
    if ! active "$navigation" || ((SECONDS >= deadline)); then
        echo '实车 Nav2 未进入 active，检查导航服务日志。' >&2
        exit 1
    fi
    sleep 1
done

timeout 34 python3 -B - <<'PY'
from threading import Event
from time import sleep
from homeguard_phase1.phase2_nav import Navigation, NavigationError

for attempt in range(3):
    nav = Navigation(Event(), lambda *args, **kwargs: None)
    try:
        print("HOMEGUARD_LIVE_READY", nav.preflight(require_camera=False).pose)
        break
    except NavigationError as error:
        if attempt == 2 or '参数服务不可用' not in str(error):
            raise
        print(f"等待实车参数服务：{error}", flush=True)
    finally:
        nav.close()
    sleep(2)
PY

check_localization_map
start_console
trap - EXIT
startup_status 45
