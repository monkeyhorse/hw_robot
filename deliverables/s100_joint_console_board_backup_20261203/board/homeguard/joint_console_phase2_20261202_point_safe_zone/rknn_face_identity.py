"""Detect faces with YuNet and compare SFace features with an existing local gallery."""

import hashlib
import json
from pathlib import Path
from threading import Lock
import time

import cv2
import numpy as np

from homeguard_phase1.face_gallery_reload import FaceGallerySnapshot
from rknn_yunet import YuNetRKNN
from perception.pose_tracking import iou


REFERENCE_POINTS = np.array([
    [38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
    [41.5493, 92.3655], [70.7299, 92.2041],
])
STANDARD_FACE_SIZE = 60
MIN_CROP_FACE_SIZE = 36
SMALL_FACE_SCALE = 3


def align_face(frame, landmarks):
    """Least-squares similarity transform for OpenCV's SFace reference points."""
    source = np.asarray(landmarks, dtype=np.float64)
    mean = source.mean(axis=0)
    centered = source - mean
    power = np.square(centered).sum()
    if not np.isfinite(power) or power <= 1e-8:
        raise ValueError('Face landmarks cannot be aligned')
    reference_mean = REFERENCE_POINTS.mean(axis=0)
    left, singular, right = np.linalg.svd((REFERENCE_POINTS - reference_mean).T @ centered)
    direction = -1 if np.linalg.det(left @ right) < 0 else 1
    scale = (singular[0] + singular[1] * direction) / power
    matrix = scale * (left @ np.diag([1, direction]) @ right)
    transform = np.column_stack((matrix, reference_mean - matrix @ mean))
    return cv2.warpAffine(frame, transform, (112, 112), flags=cv2.INTER_LINEAR)


class SFaceRKNN:
    def __init__(self, path, manifest):
        from rknnlite.api import RKNNLite

        if (manifest['platform'] != 'rk3588' or manifest['embedding_size'] != 128
                or hashlib.sha256(path.read_bytes()).hexdigest() != manifest['rknn_sha256']):
            raise ValueError('SFace RKNN file does not match its manifest')
        self.runtime = RKNNLite()
        try:
            if self.runtime.load_rknn(str(path)) != 0 or self.runtime.init_runtime() != 0:
                raise RuntimeError('SFace RKNN failed to initialize on the NPU')
        except BaseException:
            self.close()
            raise

    def feature(self, aligned):
        rgb = cv2.cvtColor(aligned, cv2.COLOR_BGR2RGB)
        outputs = self.runtime.inference(inputs=[rgb[np.newaxis].astype(np.float32)], data_format=['nhwc'])
        if outputs is None or len(outputs) != 1 or outputs[0].size != 128:
            raise ValueError('Unexpected SFace output')
        embedding = np.ravel(outputs[0]).astype(np.float32)
        norm = np.linalg.norm(embedding)
        if not np.isfinite(norm) or norm < 1e-8:
            raise ValueError('Invalid SFace embedding')
        return embedding / norm

    def close(self):
        if self.runtime is not None:
            self.runtime.release()
            self.runtime = None


class FaceIdentityRKNN:
    def __init__(self, detector_path, gallery_path):
        self.embedding_path = Path(detector_path).with_name('sface.rknn')
        self.manifest = json.loads(self.embedding_path.with_suffix('.rknn.json').read_text(encoding='utf-8'))
        self.gallery = FaceGallerySnapshot(gallery_path, self.manifest['onnx_sha256'])
        self.gallery.refresh()
        self.detector = YuNetRKNN(detector_path)
        self.recognizer = None
        self.cache = []
        self.lock = Lock()
        try:
            self._ensure_recognizer()
        except BaseException:
            self.close()
            raise

    def _ensure_recognizer(self):
        if self.gallery.members and self.recognizer is None:
            self.recognizer = SFaceRKNN(self.embedding_path, self.manifest)

    def match(self, embedding):
        scores = sorted(((float(np.max(templates @ embedding)), name)
                         for name, templates in self.gallery.members or ()), reverse=True)
        if not scores:
            return {'identity': 'unmatched'}
        similarity, name = scores[0]
        margin = similarity - scores[1][0] if len(scores) > 1 else 1.
        if similarity >= .5 and margin >= .05:
            return {'identity': 'registered', 'name': name}
        return {'identity': 'unmatched'}

    def align_small_face(self, frame, box, threshold):
        """Re-detect in a padded crop and align only the original face."""
        x1, y1, x2, y2 = box
        width, height = x2 - x1, y2 - y1
        left = max(0, int(np.floor(x1 - width / 2)))
        top = max(0, int(np.floor(y1 - height / 2)))
        right = min(frame.shape[1], int(np.ceil(x2 + width / 2)))
        bottom = min(frame.shape[0], int(np.ceil(y2 + height / 2)))
        zoomed = cv2.resize(frame[top:bottom, left:right], None,
                            fx=SMALL_FACE_SCALE, fy=SMALL_FACE_SCALE, interpolation=cv2.INTER_CUBIC)
        expected = [(x1 - left) * SMALL_FACE_SCALE, (y1 - top) * SMALL_FACE_SCALE,
                    (x2 - left) * SMALL_FACE_SCALE, (y2 - top) * SMALL_FACE_SCALE]
        candidates = self.detector.infer(zoomed, threshold)['detections']
        closest = max(candidates, key=lambda candidate: iou(candidate['box'], expected), default=None)
        if closest is None or iou(closest['box'], expected) < .5:
            return None
        points = np.asarray(closest['landmarks'])
        if (points.shape != (5, 2) or not np.isfinite(points).all() or (points < 0).any()
                or (points >= (zoomed.shape[1], zoomed.shape[0])).any()):
            return None
        try:
            return align_face(zoomed, points)
        except (ValueError, np.linalg.LinAlgError):
            return None

    def infer(self, frame, threshold):
        with self.lock:
            if self.gallery.refresh():
                self.cache.clear()
            self._ensure_recognizer()
            result = self._infer(frame, threshold)
            if self.gallery.members is not None and not self.gallery.is_current():
                # An in-flight frame can have computed or reused a verdict just before deletion.
                self.cache.clear()
                self.gallery.refresh()
                for detection in result['detections']:
                    detection.pop('name', None)
                    if detection['identity'] in ('registered', 'unmatched', 'gallery_empty'):
                        detection['identity'] = 'checking'
                result['registered_members'] = None
            return result

    def _infer(self, frame, threshold):
        result = self.detector.infer(frame, threshold)
        now = time.monotonic()
        previous = [row for row in self.cache if now - row['at'] < .45]
        self.cache = []
        remaining = 2
        for detection in result['detections']:
            points = detection.pop('landmarks')
            box = detection['box']
            if not self.gallery.members:
                detection['identity'] = 'gallery_empty' if self.gallery.members is not None else 'checking'
                continue
            x1, y1, x2, y2 = map(int, box)
            crop = frame[y1:y2, x1:x2]
            face_size = min(box[2] - box[0], box[3] - box[1])
            if face_size < MIN_CROP_FACE_SIZE or not crop.size:
                detection['identity'] = 'face_small'
                continue
            small = face_size < STANDARD_FACE_SIZE
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            if cv2.Laplacian(gray, cv2.CV_64F).var() < 30:
                detection['identity'] = 'face_blurred'
                continue
            signature = cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA)
            cached = max(previous, key=lambda row: iou(box, row['box']), default=None)
            if (cached is not None and len(result['detections']) == 1 and iou(box, cached['box']) >= .72
                    and cached['small'] == small
                    and cv2.mean(cv2.absdiff(signature, cached['signature']))[0] <= 12):
                verdict = cached['verdict']
                stamp = cached['at']
                previous.remove(cached)
            elif remaining:
                remaining -= 1
                aligned = self.align_small_face(frame, box, threshold) if small else align_face(frame, points)
                if aligned is None:
                    detection['identity'] = 'face_small'
                    continue
                verdict = self.match(self.recognizer.feature(aligned))
                stamp = now
            else:
                detection['identity'] = 'checking'
                continue
            detection.update(verdict)
            self.cache.append({'box': box, 'verdict': verdict, 'at': stamp, 'signature': signature, 'small': small})
        result['registered_members'] = None if self.gallery.members is None else len(self.gallery.members)
        return result

    def close(self):
        with self.lock:
            try:
                if self.recognizer is not None:
                    self.recognizer.close()
                    self.recognizer = None
            finally:
                self.detector.close()
