"""Detect faces with YuNet and compare SFace features with an existing local gallery."""

import hashlib
import json
from pathlib import Path
import time

import cv2
import numpy as np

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
        embedding_path = Path(detector_path).with_name('sface.rknn')
        manifest = json.loads(embedding_path.with_suffix('.rknn.json').read_text(encoding='utf-8'))
        gallery = json.loads(gallery_path.read_text(encoding='utf-8')) if gallery_path.is_file() else {'members': []}
        members = gallery['members']
        if members and (gallery.get('schema') != 1 or gallery.get('model_sha256') != manifest['onnx_sha256']):
            raise ValueError('Face gallery belongs to a different SFace model')
        self.members = [(member['name'], np.asarray(member['templates'], dtype=np.float32))
                        for member in members if member['templates']]
        for _, templates in self.members:
            if templates.ndim != 2 or templates.shape[1] != 128 or not np.isfinite(templates).all():
                raise ValueError('Invalid enrolled SFace templates')
        self.detector = YuNetRKNN(detector_path)
        self.recognizer = None
        self.cache = []
        try:
            if self.members:
                self.recognizer = SFaceRKNN(embedding_path, manifest)
        except BaseException:
            self.close()
            raise

    def match(self, embedding, *, diagnostics=False):
        scores = sorted(((float(np.max(templates @ embedding)), name)
                         for name, templates in self.members), reverse=True)
        similarity, name = scores[0]
        margin = similarity - scores[1][0] if len(scores) > 1 else 1.
        if similarity >= .5 and margin >= .05:
            verdict = {'identity': 'registered', 'name': name}
        else:
            verdict = {'identity': 'unmatched'}
        if diagnostics:
            verdict.update(similarity=similarity, margin=margin if len(scores) > 1 else None)
        return verdict

    def align_small_face(self, frame, box, threshold, on_small_face=None):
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
        aligned = None
        refined = None
        if closest is not None and iou(closest['box'], expected) >= .5:
            points = np.asarray(closest['landmarks'])
            if (points.shape == (5, 2) and np.isfinite(points).all() and (points >= 0).all()
                    and (points < (zoomed.shape[1], zoomed.shape[0])).all()):
                try:
                    aligned = align_face(zoomed, points)
                    refined = closest
                except (ValueError, np.linalg.LinAlgError):
                    pass
        if on_small_face is not None:
            on_small_face(box, zoomed, refined, aligned)
        return aligned

    def infer(self, frame, threshold, *, on_small_face=None, diagnostics=False):
        result = self.detector.infer(frame, threshold)
        now = time.monotonic()
        # A diagnostic sample must represent a fresh comparison, not a reused verdict.
        previous = [] if diagnostics else [row for row in self.cache if now - row['at'] < .45]
        self.cache = []
        remaining = 2
        for detection in result['detections']:
            points = detection.pop('landmarks')
            box = detection['box']
            if not self.members:
                detection['identity'] = 'gallery_empty'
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
            signature = None if diagnostics else cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA)
            cached = max(previous, key=lambda row: iou(box, row['box']), default=None)
            if (cached is not None and len(result['detections']) == 1 and iou(box, cached['box']) >= .72
                    and cached['small'] == small
                    and cv2.mean(cv2.absdiff(signature, cached['signature']))[0] <= 12):
                verdict = cached['verdict']
                stamp = cached['at']
                previous.remove(cached)
            elif remaining:
                remaining -= 1
                aligned = (self.align_small_face(frame, box, threshold, on_small_face)
                           if small else align_face(frame, points))
                if aligned is None:
                    detection['identity'] = 'face_small'
                    continue
                verdict = self.match(self.recognizer.feature(aligned), diagnostics=diagnostics)
                stamp = now
            else:
                detection['identity'] = 'checking'
                continue
            detection.update(verdict)
            if not diagnostics:
                self.cache.append({'box': box, 'verdict': verdict, 'at': stamp, 'signature': signature, 'small': small})
        result['registered_members'] = len(self.members)
        return result

    def close(self):
        try:
            if self.recognizer is not None:
                self.recognizer.close()
        finally:
            self.detector.close()
