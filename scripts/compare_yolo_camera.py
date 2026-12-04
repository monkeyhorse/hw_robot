"""Run both image-only patrol adapters on the same saved ROS camera observations."""
import argparse,hashlib,json,shutil,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from perception.external_human_pose import ExternalHumanPoseDetector

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--camera-dir',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    sources=[p for p in sorted(args.camera_dir.glob('*.jpg')) if any(p.name.startswith('risk_'+n+'-') for n in ('visitor','elder','child')) and '.vision.' not in p.name]
    if len(sources)!=3:raise ValueError('Expected exactly three original person-point observations')
    rows=[]
    for profile in ('edge','enhanced'):
        folder=args.output/profile;folder.mkdir(parents=True,exist_ok=True)
        for source in sources:
            target=folder/source.name;shutil.copy2(source,target)
            result=ExternalHumanPoseDetector(profile).detect(target)
            if result.predicted_label=='model_unavailable':raise RuntimeError(result.reason)
            rows.append(dict(source=str(source),sha256=hashlib.sha256(source.read_bytes()).hexdigest(),profile=profile,result=result.to_dict()))
    (args.output/'summary.json').write_text(json.dumps(dict(scope='Same actual saved ROS camera images; simplified Gazebo human geometry, not real household validation',rows=rows),ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS',len(rows),'image-only patrol adapter calls')
if __name__=='__main__':main()
