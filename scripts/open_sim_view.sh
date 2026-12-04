#!/usr/bin/env bash
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 "$ROOT/scripts/ensure_operator_world.py"
server_age=$(ps -C gzserver -o etimes=,stat= | awk '$2 !~ /^Z/ {print $1; exit}')
for viewer in $(pgrep -u "$(id -u)" -x gzclient || true); do
  viewer_age=$(ps -p "$viewer" -o etimes= | tr -d ' ')
  if [ "${1:-}" = '--reconnect' ] || [ "${viewer_age:-0}" -gt "${server_age:-0}" ] || ! tr '\0' '\n' < "/proc/$viewer/environ" | grep -x 'GAZEBO_IP=127.0.0.1' >/dev/null; then
    echo '关闭旧的三维查看窗口，重新连接当前世界（不停止机器人或仿真服务）。'
    kill -TERM "$viewer" 2>/dev/null || true
    for attempt in 1 2 3; do
      if ! kill -0 "$viewer" 2>/dev/null; then break; fi
      sleep 1
    done
    if kill -0 "$viewer" 2>/dev/null; then kill -KILL "$viewer" 2>/dev/null || true; fi
  else
    echo '当前世界的三维窗口已运行；画面冻结时可加 --reconnect 重新连接。'
    exit 0
  fi
done
source /opt/ros/humble/setup.bash
export DISPLAY="${DISPLAY:-:0}"
if [ -z "${XAUTHORITY:-}" ] && [ -f "/run/user/$(id -u)/gdm/Xauthority" ]; then
  export XAUTHORITY="/run/user/$(id -u)/gdm/Xauthority"
fi
export LIBGL_ALWAYS_SOFTWARE=1
export GAZEBO_MODEL_PATH="/opt/ros/humble/share/turtlebot3_gazebo/models:/usr/share/gazebo-11/models"
export GAZEBO_MODEL_DATABASE_URI=""
export GAZEBO_IP=127.0.0.1
export GAZEBO_MASTER_URI=http://127.0.0.1:11345
echo '正在打开家庭世界三维窗口，关闭窗口后本终端才会返回。'
exec gzclient --verbose
