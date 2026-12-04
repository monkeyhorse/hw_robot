"""Run selected S100 models on RK3588 or the ONNX CPU reference."""
import argparse
import hashlib
import json
from pathlib import Path
import time

import cv2
import numpy as np

from perception.base import read_image
from perception.yolov8 import decode, letterbox
from rknn_heads import decode_heads

ROOT = Path(__file__).resolve().parent


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f'Model checksum mismatch: {path}')


class Model:
    def __init__(self, name, backend='rknn', core='auto'):
        self.backend = backend
        self.entry = json.loads((ROOT/'models.json').read_text(encoding='utf-8'))[name]
        self.rknn = None
        self.output_layout = 'yolov8_decoded'
        stem = ROOT/'models'/name
        if backend == 'rknn':
            from rknnlite.api import RKNNLite

            path = stem.with_suffix('.rknn')
            record = json.loads(path.with_suffix('.rknn.json').read_text(encoding='utf-8'))
            if record['onnx_sha256'] != self.entry['onnx_sha256'] or record['platform'] != 'rk3588':
                raise ValueError('RKNN build manifest does not match the selected model and platform')
            verify(path, record['rknn_sha256'])
            self.output_layout = record['output_layout']
            mask = {'auto': RKNNLite.NPU_CORE_AUTO, 'all': RKNNLite.NPU_CORE_0_1_2}[core]
            self.rknn = RKNNLite()
            try:
                if self.rknn.load_rknn(str(path)) != 0 or self.rknn.init_runtime(core_mask=mask) != 0:
                    raise RuntimeError('RKNN Lite failed to load or initialize the NPU model')
                self.forward = lambda tensor: self.rknn.inference(
                    inputs=[np.ascontiguousarray(tensor.transpose(0, 2, 3, 1))], data_format=['nhwc'])
            except BaseException:
                self.close()
                raise
        else:
            import onnxruntime as ort

            path = stem.with_suffix('.onnx')
            verify(path, self.entry['onnx_sha256'])
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            session = ort.InferenceSession(str(path), sess_options=options, providers=['CPUExecutionProvider'])
            input_name = session.get_inputs()[0].name
            self.forward = lambda tensor: session.run(None, {input_name: tensor})

    def infer(self, image, threshold):
        started = time.perf_counter()
        tensor, geometry = letterbox(image, self.entry['size'])
        forward_start = time.perf_counter()
        outputs = self.forward(tensor)
        forward_end = time.perf_counter()
        if outputs is None:
            raise RuntimeError('No YOLO outputs')
        names = {int(k): v for k, v in self.entry['names'].items()}
        if self.output_layout == 'yolov8_detect_heads':
            raw = decode_heads(outputs, self.entry['size'], len(names))
        elif self.output_layout == 'yolov8_decoded' and len(outputs) == 1:
            raw = np.asarray(outputs[0], dtype=np.float32)
        else:
            raise RuntimeError(f'Unexpected YOLO output layout: {self.output_layout}')
        detections = decode(raw, geometry, names,
                            pose=self.entry['task']=='pose', threshold=threshold)
        return {'forward_ms': round((forward_end-forward_start)*1000, 3),
                'total_ms': round((time.perf_counter()-started)*1000, 3),
                'detections': detections}

    def close(self):
        if self.rknn is not None:
            self.rknn.release()
            self.rknn = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', choices=tuple(json.loads((ROOT/'models.json').read_text(encoding='utf-8'))))
    parser.add_argument('images', type=Path, nargs='+')
    parser.add_argument('--backend', choices=('rknn', 'onnx'), default='rknn')
    parser.add_argument('--core', choices=('auto', 'all'), default='auto')
    parser.add_argument('--threshold', type=float, default=.25)
    parser.add_argument('--repeat', type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1 or not 0 < args.threshold < 1:
        parser.error('Use a positive repeat count and a threshold between 0 and 1')
    cv2.setNumThreads(2)
    model = Model(args.model, args.backend, args.core)
    try:
        for path in args.images:
            image = read_image(path)
            model.infer(image, args.threshold)  # warm up before recording latency
            results = [model.infer(image, args.threshold) for _ in range(args.repeat)]
            record = results[-1]
            record.update(model=args.model, image=str(path), backend=args.backend,
                          core=args.core if args.backend == 'rknn' else None,
                          repeats=args.repeat,
                          forward_p50_ms=float(np.median([r['forward_ms'] for r in results])),
                          total_p95_ms=float(np.percentile([r['total_ms'] for r in results], 95)))
            print(json.dumps(record, ensure_ascii=False))
    finally:
        model.close()


if __name__ == '__main__':
    main()
