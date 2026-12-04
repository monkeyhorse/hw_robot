#!/usr/bin/env bash
set -eo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if python3 "$ROOT/scripts/check_operator_port.py"; then
  :
else
  check_status=$?
  if [ "$check_status" -eq 10 ]; then
    exit 0
  fi
  exit "$check_status"
fi
source /opt/ros/humble/setup.bash
export FASTRTPS_DEFAULT_PROFILES_FILE="$ROOT/simulation/fastdds_udp.xml"
cd "$ROOT"
exec .venv/bin/python -m uvicorn operator_ui.service:create_app --factory --host 0.0.0.0 --port 8000
