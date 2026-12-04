"""Read-only readiness audit; unknown details cannot be accepted as integrated."""
import argparse,json
from pathlib import Path

def audit(config):
    missing=[]
    if not config.get('official_manual'):missing.append('official_manual')
    for key in ('architecture','os','ram_gb'):
        if not config.get('compute',{}).get(key):missing.append('compute.'+key)
    for key in ('chassis','lidar','rgb_depth_camera','gas_smoke','touchscreen','microphone_speaker'):
        if not config.get('interfaces',{}).get(key):missing.append('interfaces.'+key)
    for key in ('verified_physical_stop','tested_on_official_hardware'):
        if config.get(key) is not True:missing.append(key)
    return {'status':'READY_FOR_REVIEW' if not missing else 'NOT_READY','missing':missing,'scope':'Configuration/evidence checklist only; does not prove physical integration'}
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--config',type=Path,default=Path(__file__).resolve().parents[1]/'configs/hardware_readiness.json');parser.add_argument('--output',type=Path);args=parser.parse_args()
    result=audit(json.loads(args.config.read_text(encoding='utf-8')))
    if args.output:args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))
