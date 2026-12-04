#!/usr/bin/env bash
set -e
source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"
export ROS_DOMAIN_ID="${HOMEGUARD_ROS_DOMAIN_ID:-42}"
export ROS_LOCALHOST_ONLY="${HOMEGUARD_ROS_LOCALHOST_ONLY:-1}"
release="${HOMEGUARD_RELEASE:-$HOME/homeguard/current}"
export PYTHONPATH="$release/rknn:$release/camera${PYTHONPATH:+:$PYTHONPATH}"
exec "$release/runtime/venv/bin/python" -B "$(dirname "${BASH_SOURCE[0]}")/vision_console.py" \
    --face-model "$release/rknn/models/yunet.rknn" \
    --camera-launch "$release/camera/astra_rgb_only.launch.py" "$@"
