"""Manage Astra RGB driver ownership and format frames for both consoles."""
from dataclasses import dataclass
from threading import Condition, Event, Thread
import time

import numpy as np
from astra_body_camera import body_camera_requested
from camera_capture import AstraCameraBackend


RGB_PROFILES = ((640, 480, 30), (1280, 720, 30), (1280, 960, 30))
HD_SENSOR_PROFILE = (1280, 1024, 30)
HD_VALID_HEIGHT = 960


def sensor_profile(profile):
    return HD_SENSOR_PROFILE if profile[0] == HD_SENSOR_PROFILE[0] else profile


def resolution_key(profile):
    return f'{profile[0]}x{profile[1]}'


RESOLUTIONS = {resolution_key(profile): profile for profile in RGB_PROFILES}


def format_rgb(image, profile):
    size = image.shape[1], image.shape[0]
    if size != sensor_profile(profile)[:2]:
        return None
    if size != HD_SENSOR_PROFILE[:2]:
        return image
    # Astra's 1280x1024 transport includes 64 black rows below the active image.
    if np.any(image[HD_VALID_HEIGHT:]):
        return None
    height = profile[1]
    top = (HD_VALID_HEIGHT - height) // 2
    return image[top:top + height]


@dataclass(frozen=True)
class Frame:
    sequence: int
    received_at: float
    pixels: np.ndarray
    camera_revision: int


class RgbStream:
    def __init__(self, camera_launch, rgb_profile=RGB_PROFILES[0]):
        self.changed = Condition()
        self.stop = Event()
        self.visible = True
        self.frame = None
        self.frame_sequence = 0
        self.rgb_profile = rgb_profile
        self.camera_revision = 0
        self.stream_revision = 0
        self.reader_revision = 0
        self.camera_owned = None
        self.active_size = None
        self.sensor_size = None
        self.last_good_profile = None
        self.camera_notice = ''
        self.camera_error = ''
        self.camera_launch = camera_launch
        self.on_frame = None
        self.on_reset = None
        self.camera_worker = Thread(target=self.receive, name='astra-rgb')

    def start(self):
        self.camera_worker.start()

    def close(self):
        self.stop.set()
        with self.changed:
            self.changed.notify_all()
        self.camera_worker.join()

    def wants_frames(self):
        with self.changed:
            return not self.stop.is_set() and (self.active_size is None or self.visible)

    def submit(self, image):
        # The GUI keeps this object alive until QPainter finishes using its pixel buffer.
        pixels = np.ascontiguousarray(image)
        with self.changed:
            size = (pixels.shape[1], pixels.shape[0])
            if self.reader_revision != self.stream_revision:
                return
            if self.camera_owned:
                pixels = format_rgb(pixels, self.rgb_profile)
                if pixels is None:
                    return
                self.last_good_profile = self.rgb_profile
            self.sensor_size = size
            self.active_size = (pixels.shape[1], pixels.shape[0])
            self.frame_sequence += 1
            self.frame = Frame(self.frame_sequence, time.monotonic(), pixels, self.camera_revision)
            if self.on_frame is not None:
                self.on_frame(self.frame)

    def receive(self):
        while not self.stop.is_set():
            with self.changed:
                while not self.stop.is_set() and body_camera_requested():
                    self.changed.wait(.12)
                if self.stop.is_set():
                    return
                if self.camera_notice == "人体跟随正在使用相机":
                    self.camera_notice = ""
                profile = self.rgb_profile
                width, height, fps = sensor_profile(profile)
                self.reader_revision = revision = self.stream_revision
                self.camera_owned = None
            adapter = None
            deadline = time.monotonic() + 15
            issue = ''
            body_requested = False

            def should_stop():
                nonlocal body_requested
                with self.changed:
                    body_requested = body_requested or body_camera_requested()
                    if body_requested:
                        return True
                    return (self.stop.is_set() or revision != self.stream_revision
                            or (self.camera_owned is not False and self.sensor_size is None
                                and time.monotonic() >= deadline))

            def connected(owned):
                nonlocal deadline
                with self.changed:
                    if owned and self.camera_owned is False:
                        self.reset_rgb_profile(self.rgb_profile)
                        self.sensor_size = None
                        self.camera_notice = ''
                    deadline = time.monotonic() + 15
                    self.camera_owned = owned

            try:
                adapter = AstraCameraBackend(
                    self, camera_launch=self.camera_launch, demand_only=True, reliable=True,
                    launch_arguments=(f'color_width:={width}', f'color_height:={height}', f'color_fps:={fps}'),
                )
                adapter.run(should_stop=should_stop, driver_started=connected, reconnect=True)
            except Exception as exc:
                issue = str(exc)
            finally:
                if adapter is not None:
                    adapter.close()

            with self.changed:
                if self.stop.is_set():
                    return
                if body_requested or body_camera_requested():
                    self.camera_owned = None
                    self.sensor_size = None
                    self.camera_error = ""
                    self.camera_notice = "人体跟随正在使用相机"
                    self.reset_rgb_profile(self.rgb_profile)
                    continue
                if revision != self.stream_revision:
                    continue
                issue = issue or f'{width}×{height} 等待新画面超时'
                print(f'Astra camera: {issue}', flush=True)
                fallback = self.last_good_profile or RGB_PROFILES[0]
                if self.camera_owned and sensor_profile(profile) != sensor_profile(fallback):
                    self.camera_notice = f'{width}×{height} 未出图，正在恢复 {fallback[0]}×{fallback[1]}'
                    self.reset_rgb_profile(fallback)
                else:
                    self.camera_error = issue
                    return

    def select_rgb_profile(self, profile):
        if profile not in RGB_PROFILES:
            raise ValueError('未配置的 RGB 档位')
        with self.changed:
            if not self.camera_owned or self.active_size is None or self.camera_error:
                return False
            if profile != self.rgb_profile:
                self.camera_notice = ''
                self.reset_rgb_profile(profile)
            return True

    def reset_rgb_profile(self, profile):
        # Caller holds self.changed; the camera worker owns the driver lifecycle.
        if sensor_profile(profile) != sensor_profile(self.rgb_profile):
            self.stream_revision += 1
            self.sensor_size = None
        self.rgb_profile = profile
        self.camera_revision += 1
        self.frame = None
        if self.on_reset is not None:
            self.on_reset()
        self.active_size = None
        self.changed.notify()

    def rgb_status(self):
        with self.changed:
            return self.rgb_profile, self.active_size, self.camera_owned, self.camera_notice, self.sensor_size

    def resolution_state(self):
        with self.changed:
            return {
                'profile': resolution_key(self.rgb_profile),
                'revision': self.camera_revision,
                'ready': bool(self.camera_owned and self.active_size and not self.camera_error),
                'external': self.camera_owned is False,
                'notice': self.camera_error or self.camera_notice,
            }
