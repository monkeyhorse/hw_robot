"""Save the stationary robot's current map pose through the inspection point store."""

import argparse
import json
import subprocess
import sys
from time import monotonic, sleep

from .inspection_points import PointStore, recorded_pose
from .site_mapping import in_progress
from .telemetry import TelemetryReader


def require_saved_map_localization():
    if in_progress():
        raise ValueError("建图还在进行，请先保存地图并完成定位")
    active = subprocess.run(
        ["systemctl", "--user", "is-active", "--quiet", "homeguard-live-localization.service"],
        timeout=2, check=False,
    )
    if active.returncode:
        raise ValueError("请先在保存的地图上启动实车定位")


def record_current_point(name):
    require_saved_map_localization()
    reader = TelemetryReader(publish_route=False)
    reader.start()
    try:
        deadline = monotonic() + 4.0
        while True:
            snapshot = reader.snapshot()
            if snapshot.error:
                raise ValueError("车机定位数据暂时无法读取")
            try:
                recorded_pose(snapshot, "巡检点")
            except ValueError:
                if monotonic() >= deadline:
                    raise
                sleep(0.1)
            else:
                require_saved_map_localization()
                return PointStore().record(snapshot, [], voice_name=name, navigation_only=True)
    finally:
        reader.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="?")
    args = parser.parse_args()
    try:
        point = record_current_point(args.name)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"录入失败：{exc}", file=sys.stderr)
        return 1
    print(json.dumps({"name": point["name"], "voice_name": point.get("voice_name")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
