"""Reassemble YOLOv8 detect heads into the existing decoded tensor layout."""
import numpy as np


def decode_heads(outputs, size, classes):
    if len(outputs) != 3:
        raise ValueError('Expected three YOLOv8 detection head tensors')
    scales = []
    for output, stride in zip(outputs, (8, 16, 32)):
        side = size // stride
        expected = (1, 64 + classes, side, side)
        head = np.asarray(output, dtype=np.float32)
        if head.shape != expected or not np.isfinite(head).all():
            raise ValueError(f'Expected detection head {expected}, got {head.shape}')
        bins = head[0, :64].reshape(4, 16, -1)
        weights = np.exp(bins - bins.max(axis=1, keepdims=True))
        distances = (weights * np.arange(16, dtype=np.float32)[None, :, None]).sum(axis=1) / weights.sum(axis=1)
        row, col = np.indices((side, side), dtype=np.float32).reshape(2, -1)
        anchors = np.stack((col, row)) + 0.5
        leading, trailing = distances[:2], distances[2:]
        centers = (anchors + (trailing - leading) * 0.5) * stride
        sizes = (leading + trailing) * stride
        logits = head[0, 64:].reshape(classes, -1)
        scores = 1 / (1 + np.exp(-np.clip(logits, -80, 80)))
        scales.append(np.concatenate((centers, sizes, scores), axis=0))
    return np.concatenate(scales, axis=1)[None]
