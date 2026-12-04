"""Shared model lifecycle and detection results for both console surfaces."""

from threading import Lock
import time

import cv2

from pose_observation import ObservationPoseTracker, load_pose_persistence, load_view, validate_pose_persistence
from pose_regions import RegionRegistration


MODELS = {'window': 'window', 'window_door': 'window_door', 'light': 'light', 'pose': 'person_pose'}
MODES = ('preview', 'face', 'pose', 'door', 'window', 'window_door', 'light', 'photo')
DOOR_MODELS = {
    'door': '场地版 · yolov8n3',
    'door_mixed': '混训版 · 99 张网图',
    'door_mixed_web300': '混训版 · 300 张网图',
}
DEFAULT_DOOR_MODEL = 'door'
WINDOW_MODELS = {'window': '场地版 · YOLOv8n', 'window_v8m': '26 张精选原图混训 · YOLOv8m'}
MODEL_OPTIONS = {'door': DOOR_MODELS, 'window': WINDOW_MODELS}
CONFIDENCE_RANGE = (1, 99)
DEFAULT_DETECTION_CONFIDENCE = 70
DETECTION_MODES = frozenset(('face', 'door', *MODELS))
KEYPOINT_DISPLAY_DEFAULT = 40
_SCENE_VIEW = object()


def resolve_door_model(mode, door_model):
    if mode == 'door' and door_model is None:
        return DEFAULT_DOOR_MODEL
    if door_model is not None and (mode != 'door' or not isinstance(door_model, str)
                                   or door_model not in DOOR_MODELS):
        raise ValueError('请选择有效的门检测模型')
    return door_model


def resolve_model(mode, model):
    if mode != 'window':
        return resolve_door_model(mode, model)
    if model is None:
        return 'window'
    if not isinstance(model, str) or model not in WINDOW_MODELS:
        raise ValueError('请选择有效的窗户检测模型')
    return model


class VisionModes:
    def __init__(self, face_model, gallery, *, pose_persistence_seconds=None):
        self.face_model = face_model
        self.gallery = gallery
        self.lock = Lock()
        self.mode = 'preview'
        self.door_model = None
        self.model = None
        self.fall_tracker = None
        self.generation = 0
        self.thresholds = {}
        self.pose_persistence_seconds = (load_pose_persistence() if pose_persistence_seconds is None
                                         else validate_pose_persistence(pose_persistence_seconds))
        self.pose_view = load_view()
        self.regions = None
        self.pose_context = lambda: (None, None, False)

    def confidence_controls(self):
        """Return the controls for the loaded model. Call with the model lock held."""
        if self.mode not in DETECTION_MODES:
            return {}
        defaults = {'detection': ('人脸检测置信度' if self.mode == 'face' else '检测置信度',
                                  DEFAULT_DETECTION_CONFIDENCE)}
        if self.mode == 'pose':
            defaults.update(keypoints=('骨架显示置信度', KEYPOINT_DISPLAY_DEFAULT),
                            posture=('姿态判定置信度', 50))
        values = self.thresholds.get((self.mode, self.door_model), {})
        return {key: {'label': label, 'value': values.get(key, default)}
                for key, (label, default) in defaults.items()}

    def set_confidence(self, mode, door_model, key, value):
        minimum, maximum = CONFIDENCE_RANGE
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError('置信度须为 1%–99% 的整数')
        with self.lock:
            if (mode, door_model) != (self.mode, self.door_model):
                raise RuntimeError('检测模式已切换，请重新选择')
            controls = self.confidence_controls()
            if not isinstance(key, str) or key not in controls:
                raise ValueError('当前模式没有此置信度设置')
            if value == controls[key]['value']:
                return False
            self.thresholds.setdefault((mode, door_model), {})[key] = value
            self.generation += 1
            if self.fall_tracker is not None and key != 'keypoints':
                self.fall_tracker = self.new_pose_tracker()
            return True

    def new_pose_tracker(self):
        confidence = self.confidence_controls()["posture"]["value"] / 100
        return ObservationPoseTracker(confidence, persistence_seconds=self.pose_persistence_seconds)

    def set_pose_persistence(self, seconds):
        seconds = validate_pose_persistence(seconds)
        with self.lock:
            if seconds != self.pose_persistence_seconds:
                self.pose_persistence_seconds = seconds
                if self.fall_tracker is not None:
                    self.fall_tracker = self.new_pose_tracker()
                    self.generation += 1

    def select(self, mode, door_model=None):
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError('请选择有效的功能')
        door_model = resolve_model(mode, door_model)
        with self.lock:
            if (mode, door_model) == (self.mode, self.door_model):
                return
            old_model = self.model
            self.model = None
            self.fall_tracker = None
            self.mode = 'preview'
            self.door_model = None
            self.generation += 1
            if old_model is not None:
                old_model.close()
            if mode == 'face':
                from rknn_face_identity import FaceIdentityRKNN
                self.model = FaceIdentityRKNN(self.face_model, self.gallery)
            elif mode == 'door' or mode in MODELS:
                from run_model import Model
                self.model = Model(door_model if mode in MODEL_OPTIONS else MODELS[mode])
            self.mode = mode
            self.door_model = door_model
            if mode == 'pose':
                self.regions = RegionRegistration()
                self.fall_tracker = self.new_pose_tracker()
            print(f'Vision mode: {mode}' + (f' ({door_model})' if door_model else ''), flush=True)

    def infer(self, frame, *, pose_context=None, observation_time=None, moving=False, point_safe_zone=_SCENE_VIEW):
        with self.lock:
            result = {'generation': self.generation, 'detections': []}
            if self.model is None:
                return result
            started = time.perf_counter()
            height, width = frame.shape[:2]
            controls = self.confidence_controls()
            threshold = controls['detection']['value'] / 100
            try:
                output = self.model.infer(frame, threshold)
                detections = output['detections']
                if self.fall_tracker is not None:
                    if pose_context is None:
                        map_id, pose, moving = self.pose_context()
                    else:
                        map_id, pose = pose_context
                    if point_safe_zone is not _SCENE_VIEW:
                        view = (point_safe_zone if point_safe_zone and not moving
                                and point_safe_zone.matches(map_id, pose, (width, height)) else None)
                        result['point_safe_zone_status'] = ('active' if view else
                                                           'view_mismatch' if point_safe_zone else 'not_configured')
                    elif moving:
                        view = self.regions.moving(frame, map_id, pose, detections)
                    else:
                        view = self.regions.stationary(map_id, pose, width / height)
                        if view is None and self.pose_view and self.pose_view.matches(map_id, pose, width / height):
                            view = self.pose_view
                    result['fall_alert'] = self.fall_tracker.update(
                        detections, width, height,
                        time.monotonic() if observation_time is None else observation_time, view, moving=moving)
                    result['pose_view_calibrated'] = view is not None
                    if view:
                        result['pose_regions'] = {key: polygon.tolist() for key, polygon in view.regions.items()}
                    result['keypoint_confidence'] = controls['keypoints']['value'] / 100
                if 'registered_members' in output:
                    result['registered_members'] = output['registered_members']
            except (ValueError, RuntimeError, OSError, cv2.error) as exc:
                print(f'{self.mode} inference failed: {exc}', flush=True)
                if self.fall_tracker is not None:
                    self.fall_tracker.update([], width, height, time.monotonic(), None)
                result['error'] = '推理遇到错误'
                return result
            for entry in detections:
                x1, y1, x2, y2 = entry['box']
                entry['box'] = [x1 / width, y1 / height, x2 / width, y2 / height]
                if 'keypoints' in entry:
                    entry['keypoints'] = [[x / width, y / height, s] for x, y, s in entry['keypoints']]
            return {**result, 'detections': detections,
                    'total_ms': round((time.perf_counter() - started) * 1000, 1)}
