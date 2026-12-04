"""Independent postprocessing check against pinned Ultralytics ONNX predictor."""
import json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ['YOLO_CONFIG_DIR']=str(ROOT/'runs/yolo-settings')
from perception.yolov8 import YoloModel
from perception.base import read_image

def main():
    import numpy as np
    from ultralytics import YOLO
    rows=[]
    manifest=json.loads((ROOT/'data/public_samples/manifest.json').read_text(encoding='utf-8'))
    for filename in ('yolov8n.onnx','yolov8s.onnx','yolov8n-pose.onnx','yolov8s-pose.onnx'):
        pose='pose' in filename;ours=YoloModel(filename,pose=pose);reference=YOLO(str(ROOT/'models/yolov8'/filename),task='pose' if pose else 'detect')
        for entry in manifest['entries']:
            image=read_image(ROOT/entry['image']);result=ours.infer(image)['detections']
            expected=reference.predict(image,imgsz=640,conf=.25,iou=.45,rect=False,device='cpu',verbose=False,max_det=100)[0]
            a=np.array([[*r['box'],r['confidence']] for r in result]);b=np.column_stack([expected.boxes.xyxy.numpy(),expected.boxes.conf.numpy()])
            # Both implementations order by confidence. Full class labels checked as well.
            if a.shape!=b.shape or not np.allclose(a,b,atol=.02,rtol=1e-4):raise AssertionError((filename,entry['id'],a.shape,b.shape))
            if [r['label'] for r in result]!=[expected.names[int(c)] for c in expected.boxes.cls.numpy()]:raise AssertionError('Class mismatch')
            if pose and result:
                if not np.allclose(np.array([r['keypoints'] for r in result]),expected.keypoints.data.numpy(),atol=.02,rtol=1e-4):raise AssertionError('Keypoint mismatch')
            rows.append(dict(model=filename,sample=entry['id'],detections=len(result),passed=True))
    path=ROOT/'runs/yolov8-comparison/decode_parity.json';path.write_text(json.dumps(rows,indent=2));print('PASS',len(rows),'model/sample comparisons')
if __name__=='__main__':main()
