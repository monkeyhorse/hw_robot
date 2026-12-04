"""Encode the shared RGB pipeline's latest frame for the browser."""

from threading import Condition, Thread
from time import monotonic

import cv2
import numpy as np


MONITOR_VIEW = "monitor"
DRIVE_VIEW = "drive"
DRIVE_SIZE = (320, 240)


def draw_overlay(pixels, result):
    if not result:
        return pixels
    pixels = pixels.copy()
    height, width = pixels.shape[:2]
    for key, polygon in result.get("pose_regions", {}).items():
        points = (np.asarray(polygon) * (width, height)).astype(np.int32)
        color = (110, 218, 74) if key in ("bed", "safe") else (248, 189, 56)
        cv2.polylines(pixels, [points], True, color, 2)
    for detection in result.get("detections", []):
        x1, y1, x2, y2 = detection["box"]
        alert = detection.get("fall") in ("fall_candidate", "lying_candidate")
        color = (90, 95, 252) if alert else (178, 226, 138)
        cv2.rectangle(pixels, (int(x1 * width), int(y1 * height)),
                      (int(x2 * width), int(y2 * height)), color, 2)
    return pixels


class RgbWebStream:
    MAX_FRAME_AGE = 1.0
    FRAME_CHECK_INTERVAL = 0.025

    def __init__(self, get_frame, *, max_fps=4, max_width=480, idle_timeout=3.0, quality=55, overlay=False):
        self._get_frame = get_frame
        self._overlay = overlay
        self._encode_interval = 1.0 / max_fps
        self._max_width = max_width
        self._idle_timeout = idle_timeout
        self._jpeg_params = [cv2.IMWRITE_JPEG_QUALITY, quality]
        self._condition = Condition()
        self._closed = False
        self._active_until = {MONITOR_VIEW: 0.0, DRIVE_VIEW: 0.0}
        self._jpeg = {}
        self._jpeg_received_at = 0.0
        self._source = None
        self._sequence = 0
        self._thread = Thread(target=self._run, name="homeguard-rgb-web", daemon=True)
        self._thread.start()

    def get_jpeg(self, view=MONITOR_VIEW):
        """Request one view and return (JPEG bytes, shared stream sequence) when ready."""
        with self._condition:
            if self._closed:
                return None
            now = monotonic()
            if now >= self._active_until[view]:
                self._jpeg.pop(view, None)
                self._condition.notify()
            self._active_until[view] = now + self._idle_timeout
            data = self._jpeg.get(view)
            if data is not None and now - self._jpeg_received_at <= self.MAX_FRAME_AGE:
                return data, self._sequence
            return None

    def active(self):
        with self._condition:
            return not self._closed and monotonic() < max(self._active_until.values())

    def close(self):
        with self._condition:
            self._closed = True
            self._jpeg.clear()
            self._condition.notify()
        self._thread.join()

    def _sample(self):
        frame = self._get_frame()
        return frame if self._overlay else (frame, None)

    def _encode(self, pixels, result, view):
        height, width = pixels.shape[:2]
        if view == DRIVE_VIEW:
            target_width, target_height = DRIVE_SIZE
            scale = min(target_width / width, target_height / height)
            out_width = max(1, round(width * scale))
            out_height = max(1, round(height * scale))
        elif self._max_width is not None and width > self._max_width:
            out_width = self._max_width
            out_height = max(1, round(height * out_width / width))
        else:
            out_width, out_height = width, height

        try:
            if (out_width, out_height) != (width, height):
                pixels = cv2.resize(pixels, (out_width, out_height), interpolation=cv2.INTER_AREA)
            pixels = draw_overlay(pixels, result)
            if view == DRIVE_VIEW and (out_width, out_height) != DRIVE_SIZE:
                horizontal = target_width - out_width
                vertical = target_height - out_height
                pixels = cv2.copyMakeBorder(pixels, vertical // 2, vertical - vertical // 2,
                                            horizontal // 2, horizontal - horizontal // 2, cv2.BORDER_CONSTANT)
            ok, encoded = cv2.imencode(".jpg", pixels, self._jpeg_params)
        except cv2.error:
            return None
        return encoded.tobytes() if ok else None

    def _run(self):
        next_check = 0.0
        while True:
            with self._condition:
                while not self._closed:
                    now = monotonic()
                    active_until = max(self._active_until.values())
                    if now >= active_until:
                        self._jpeg.clear()
                        self._condition.wait()
                    elif now < next_check:
                        self._condition.wait(min(next_check, active_until) - now)
                    else:
                        break
                if self._closed:
                    return

            frame, result = self._sample()
            now = monotonic()
            next_check = now + self.FRAME_CHECK_INTERVAL
            if frame is None or now - frame.received_at > self.MAX_FRAME_AGE:
                with self._condition:
                    self._jpeg.clear()
                continue

            source = (frame.camera_revision, frame.sequence)
            with self._condition:
                if self._source is not None and source[0] != self._source[0]:
                    self._jpeg.clear()
                views = [view for view, until in self._active_until.items() if now < until
                         and (source != self._source or view not in self._jpeg)]
            if not views:
                continue

            next_check = now + self._encode_interval
            encodings = {view: self._encode(frame.pixels, result, view) for view in views}
            current, _ = self._sample()
            with self._condition:
                now = monotonic()
                if (self._closed or current is None or current.camera_revision != frame.camera_revision
                        or now - frame.received_at > self.MAX_FRAME_AGE):
                    continue
                ready = {view: data for view, data in encodings.items()
                         if data is not None and now < self._active_until[view]}
                if not ready:
                    continue
                if source != self._source:
                    self._source = source
                    self._sequence += 1
                    self._jpeg.clear()
                self._jpeg.update(ready)
                self._jpeg_received_at = frame.received_at
