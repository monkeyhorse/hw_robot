"""Image-only subprocess adapter. Does not read Gazebo model state."""
import json,subprocess,time,os
from pathlib import Path
from .base import Detector,DetectionResult

class ExternalHumanPoseDetector(Detector):
    def __init__(self,profile=None):
        if profile not in (None,'edge','enhanced'):raise ValueError('Unknown vision profile')
        self.profile=profile
    def detect(self,image_path):
        root=Path(__file__).resolve().parents[1]
        python=root/'.venv/bin/python' if os.name=='posix' else root/'.venv/Scripts/python.exe'
        if os.name=='nt':
            import sys
            python=Path(sys.executable)
        if self.profile:
            python=root/('.venv-yolo/bin/python' if os.name=='posix' else '.venv-yolo/Scripts/python.exe')
        output=Path(str(image_path)+'.vision.json');started=time.perf_counter()
        try:
            module='perception.yolov8_cli' if self.profile else 'perception.human_pose_cli'
            extra=['--profile',self.profile] if self.profile else []
            subprocess.run([str(python),'-m',module,*extra,'--image',str(image_path),'--output',str(output)],cwd=root,capture_output=True,text=True,check=True,timeout=35)
            record=json.loads(output.read_text(encoding='utf-8'));record['metrics']['end_to_end_ms']=round((time.perf_counter()-started)*1000,3)
            return DetectionResult(**record)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            return DetectionResult('UNCERTAIN','model_unavailable',0.,'yolov8_onnx_cpu' if self.profile else 'opencv_zoo_mediapipe_onnx_cpu','真实图像模型无法确认：'+str(exc))
