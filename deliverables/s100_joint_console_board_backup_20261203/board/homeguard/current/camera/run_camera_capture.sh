#!/usr/bin/env bash
set -e
cd "$(dirname "${BASH_SOURCE[0]}")"
source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"
exec /usr/bin/python3 -B camera_capture.py "$@"
