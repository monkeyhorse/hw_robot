"""Latest-frame pipeline for the local Qt console."""

from pathlib import Path
from threading import Thread
import time

import cv2

from camera_capture import PhotoStore, photo_directory
from rgb_stream import RGB_PROFILES, RgbStream
from vision_modes import VisionModes, resolve_model


class NativePipeline(RgbStream):
    def __init__(self, camera_launch, face_model, gallery, output_root, mode='preview', *,
                 rgb_profile=RGB_PROFILES[0], door_model=None):
        super().__init__(camera_launch, rgb_profile)
        self.on_frame = self.notify_model
        self.on_reset = self.clear_result
        self.request = (0, mode, resolve_model(mode, door_model))
        self.loaded = (-1, 'preview', None)
        self.result = None
        self.mode_error = ''
        self.capture_message = ''
        self.capture_worker = None
        self.output_root = Path(output_root).resolve()
        self.models = VisionModes(face_model, gallery)
        self.model_worker = Thread(target=self.infer, name='vision-model')

    def start(self):
        super().start()
        self.model_worker.start()

    def notify_model(self, _frame):
        if self.loaded[1] not in ('preview', 'photo'):
            self.changed.notify()

    def clear_result(self):
        self.result = None

    def select(self, mode, door_model=None):
        selection = (mode, resolve_model(mode, door_model))
        with self.changed:
            if selection == self.request[1:] and not self.mode_error:
                return
            self.request = (self.request[0] + 1, *selection)
            self.mode_error = ''
            self.result = None
            self.changed.notify()

    def confidence_controls(self):
        with self.models.lock:
            return self.models.confidence_controls()

    def set_confidence(self, mode, door_model, key, value):
        if self.models.set_confidence(mode, door_model, key, value):
            with self.changed:
                self.result = None
                self.changed.notify()

    def infer(self):
        seen = 0
        next_infer = 0.
        try:
            while True:
                with self.changed:
                    while not self.stop.is_set():
                        target = self.request
                        change_mode = target[0] != self.loaded[0]
                        if change_mode:
                            break
                        frame = self.frame
                        now = time.monotonic()
                        if (self.visible and self.models.model is not None and frame is not None
                                and frame.sequence != seen and now - frame.received_at <= .6):
                            if now >= next_infer:
                                seen = frame.sequence
                                next_infer = now + 1 / 6
                                break
                            self.changed.wait(next_infer - now)
                        else:
                            self.changed.wait()
                    if self.stop.is_set():
                        return
                if change_mode:
                    try:
                        self.models.select(*target[1:])
                        issue = ''
                    except (ImportError, OSError, ValueError, KeyError, RuntimeError, cv2.error) as exc:
                        issue = f'模型启动失败：{exc}'
                        print(issue, flush=True)
                    with self.changed:
                        self.loaded = (target[0], self.models.mode, self.models.door_model)
                        if target == self.request:
                            self.mode_error = issue
                        next_infer = 0.
                        seen = 0 if self.frame is None else self.frame.sequence
                    continue
                result = self.models.infer(frame.pixels)
                with self.changed:
                    if (target == self.request and frame.camera_revision == self.camera_revision
                            and result['generation'] == self.models.generation):
                        self.result = (frame.received_at, result)
        finally:
            self.models.select('preview')

    def set_visible(self, visible):
        with self.changed:
            if visible != self.visible:
                self.visible = visible
                self.changed.notify()

    def snapshot(self):
        with self.changed:
            return (self.frame, self.request, self.loaded, self.result,
                    self.camera_error, self.mode_error, self.capture_message)

    def take_photo(self, directory, prefix):
        with self.changed:
            if self.loaded[1] != 'photo' or self.loaded != self.request:
                return
            if self.capture_worker is not None and self.capture_worker.is_alive():
                return
            frame = self.frame
            if frame is None or time.monotonic() - frame.received_at > 1:
                self.capture_message = '相机暂时没有新画面'
                return
            self.capture_message = '正在保存…'
            self.capture_worker = Thread(target=self.save_photo, name='save-photo',
                                         args=(frame, directory, prefix))
            self.capture_worker.start()

    def save_photo(self, frame, directory, prefix):
        try:
            if not directory.strip():
                raise ValueError('请填写照片保存目录')
            root = photo_directory(directory.strip(), self.output_root)
            path = PhotoStore(root, prefix.strip()).save(frame.pixels)
            message = f'已保存 {path}'
        except (OSError, RuntimeError, ValueError, cv2.error) as exc:
            message = f'保存失败：{exc}'
        with self.changed:
            self.capture_message = message

    def close(self):
        super().close()
        self.model_worker.join()
        if self.capture_worker is not None:
            self.capture_worker.join()
