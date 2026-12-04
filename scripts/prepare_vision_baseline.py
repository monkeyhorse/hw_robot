"""Freeze local YOLOv8 CPU outputs for future Atlas comparison; no download or training."""
from __future__ import annotations
import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--images', type=Path, nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output directory already exists; choose a new baseline version')
    import cv2
    import numpy as np
    import onnxruntime as ort
    from perception.yolov8 import YoloModel, letterbox
    models = [YoloModel('yolov8n.onnx'), YoloModel('yolov8n-pose.onnx', pose=True)]
    args.output.mkdir(parents=True)
    manifest = {'schema': 1, 'scope': 'CPU export comparison only; no household accuracy or NPU claim',
                'python': platform.python_version(), 'opencv': cv2.__version__, 'numpy': np.__version__,
                'onnxruntime': ort.__version__, 'providers': models[0].session.get_providers(),
                'preprocessing_source_sha256': hashlib.sha256((ROOT/'perception/yolov8.py').read_bytes()).hexdigest(),
                'threshold': .25, 'nms_iou': .45, 'samples': []}
    for index, path in enumerate(args.images):
        image = cv2.imread(str(path))
        if image is None:
            raise ValueError(f'Cannot decode {path}')
        tensor, geometry = letterbox(image)
        sample = {'source': str(path.resolve()), 'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                  'geometry': geometry, 'input': f'{index:03d}-input.npy', 'outputs': []}
        np.save(args.output/sample['input'], tensor)
        cv2.imwrite(str(args.output/f'{index:03d}.png'), image)
        for model in models:
            raw = model.session.run(None, {model.input.name: tensor})[0]
            name = f'{index:03d}-{model.filename}.npy'
            np.save(args.output/name, raw)
            from perception.yolov8 import decode
            sample['outputs'].append({'model': model.filename, 'model_sha256': model.sha256,
                                      'raw_output': name, 'shape': list(raw.shape),
                                      'detections': decode(raw, geometry, model.names, model.pose)})
        manifest['samples'].append(sample)
    manifest['artifact_sha256'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                   for p in args.output.iterdir() if p.is_file()}
    (args.output/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(args.output/'manifest.json')


if __name__ == '__main__':
    main()
