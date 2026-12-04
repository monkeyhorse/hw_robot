#!/usr/bin/env bash
set -euo pipefail

workspace=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
export ROS_DOMAIN_ID=42 ROS_LOCALHOST_ONLY=1
exec bash "$workspace/Intermediate_file/map1124_toolbox/save_map1124_toolbox.sh" \
    "$workspace" map1128toolbox
