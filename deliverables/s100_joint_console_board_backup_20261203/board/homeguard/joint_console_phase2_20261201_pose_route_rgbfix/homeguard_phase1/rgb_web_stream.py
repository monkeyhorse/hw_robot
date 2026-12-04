"""Encode the shared RGB pipeline's latest frame for the browser."""

from threading import Condition, Thread
from time import monotonic

import cv2
import numpy as np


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
        self._active_until = 0.0
        self._jpeg = None
        self._jpeg_received_at = 0.0
        self._thread = Thread(target=self._run, name="homeguard-rgb-web", daemon=True)
        self._thread.start()

    def get_jpeg(self):
        """Request browser frames and return (JPEG bytes, stream sequence) when ready."""
        with self._condition:
            if self._closed:
                return None
            now = monotonic()
            if now >= self._active_until:
                self._jpeg = None
                self._condition.notify()
            self._active_until = now + self._idle_timeout
            if now - self._jpeg_received_at <= self.MAX_FRAME_AGE:
                return self._jpeg
            return None

    def active(self):
        with self._condition:
            return not self._closed and monotonic() < self._active_until

    def close(self):
        with self._condition:
            self._closed = True
            self._jpeg = None
            self._condition.notify()
        self._thread.join()

    def _sample(self):
        frame = self._get_frame()
        return frame if self._overlay else (frame, None)

    def _run(self):
        next_check = 0.0
        last_source = None
        sequence = 0
        while True:
            with self._condition:
                while not self._closed:
                    now = monotonic()
                    if now >= self._active_until:
                        self._jpeg = None
                        self._condition.wait()
                    elif now < next_check:
                        self._condition.wait(min(next_check, self._active_until) - now)
                    else:
                        break
                if self._closed:
                    return

            frame, result = self._sample()
            now = monotonic()
            next_check = now + self.FRAME_CHECK_INTERVAL
            if frame is None or now - frame.received_at > self.MAX_FRAME_AGE:
                with self._condition:
                    self._jpeg = None
                continue

            source = (frame.camera_revision, frame.sequence)
            if source == last_source:
                continue
            if last_source is not None and source[0] != last_source[0]:
                with self._condition:
                    self._jpeg = None
            last_source = source
            next_check = now + self._encode_interval
            try:
                pixels = frame.pixels
                height, width = pixels.shape[:2]
                if self._max_width is not None and width > self._max_width:
                    scaled_height = max(1, round(height * self._max_width / width))
                    pixels = cv2.resize(pixels, (self._max_width, scaled_height), interpolation=cv2.INTER_AREA)
                if result:
                    pixels = pixels.copy()
                    height, width = pixels.shape[:2]
                    for key, polygon in result.get("pose_regions", {}).items():
                        points = (np.asarray(polygon) * (width, height)).astype(np.int32)
                        color = (110, 218, 74) if key == "bed" else (248, 189, 56)
                        cv2.polylines(pixels, [points], True, color, 2)
                    for detection in result.get("detections", []):
                        x1, y1, x2, y2 = detection["box"]
                        alert = detection.get("fall") in ("fall_candidate", "lying_candidate")
                        color = (90, 95, 252) if alert else (178, 226, 138)
                        cv2.rectangle(pixels, (int(x1 * width), int(y1 * height)),
                                      (int(x2 * width), int(y2 * height)), color, 2)
                ok, encoded = cv2.imencode(".jpg", pixels, self._jpeg_params)
            except cv2.error:
                continue
            if not ok:
                continue

            data = encoded.tobytes()
            current, _ = self._sample()
            with self._condition:
                now = monotonic()
                if (not self._closed and now < self._active_until and current is not None
                        and current.camera_revision == frame.camera_revision
                        and now - frame.received_at <= self.MAX_FRAME_AGE):
                    sequence += 1
                    self._jpeg = data, sequence
                    self._jpeg_received_at = frame.received_at
