"""Read-only local inventory. Run on Atlas; never sends velocity or changes configuration."""
from __future__ import annotations
import argparse
import glob
import json
import platform
import shutil
import subprocess
from datetime import datetime
from pathlib import Path


def probe(command):
    if not shutil.which(command[0]):
        return {'command': command, 'status': 'UNAVAILABLE'}
    try:
        result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=12)
        return {'command': command, 'returncode': result.returncode,
                'stdout': result.stdout[:16000], 'stderr': result.stderr[:2000]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'command': command, 'status': 'ERROR', 'error': str(exc)}


def inventory(include_ros=False):
    commands = [['uname', '-m'], ['lscpu'], ['free', '-h'], ['df', '-h'],
                ['python3', '--version'], ['npu-smi', 'info'], ['lsusb'], ['ip', '-br', 'addr']]
    if include_ros:
        commands += [['ros2', 'node', 'list'], ['ros2', 'topic', 'list', '-t'], ['ros2', 'action', 'list', '-t']]
    os_release = Path('/etc/os-release')
    return {'schema': 1, 'status': 'INVENTORY_ONLY', 'verified_on_official_hardware': False,
            'captured_at': datetime.now().astimezone().isoformat(), 'platform': platform.platform(),
            'os_release': os_release.read_text() if os_release.is_file() else None,
            'ros_directories': glob.glob('/opt/ros/*'), 'ascend_directories': glob.glob('/usr/local/Ascend/*'),
            'device_aliases': glob.glob('/dev/wheeltec*'),
            'probes': [probe(c) for c in commands]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ros', action='store_true', help='Query ROS discovery after sourcing vendor environment')
    parser.add_argument('--output', type=Path, help='Optional local JSON output; otherwise print only')
    args = parser.parse_args()
    text = json.dumps(inventory(args.ros), ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding='utf-8')
    print(text)


if __name__ == '__main__':
    main()
