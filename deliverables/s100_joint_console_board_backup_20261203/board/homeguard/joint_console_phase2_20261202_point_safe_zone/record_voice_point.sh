#!/usr/bin/env bash
set -e
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
native=${HOMEGUARD_NATIVE_CONSOLE:-$HOME/homeguard/native_console_20261126}
release=${HOMEGUARD_RELEASE:-$HOME/homeguard/current}
source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"
export ROS_DOMAIN_ID="${HOMEGUARD_ROS_DOMAIN_ID:-42}" ROS_LOCALHOST_ONLY=1
export PYTHONPATH="$root:$native:$release/rknn:$release/camera${PYTHONPATH:+:$PYTHONPATH}"
exec "$release/runtime/venv/bin/python" -B -m homeguard_phase1.record_voice_point "$@"
