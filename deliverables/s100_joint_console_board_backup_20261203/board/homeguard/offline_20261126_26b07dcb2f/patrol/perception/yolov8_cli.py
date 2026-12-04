"""Image-only inference entry point usable by the existing patrol backend."""
import argparse,json
from pathlib import Path
from .yolov8 import YoloProfileDetector,annotate
from .base import read_image

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--profile',choices=['edge','enhanced'],default='edge');parser.add_argument('--image',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    result=YoloProfileDetector(args.profile).detect(args.image)
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result.to_dict(),ensure_ascii=False,indent=2),encoding='utf-8')
    if 'channels' in result.metrics:
        import cv2
        cv2.imwrite(str(args.output.with_suffix('.jpg')),annotate(read_image(args.image),result.metrics))
    return 0
if __name__=='__main__':raise SystemExit(main())
