#!/bin/bash
set -e
source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1
exec python3 -B "$HOME/.local/share/homeguard-family/vehicle.py"
