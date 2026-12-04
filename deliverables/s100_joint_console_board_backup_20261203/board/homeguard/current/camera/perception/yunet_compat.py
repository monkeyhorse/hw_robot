"""OpenCV 4.5.x adapter for the YuNet 2023 ONNX output layout.

Output tensors and coordinate decoding follow OpenCV FaceDetectorYN 4.10.
https://github.com/opencv/opencv/blob/4.10.0/modules/objdetect/src/face_detect.cpp
"""
import cv2
import numpy as np


class YuNet2023:
    strides = (8, 16, 32)
    names = tuple(f'{item}_{stride}' for item in ('cls', 'obj', 'bbox', 'kps')
                  for stride in (8, 16, 32))

    def __init__(self, model_path):
        self.net = cv2.dnn.readNetFromONNX(str(model_path))
        self.input_size = (320, 320)

    def setInputSize(self, size):
        self.input_size = tuple(size)

    def detect(self, image):
        height, width = image.shape[:2]
        if (width, height) != self.input_size:
            raise ValueError('YuNet input size does not match image')
        padded = cv2.copyMakeBorder(image, 0, (-height) % 32, 0, (-width) % 32,
                                    cv2.BORDER_CONSTANT, value=0)
        self.net.setInput(cv2.dnn.blobFromImage(padded))
        outputs = self.net.forward(self.names)
        faces = []
        for i, stride in enumerate(self.strides):
            cls, obj, bbox, keypoints = (outputs[i+j*3][0] for j in range(4))
            scores = np.sqrt(np.clip(cls[:, 0], 0, 1) * np.clip(obj[:, 0], 0, 1))
            keep = np.flatnonzero(scores >= 0.9)
            if not keep.size:
                continue
            rows, cols = np.divmod(keep, padded.shape[1] // stride)
            origins = np.stack((cols, rows), axis=1)
            sizes = np.exp(bbox[keep, 2:]) * stride
            offsets = (bbox[keep, :2] + origins) * stride - sizes / 2
            points = (keypoints[keep].reshape(-1, 5, 2) + origins[:, None, :]) * stride
            faces.append(np.column_stack((offsets, sizes, points.reshape(-1, 10), scores[keep])))
        if not faces:
            return 1, None
        rows = np.concatenate(faces).astype(np.float32)
        if len(rows) > 1:
            keep = cv2.dnn.NMSBoxes(rows[:, :4].astype(int).tolist(), rows[:, 14].tolist(), 0.9, 0.3, top_k=5000)
            rows = rows[np.asarray(keep, dtype=np.intp).reshape(-1)]
        return 1, rows
