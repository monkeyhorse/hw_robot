"""Scene-fixture subprocess, separate from robot and perception workers."""
import argparse
import json
from pathlib import Path
from .presets import validate_preset
from .scenario_control import set_window,set_lamp,set_occlusion,set_extended


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',type=Path,required=True)
    args=parser.parse_args()
    preset=validate_preset(json.loads(args.config.read_text(encoding='utf-8')))
    set_window(preset['window'])
    set_lamp(preset['lamp'])
    set_occlusion(preset['occlusion'])
    from .risk_fixtures import DEFAULTS
    set_extended(preset.get('extended',DEFAULTS))
    print(json.dumps({'applied':preset}))


if __name__=='__main__':main()
