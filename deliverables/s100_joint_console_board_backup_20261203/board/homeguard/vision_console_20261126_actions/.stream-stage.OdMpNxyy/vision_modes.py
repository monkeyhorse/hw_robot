"""Shared model lifecycle and detection results for both console surfaces."""

from threading import Lock
import time

import cv2


MODELS = {'door': 'door', 'window_door': 'window_door', 'pose': 'person_pose'}
MODES = ('preview', 'face', 'pose', 'door', 'window_door', 'photo')


class VisionModes:
    def __init__(self, face_model, gallery):
        self.face_model = face_model
        self.gallery = gallery
        self.lock = Lock()
        self.mode = 'preview'
        self.model = None
        self.fall_tracker = None
        self.generation = 0

    def select(self, mode):
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError('请选择有效的功能')
        with self.lock:
            if mode == self.mode:
                return
            old_model = self.model
            self.model = None
            self.fall_tracker = None
            self.mode = 'preview'
            self.generation += 1
            if old_model is not None:
                old_model.close()
            if mode == 'face':
                from rknn_face_identity import FaceIdentityRKNN
                self.model = FaceIdentityRKNN(self.face_model, self.gallery)
            elif mode in MODELS:
                from run_model import Model
                if mode == 'pose':
                    from perception.pose_tracking import FallTracker
                self.model = Model(MODELS[mode])
                if mode == 'pose':
                    self.fall_tracker = FallTracker()
            self.mode = mode
            print(f'Vision mode: {mode}', flush=True)

    def infer(self, frame):
        with self.lock:
            result = {'generation': self.generation, 'detections': []}
            if self.model is None:
                return result
            started = time.perf_counter()
            height, width = frame.shape[:2]
            threshold = 0.9 if self.mode == 'face' else 0.35
            try:
                output = self.model.infer(frame, threshold)
                detections = output['detections']
                if self.fall_tracker is not None:
                    result['fall_alert'] = self.fall_tracker.update(detections, height, time.monotonic())
                if 'registered_members' in output:
                    result['registered_members'] = output['registered_members']
            except (ValueError, RuntimeError, OSError, cv2.error) as exc:
                print(f'{self.mode} inference failed: {exc}', flush=True)
                result['error'] = '推理遇到错误'
                return result
            for entry in detections:
                x1, y1, x2, y2 = entry['box']
                entry['box'] = [x1 / width, y1 / height, x2 / width, y2 / height]
                if 'keypoints' in entry:
                    entry['keypoints'] = [[x / width, y / height, s] for x, y, s in entry['keypoints']]
            return {**result, 'detections': detections,
                    'total_ms': round((time.perf_counter() - started) * 1000, 1)}
