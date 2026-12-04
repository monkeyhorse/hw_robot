"""Export pinned official weights to static FP32 ONNX; never download implicitly."""
import hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
os.environ['YOLO_AUTOINSTALL']='false'
os.environ['YOLO_CONFIG_DIR']=str(ROOT/'runs/yolo-settings')

def main():
    import torch,onnx,ultralytics
    from ultralytics import YOLO
    torch.set_num_threads(2)
    folder=ROOT/'models/yolov8';rows=[]
    for source in json.loads((folder/'source_manifest.json').read_text()):
        path=folder/source['file']
        if hashlib.sha256(path.read_bytes()).hexdigest()!=source['sha256']:raise ValueError('Source hash mismatch')
        exported=Path(YOLO(str(path)).export(format='onnx',imgsz=640,opset=17,simplify=False,dynamic=False,nms=False,batch=1,device='cpu'))
        model=onnx.load(str(exported));onnx.checker.check_model(model)
        rows.append(dict(file=exported.name,sha256=hashlib.sha256(exported.read_bytes()).hexdigest(),source_sha256=source['sha256'],bytes=exported.stat().st_size))
    (folder/'onnx_manifest.json').write_text(json.dumps(dict(ultralytics=ultralytics.__version__,torch=torch.__version__,opset=17,input=[1,3,640,640],precision='FP32',models=rows),indent=2))
if __name__=='__main__':main()
