"""RK3588 YuNet inference with the OpenCV YuNet box decoder."""

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np


SIZE = 640
STRIDES = (8, 16, 32)
OUTPUT_NAMES = tuple(f'{head}_{stride}' for head in ('cls', 'obj', 'bbox', 'kps') for stride in STRIDES)
OUTPUT_SHAPES = tuple((1, (SIZE // stride) ** 2, width) for width in (1, 1, 4, 10) for stride in STRIDES)


def decode_boxes(outputs, width, height, threshold):
    if outputs is None or tuple(output.shape for output in outputs) != OUTPUT_SHAPES:
        raise ValueError('Unexpected YuNet outputs')
    candidates = []
    for index, stride in enumerate(STRIDES):
        classes, objects, offsets = (outputs[index + 3 * head][0] for head in range(3))
        scores = np.sqrt(np.clip(classes[:, 0], 0, 1) * np.clip(objects[:, 0], 0, 1))
        indices = np.flatnonzero(scores >= threshold)
        rows, columns = np.divmod(indices, SIZE // stride)
        centers = (offsets[indices, :2] + np.column_stack((columns, rows))) * stride
        sizes = np.exp(offsets[indices, 2:]) * stride
        for corner, size, score in zip(centers - sizes / 2, sizes, scores[indices]):
            x, y = np.maximum(corner, 0)
            right, bottom = np.minimum(corner + size, (width, height))
            if right > x and bottom > y:
                candidates.append((float(x), float(y), float(right - x), float(bottom - y), float(score)))
    if not candidates:
        return []
    boxes, scores = [row[:4] for row in candidates], [row[4] for row in candidates]
    keep = cv2.dnn.NMSBoxes(boxes, scores, threshold, 0.3, top_k=5000)
    return [
        {'label': 'face', 'confidence': scores[index], 'box': [x, y, x+w, y+h]}
        for index in np.asarray(keep, dtype=int).reshape(-1)
        for x, y, w, h in (boxes[index],)
    ]


class YuNetRKNN:
    def __init__(self, path):
        from rknnlite.api import RKNNLite

        path = Path(path)
        manifest = json.loads(path.with_suffix('.rknn.json').read_text(encoding='utf-8'))
        if (manifest['platform'] != 'rk3588' or manifest['input_size'] != SIZE
                or tuple(manifest['output_names']) != OUTPUT_NAMES
                or hashlib.sha256(path.read_bytes()).hexdigest() != manifest['rknn_sha256']):
            raise ValueError('YuNet RKNN file does not match its manifest')
        self.runtime = RKNNLite()
        try:
            if self.runtime.load_rknn(str(path)) != 0 or self.runtime.init_runtime() != 0:
                raise RuntimeError('YuNet RKNN failed to initialize on the NPU')
        except BaseException:
            self.close()
            raise

    def infer(self, frame, threshold=0.9):
        height, width = frame.shape[:2]
        scale = min(1, SIZE / max(width, height))
        size = max(1, round(width * scale)), max(1, round(height * scale))
        if size != (width, height):
            frame = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
        padded = np.zeros((1, SIZE, SIZE, 3), dtype=np.float32)
        padded[0, :size[1], :size[0]] = frame
        outputs = self.runtime.inference(inputs=[padded], data_format=['nhwc'])
        detections = decode_boxes(outputs, *size, threshold)
        for detection in detections:
            detection['box'] = [coordinate * factor for coordinate, factor in zip(
                detection['box'], (width / size[0], height / size[1]) * 2)]
        return {'detections': detections}

    def close(self):
        if self.runtime is not None:
            self.runtime.release()
            self.runtime = None
