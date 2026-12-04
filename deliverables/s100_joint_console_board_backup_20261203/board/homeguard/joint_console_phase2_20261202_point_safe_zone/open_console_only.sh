#!/usr/bin/env bash
set -e
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
exec "$root/start_live_inspection.sh" --console-only
