"""Package deployment source only, excluding weights, runs, private data and vendor files."""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    files = []
    for folder in ('robotclaw', 'mission', 'perception', 'reporting', 'navigation'):
        files += [p for p in (ROOT/folder).rglob('*.py') if '__pycache__' not in p.parts]
    files += [ROOT/name for name in (
        'scripts/run_collection.py', 'scripts/inspect_robot_environment.py',
        'scripts/prepare_vision_baseline.py', 'configs/atlas_collection.template.json',
        'configs/s100_collection.template.json', 'configs/collection_gazebo.example.json', 'tests/test_collection.py',
        'tests/test_ros2_backend_config.py', 'docs/hardware/collection_quickstart.md',
        'docs/hardware/atlas_reproduction_guide.md', 'requirements.txt')]
    files += list((ROOT/'docs/hardware').glob('*.md'))
    files += [ROOT/'docs/hardware/wheeltec_files.csv', ROOT/'docs/hardware/s100_source_inventory.json']
    files = sorted(set(files))
    manifest = {'schema': 1, 'scope': 'Source preparation only; no ROS or hardware execution verified',
                'files': {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.output, 'x', zipfile.ZIP_DEFLATED) as archive:
        for p in files:
            archive.write(p, p.relative_to(ROOT).as_posix())
        archive.writestr('bundle_manifest.json', json.dumps(manifest, indent=2))
    print(args.output)


if __name__ == '__main__':
    main()
