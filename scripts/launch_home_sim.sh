#!/usr/bin/env bash
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if ps -C gzserver -o stat= | grep -qv '^[[:space:]]*Z'; then
  echo 'A Gazebo server already exists. Stop it before launching a fresh home world.' >&2
  exit 1
fi
source /opt/ros/humble/setup.bash
export GAZEBO_MODEL_PATH="/opt/ros/humble/share/turtlebot3_gazebo/models:/usr/share/gazebo-11/models"
export GAZEBO_MODEL_DATABASE_URI=""
# Server and desktop viewer run inside the same VM. Avoid advertising the
# disconnected bridged NIC when the VM also has a working NAT interface.
export GAZEBO_IP=127.0.0.1
export GAZEBO_MASTER_URI=http://127.0.0.1:11345
export FASTRTPS_DEFAULT_PROFILES_FILE="$ROOT/simulation/fastdds_udp.xml"
python3 "$ROOT/tools/build_home_sim.py"
python3 "$ROOT/tools/build_nav2_params.py"
exec ros2 launch nav2_bringup tb3_simulation_launch.py \
  world:="$ROOT/simulation/home/home.world" map:="$ROOT/simulation/home/home.yaml" \
  params_file:="$ROOT/simulation/home/nav2_params.yaml" \
  x_pose:=-3.0 y_pose:=-2.0 headless:="${HEADLESS:-True}" use_rviz:=False
