"""Local file/camera CLI. A camera is opened only with an explicit --camera flag."""
import argparse,sys,time,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from pc_vision.session import run_session

if __name__=='__main__':
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--input',type=Path);group.add_argument('--camera',type=int)
    parser.add_argument('--profile',choices=['edge','enhanced'],default='edge');parser.add_argument('--max-frames',type=int,default=60);parser.add_argument('--duration',type=float,default=30)
    parser.add_argument('--scene',type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'runs/pc-vision'/('session-'+time.strftime('%Y%m%d-%H%M%S')));args=parser.parse_args()
    scene=json.loads(args.scene.read_text(encoding='utf-8')) if args.scene else None
    run_session(args.camera if args.camera is not None else args.input,args.output,args.profile,camera=args.camera is not None,max_frames=args.max_frames,duration=args.duration,scene=scene)
    print(args.output/'report.html')
