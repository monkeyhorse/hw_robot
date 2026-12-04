"""Display the live view and the exact frame used for each recognition result."""

from collections import deque
import os
from time import monotonic, monotonic_ns

import cv2
from PyQt5.QtCore import QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget

from native_console import LABELS, VideoView
from native_pipeline import NativePipeline
from rgb_stream import Frame, RESOLUTIONS, RGB_PROFILES, resolution_key, sensor_profile
from vision_modes import CONFIDENCE_RANGE

from .inspection_points import DEFAULT_DETECTION_CONFIDENCE, EXPECTED_STATES, available_models, detector_selection
from .inspection_vision import DISPLAY_LABELS
from .map_view import MapLayerControls, MapView


class TeachingPipeline(NativePipeline):
    web_frame_demand = None

    def __init__(self, *args, rgb_profile=RGB_PROFILES[0], **kwargs):
        # The native Qt selector compares Python objects stored as user data.
        profile = next((item for item in RGB_PROFILES if item == rgb_profile), rgb_profile)
        super().__init__(*args, rgb_profile=profile, **kwargs)
        self.preview_frames = deque(maxlen=16)
        self.teaching = False

    def wants_frames(self):
        demand = self.web_frame_demand
        return super().wants_frames() or (not self.stop.is_set() and demand is not None and demand())

    def notify_model(self, frame):
        # RgbStream calls this with its Condition held.
        if self.teaching and self.request[1] != "preview":
            self.preview_frames.append(frame)
        super().notify_model(frame)

    def set_teaching(self, enabled):
        with self.changed:
            self.teaching = enabled
            if not enabled:
                self.preview_frames.clear()

    def teaching_snapshot(self):
        with self.changed:
            result_frame = None
            if self.result is not None and self.request == self.loaded:
                stamp = self.result[0]
                result_frame = next((frame for frame in reversed(self.preview_frames)
                                     if frame.received_at == stamp), None)
            return (self.frame, self.request, self.loaded, self.result, result_frame,
                    self.camera_error, self.mode_error)

    def prepare_rgb(self, resolution, cancelled):
        profile = RESOLUTIONS[resolution]
        raw = sensor_profile(profile)[:2]
        deadline = monotonic() + 28
        requested = False
        while not cancelled.is_set() and monotonic() < deadline:
            active, size, owned, notice, sensor = self.rgb_status()
            frame, _, _, _, error, *_ = self.snapshot()
            if error:
                raise RuntimeError(error)
            if requested and active != profile:
                raise RuntimeError(notice or f"无法启用 {resolution} 相机档位")
            if active == profile and size == profile[:2] and owned and sensor == raw and frame:
                if monotonic() - frame.received_at <= .6:
                    return
            elif not requested and owned and size:
                requested = self.select_rgb_profile(profile)
            cancelled.wait(.05)
        if cancelled.is_set():
            raise RuntimeError("任务已取消")
        raise RuntimeError(f"没有取得 {resolution} 的新帧，请检查相机是否由联合控制台管理")


class TeachingPreview(QWidget):
    check_changed = pyqtSignal(object)

    def __init__(self, pipeline, reader, visual_resolution):
        super().__init__()
        self.pipeline = pipeline
        self.reader = reader
        self.points = ()
        self.map = MapView()
        self.map_layers = MapLayerControls(self.map)
        self.map.setMinimumSize(280, 210)
        self.annotated = VideoView()
        self.annotated.setMinimumSize(230, 160)
        self.live_button = QPushButton("实时画面")
        self.observation_button = QPushButton("识别结果图")
        self.gallery = QComboBox()
        self.gallery.setAccessibleName("本次巡检识别结果图")
        self.gallery.currentIndexChanged.connect(self.show_observation)
        self.gallery.hide()
        self.observation_button.setEnabled(False)
        for button in (self.live_button, self.observation_button):
            button.setCheckable(True)
        self.live_button.setChecked(True)
        self.live_button.clicked.connect(self.show_live)
        self.live_button.clicked.connect(self.enable_teaching)
        self.observation_button.clicked.connect(self.show_observation)
        self.observation_frame = None
        self.observation_text = ""
        self.view_observation = False
        self.model = QComboBox()
        self.model.setAccessibleName("当前对象检测模型")
        self.model.activated.connect(self.change_model)
        self.resolution = QComboBox()
        self.resolution.setModel(visual_resolution.model())
        self.resolution.setAccessibleName("当前对象检测分辨率")
        self.resolution.activated.connect(self.change_resolution)
        self.resolution.setEnabled(False)
        self.frame_size = QLabel("等待 RGB 图像")
        self.frame_size.setTextFormat(Qt.PlainText)
        self.frame_size.setWordWrap(True)
        self.confidence = QSpinBox()
        self.confidence.setRange(*CONFIDENCE_RANGE)
        self.confidence.setSuffix("%")
        self.confidence.setValue(DEFAULT_DETECTION_CONFIDENCE)
        self.confidence.setButtonSymbols(QSpinBox.NoButtons)
        self.confidence.setKeyboardTracking(False)
        self.confidence.setAccessibleName("检测置信度")
        self.confidence.valueChanged.connect(self.change_confidence)
        decrease = QPushButton("−")
        increase = QPushButton("+")
        for button, label in ((decrease, "降低检测置信度"), (increase, "提高检测置信度")):
            button.setObjectName("ConfidenceStep")
            button.setAccessibleName(label)
        decrease.clicked.connect(self.confidence.stepDown)
        increase.clicked.connect(self.confidence.stepUp)
        self.confidence_row = QWidget()
        confidence_layout = QHBoxLayout(self.confidence_row)
        confidence_layout.setContentsMargins(0, 0, 0, 0)
        confidence_layout.addWidget(QLabel("检测置信度"))
        confidence_layout.addWidget(decrease)
        confidence_layout.addWidget(self.confidence)
        confidence_layout.addWidget(increase)
        confidence_layout.addStretch()
        self.confidence_row.setEnabled(False)
        self.check = None
        self.resolution_pending = False
        self.previous_confidence = None
        self.applied_confidence = None
        self.status = QLabel("等待识别结果")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.map_layers)
        layout.addWidget(self.map, 3)
        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("检测模型"))
        model_row.addWidget(self.model, 3)
        model_row.addWidget(QLabel("分辨率"))
        model_row.addWidget(self.resolution, 2)
        layout.addLayout(model_row)
        layout.addWidget(self.confidence_row)
        views = QHBoxLayout()
        views.addWidget(self.live_button)
        views.addWidget(self.observation_button)
        views.addStretch()
        layout.addLayout(views)
        layout.addWidget(self.gallery)
        layout.addWidget(self.frame_size)
        layout.addWidget(self.annotated, 2)
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.map_timer = QTimer(self)
        self.map_timer.timeout.connect(self.refresh_map)
        self.restore_mode = None
        self.paused = False
        self.teaching_enabled = False
        self.task_preview = (None, None)
        self.last_live_frame = None
        self.stats = os.environ.get("HOMEGUARD_PHASE1_STATS") == "1"
        self.logged_request = None

    def showEvent(self, event):
        super().showEvent(event)
        if not self.paused:
            self.activate_model()
        self.refresh_map()
        self.timer.start(40)
        self.map_timer.start(200)

    def hideEvent(self, event):
        self.timer.stop()
        self.map_timer.stop()
        self.last_live_frame = None
        self.pipeline.set_teaching(False)
        if not self.paused:
            self.restore_model()
        super().hideEvent(event)

    def enable_teaching(self, *_):
        if not self.teaching_enabled and self.isVisible() and not self.paused:
            self.teaching_enabled = True
            self.activate_model()

    def activate_model(self):
        if not self.teaching_enabled:
            return
        if self.restore_mode is None:
            self.restore_mode = self.pipeline.snapshot()[1][1:]
        self.pipeline.set_teaching(self.check is not None)
        self.resolution_pending = self.check is not None
        self.request_model()

    def restore_model(self):
        self.restore_confidence()
        if self.restore_mode is not None:
            self.pipeline.select(*self.restore_mode)
            self.restore_mode = None

    def publish_task_preview(self, title, image=None, result=None):
        # Workers publish one complete snapshot. The Qt timer owns all widget updates.
        latest = None if image is None else (Frame(monotonic_ns(), monotonic(), image, -1), result)
        self.task_preview = (title, latest)

    def set_paused(self, paused):
        self.task_preview = (None, None)
        self.paused = paused
        self.gallery.setVisible(not paused and self.gallery.count() > 0)
        self.observation_button.setEnabled(not paused and self.gallery.count() > 0)
        if paused:
            self.restore_confidence()
            self.pipeline.set_teaching(False)
            self.show_live()
        elif self.isVisible():
            self.activate_model()
        else:
            self.restore_model()
        self.refresh()

    def show_live(self):
        self.view_observation = False
        self.live_button.setChecked(True)
        self.observation_button.setChecked(False)
        self.refresh()

    def show_observation(self, *_):
        path = self.gallery.currentData()
        if not self.paused and path:
            pixels = cv2.imread(str(path))
            if pixels is None:
                self.show_live()
                self.status.setText("结果图无法读取")
                return
            self.observation_frame = Frame(-1, monotonic(), pixels, -1)
            self.observation_text = self.gallery.currentText()
            self.view_observation = True
            self.live_button.setChecked(False)
            self.observation_button.setChecked(True)
            self.refresh()

    def clear_observations(self):
        self.gallery.clear()
        self.gallery.hide()
        self.observation_frame = None
        self.observation_button.setEnabled(False)
        self.show_live()

    def add_observation(self, path, text):
        with QSignalBlocker(self.gallery):
            self.gallery.addItem(f"{self.gallery.count() + 1}. {text}", str(path))

    def show_latest_observation(self):
        if self.gallery.count():
            self.gallery.show()
            self.observation_button.setEnabled(True)
            with QSignalBlocker(self.gallery):
                self.gallery.setCurrentIndex(self.gallery.count() - 1)
            self.show_observation()

    def configure(self, check):
        self.restore_confidence()
        self.check = dict(check) if check is not None else None
        self.model.clear()
        if self.check is not None:
            for model, label in available_models(self.check["kind"]).items():
                self.model.addItem(label, model)
            self.model.setCurrentIndex(self.model.findData(self.check["model"]))
            profile = RESOLUTIONS[self.check["resolution"]]
            self.resolution.setCurrentIndex(next(i for i in range(self.resolution.count())
                                                if self.resolution.itemData(i) == profile))
            with QSignalBlocker(self.confidence):
                self.confidence.setValue(self.check["confidence"])
        else:
            self.resolution.setCurrentIndex(-1)
        if self.isVisible() and not self.paused:
            self.activate_model()
        else:
            self.refresh()

    def request_model(self):
        if not self.teaching_enabled:
            return
        self.pipeline.select(*(detector_selection(self.check) if self.check else ("preview", None)))
        self.refresh()

    def change_model(self, index):
        if self.check and not self.paused:
            self.restore_confidence()
            self.check["model"] = self.model.itemData(index)
            self.check_changed.emit(dict(self.check))
            self.enable_teaching()
            self.request_model()

    def change_resolution(self, index):
        profile = self.resolution.itemData(index)
        if self.check and not self.paused and profile is not None:
            self.check["resolution"] = resolution_key(profile)
            self.check_changed.emit(dict(self.check))
            self.enable_teaching()
            self.resolution_pending = True
            self.refresh()

    def sync_resolution(self, camera_error, show=True):
        if not self.teaching_enabled:
            if show:
                self.set_frame_size("点击「实时画面」开启巡检识别预览")
            return False
        profile, active_size, owned, notice, sensor_size = self.pipeline.rgb_status()
        desired = RESOLUTIONS[self.check["resolution"]] if self.check else None
        if self.isVisible() and self.resolution_pending and not self.paused and owned and active_size and not camera_error:
            if profile == desired or self.pipeline.select_rgb_profile(desired):
                self.resolution_pending = False
                profile, active_size, owned, notice, sensor_size = self.pipeline.rgb_status()
        matched = desired is not None and active_size == desired[:2] and (not owned or profile == desired)
        if not show:
            return matched
        if matched:
            text = f"检测尺寸 {active_size[0]}×{active_size[1]}"
        elif desired:
            text = f"等待 {desired[0]}×{desired[1]} 检测画面"
        else:
            text = "请选择巡检对象"
        if active_size and not matched and desired:
            text += f" · 当前有效 RGB {active_size[0]}×{active_size[1]}"
        if sensor_size and sensor_size != active_size:
            text += f" · RGB 原始 {sensor_size[0]}×{sensor_size[1]}"
        if owned is False:
            text += " · 相机由其他服务管理"
        if notice:
            text += f" · {notice}"
        self.set_frame_size(text)
        return matched

    def set_frame_size(self, text):
        if self.frame_size.text() != text:
            self.frame_size.setText(text)

    def display_live(self, frame, result=None):
        if frame is None:
            # Preserve the pixels through a stream interruption, with no stale overlay.
            self.annotated.display(self.last_live_frame, None)
            return
        self.last_live_frame = frame
        self.annotated.display(frame, result)

    def apply_confidence(self, request):
        value = self.check["confidence"]
        if self.applied_confidence == (request, value):
            return True
        if self.previous_confidence is None:
            control = self.pipeline.confidence_controls().get("detection")
            if control is None:
                return False
            self.previous_confidence = (*request[1:], control["value"])
        self.pipeline.set_confidence(*request[1:], "detection", value)
        self.applied_confidence = (request, value)
        return False

    def restore_confidence(self):
        if self.previous_confidence is not None:
            mode, variant, value = self.previous_confidence
            self.pipeline.set_confidence(mode, variant, "detection", value)
        self.previous_confidence = self.applied_confidence = None

    def change_confidence(self, value):
        if self.check and not self.paused:
            self.check["confidence"] = value
            self.check_changed.emit(dict(self.check))
            self.enable_teaching()
            self.refresh()

    def set_points(self, points):
        self.points = points
        self.refresh_map()

    def set_route(self, waypoints, destination):
        self.map.set_route(waypoints, destination)
        self.reader.set_route_preview(waypoints, destination)
        self.refresh_map()

    def refresh_map(self):
        if not self.isVisible():
            return
        snapshot = self.reader.snapshot()
        self.map.update_map(snapshot.grid, snapshot.pose, self.points, plan=snapshot.plan,
                            obstacles=snapshot.obstacles)
        self.map_layers.refresh(snapshot.obstacles)

    def refresh(self):
        if not self.isVisible():
            return
        frame, request, loaded, result, paired, camera_error, mode_error = self.pipeline.teaching_snapshot()
        now = monotonic()
        editable = self.check is not None and not self.paused
        for control in (self.model, self.resolution, self.confidence_row):
            control.setEnabled(editable)
        resolution_matches = self.sync_resolution(camera_error, show=not (self.view_observation or self.paused))
        live = (frame if frame is not None and not camera_error and now - frame.received_at <= .75
                and frame.camera_revision == self.pipeline.camera_revision else None)
        active = (editable and self.isVisible() and request[1:] == detector_selection(self.check))
        ready = active and loaded == request and not mode_error and self.apply_confidence(request)
        valid = (ready and resolution_matches and paired is not None and now - paired.received_at <= .55
                 and paired.camera_revision == self.pipeline.camera_revision
                 and paired.pixels.shape[:2] == tuple(reversed(RESOLUTIONS[self.check["resolution"]][:2])))
        results = result[1] if valid else None
        if results and self.check["model"] == "window_door":
            kind = self.check["kind"]
            labels = {f"{kind}_{state}" for state in EXPECTED_STATES[kind]}
            results = dict(results, detections=[item for item in results["detections"] if item["label"] in labels])
        if self.view_observation:
            self.annotated.display(self.observation_frame, None)
            height, width = self.observation_frame.pixels.shape[:2]
            self.set_frame_size(f"检测存档 {width}×{height}")
            text = self.observation_text
        elif self.paused:
            title, latest = self.task_preview
            shown = live
            overlay = None
            text = title or "任务执行中"
            # Keep paired frames between detector updates while the camera is still live.
            if latest is not None and now - latest[0].received_at <= (1.5 if live is not None else .75):
                shown, result = latest
                overlay = result if not result.get("error") else None
                outcome = ("疑似跌倒，请复核" if result.get("fall_alert")
                           else f"检出 {len(result['detections'])} 个目标")
                text = f"{title} · {result.get('error') or outcome}"
            self.display_live(shown, overlay)
            if shown is not None:
                height, width = shown.pixels.shape[:2]
                self.set_frame_size(f"实时 RGB {width}×{height}")
            else:
                self.set_frame_size("等待新的相机帧" if self.last_live_frame is None else "相机暂无新帧 · 保留上一帧")
                if camera_error:
                    text = f"{text} · {camera_error}"
        elif camera_error or mode_error:
            text = camera_error or mode_error
        elif not editable:
            text = "添加或选择巡检对象后预览检测"
        elif not active or request != loaded:
            text = "正在切换模型"
        elif results is None:
            text = "等待当前模型识别结果"
        elif results.get("error"):
            text = results["error"]
        else:
            found = results["detections"]
            hits = sorted(found, key=lambda item: item["confidence"], reverse=True)
            labels = " · ".join(f"{DISPLAY_LABELS.get(item['label'], LABELS.get(item['label'], item['label']))} {item['confidence']:.0%}"
                                for item in hits[:3])
            text = f"检出 {len(found)} 个目标 · {labels}" if found else "当前画面未检出目标"
            logged = (request, paired.camera_revision, self.check["confidence"])
            if self.stats and logged != self.logged_request:
                self.logged_request = logged
                height, width = paired.pixels.shape[:2]
                print(f"TEACH_PREVIEW model={request[1]} variant={request[2]} "
                      f"confidence={self.confidence.value()} size={width}x{height} frame={paired.sequence} "
                      f"detections={len(found)}", flush=True)
        if not self.view_observation and not self.paused:
            self.display_live(paired if valid else live, results)
            if not valid and live is None and self.last_live_frame is not None:
                self.set_frame_size("相机暂无新帧 · 保留上一帧")
        if self.status.text() != text:
            self.status.setText(text)
