#!/usr/bin/env bash
set -e
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "$root/map_profile.sh"
native=${HOMEGUARD_NATIVE_CONSOLE:-$HOME/homeguard/native_console_20261126}
release=${HOMEGUARD_RELEASE:-$HOME/homeguard/current}
patrol=${HOMEGUARD_PATROL:-$HOME/homeguard/offline_20261126_26b07dcb2f/patrol}
source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"
export ROS_DOMAIN_ID="${HOMEGUARD_ROS_DOMAIN_ID:-42}"
export ROS_LOCALHOST_ONLY="${HOMEGUARD_ROS_LOCALHOST_ONLY:-1}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
if [[ -z "${QT_QPA_PLATFORM:-}" && "${HOMEGUARD_PHASE2:-0}" == 1 && -n "${DISPLAY:-}" ]] &&
   timeout 2 xprop -root _NET_CLIENT_LIST >/dev/null 2>&1; then
    export QT_QPA_PLATFORM=xcb
fi
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-wayland}"
export PYTHONPATH="$root:$native:$release/rknn:$release/camera:$patrol${PYTHONPATH:+:$PYTHONPATH}"
if [[ "${HOMEGUARD_PHASE2:-0}" == 1 && -z "${HOMEGUARD_MQ2_PORT:-}" && -r "$root/gas_serial_port" ]]; then
    HOMEGUARD_MQ2_PORT=$(head -n 1 -- "$root/gas_serial_port")
    export HOMEGUARD_MQ2_PORT
fi
exec "$release/runtime/venv/bin/python" -B -m homeguard_phase1.console \
    --face-model "$release/rknn/models/yunet.rknn" \
    --camera-launch "$native/astra_rgb_only.launch.py" "$@"
