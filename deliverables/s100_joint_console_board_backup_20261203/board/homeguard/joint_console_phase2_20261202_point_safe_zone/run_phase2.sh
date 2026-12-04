#!/usr/bin/env bash
set -e
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export HOMEGUARD_PHASE2=1
exec "$root/run_phase1.sh" "$@"
