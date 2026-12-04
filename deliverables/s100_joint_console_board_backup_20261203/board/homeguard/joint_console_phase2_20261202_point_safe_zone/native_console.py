"""Local touch console for the S100 camera and RKNN vision modes."""

import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time

import cv2
from PyQt5 import sip
from PyQt5.QtCore import QIODevice, QLockFile, QPointF, QProcess, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from gas_status import publish_snapshot
from mq2_serial import Mq2SerialMonitor
from native_pipeline import NativePipeline, RGB_PROFILES
from rgb_control import ResolutionBridge
from vision_modes import CONFIDENCE_RANGE, DOOR_MODELS, KEYPOINT_DISPLAY_DEFAULT, MODEL_OPTIONS, WINDOW_MODELS


MODE_LABELS = {
    'preview': '实时画面', 'face': '人脸识别', 'pose': '人体姿态 / 跌倒',
    'door': '门检测', 'window': '窗户检测', 'window_door': '门窗检测', 'light': '灯具检测', 'photo': '拍照',
}
LABELS = {
    'door_open': '门开', 'door_closed': '门关', 'window_open': '窗开', 'window_closed': '窗关',
    'light_on': '亮灯', 'light_off': '熄灯', 'person': '人体', 'face': '人脸',
    'unmatched': '未匹配登记人员', 'gallery_empty': '登记库为空', 'checking': '正在比对',
    'face_small': '待确认 · 人脸太小', 'face_blurred': '待确认 · 画面模糊',
    'fall_candidate': '疑似跌倒', 'lying_candidate': '地板持续横躺',
    'bed_rest': '床区横躺', 'safe_rest': '安全区内横躺', 'horizontal_review': '横躺 · 区域待复核', 'upright': '直立', 'horizontal': '横躺 · 观察中', 'unclear': '姿态待确认',
}
SKELETON = ((0, 1), (0, 2), (1, 3), (2, 4), (5, 6), (5, 7), (7, 9), (6, 8),
            (8, 10), (5, 11), (6, 12), (11, 12), (11, 13), (13, 15), (12, 14), (14, 16))
LIGHT_BOX_COLORS = {'light_on': '#ffdc62', 'light_off': '#76bfff'}
STYLE = """
QWidget { background: #101d24; color: #edf4f4; font-size: 16px; }
QFrame#Panel { background: #182a32; border: 1px solid #34505a; border-radius: 12px; }
QFrame#Panel QLabel, QFrame#Panel QWidget#Photo { background: transparent; }
QLabel#Title { font-size: 28px; font-weight: 700; }
QLabel#Muted, QLabel#Metrics { color: #acc8cb; }
QLabel#Alert { color: #ffdcce; background: #6c2830; border-radius: 7px; padding: 8px; }
QLabel#SensorUnavailable { color: #ffe8bd; background: #523d22; border-radius: 7px; padding: 8px; }
QPushButton, QLineEdit, QComboBox { min-height: 44px; padding: 4px 12px; border: 1px solid #426069;
    border-radius: 7px; background: #20353d; }
QPushButton { text-align: left; }
QPushButton:hover, QLineEdit:focus { border-color: #88dec9; }
QPushButton:checked, QPushButton#Snap { background: #8be2ca; color: #0c2723; font-weight: 700; }
QPushButton:disabled { color: #8aa4a7; background: #20353d; }
QSpinBox { min-height: 26px; padding: 2px 8px; border: 1px solid #426069; border-radius: 6px; }
QPushButton#ConfidenceStep { min-width: 26px; min-height: 34px; padding: 2px 4px; text-align: center; }
"""


class VideoView(QWidget):
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setMinimumSize(320, 240)
        self.frame = None
        self.result = None
        self.last_sequence = 0
        self.painted_frames = 0
        self.last_paint_at = None
        self.max_gap_ms = 0.
        self.box_font = QFont()
        self.box_font.setPixelSize(18)

    def display(self, frame, result):
        if frame is self.frame and result is self.result:
            return
        self.frame, self.result = frame, result
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor('#090f14'))
            if self.frame is None:
                painter.setPen(QColor('#acc8cb'))
                painter.drawText(self.rect(), Qt.AlignCenter, '等待 Astra 图像')
                return
            frame = self.frame.pixels
            h, w = frame.shape[:2]
            scale = min(self.width() / w, self.height() / h)
            width, height = w * scale, h * scale
            target = QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)
            # Frame remains referenced throughout this draw. No JPEG encoding or BGR swizzle is needed.
            raster = QImage(sip.voidptr(frame.ctypes.data), w, h, frame.strides[0], QImage.Format_BGR888)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(target, raster)
            if self.result:
                self.draw_overlay(painter, target, self.result['detections'],
                                  self.result.get('keypoint_confidence', KEYPOINT_DISPLAY_DEFAULT / 100),
                                  self.result.get('pose_regions', {}))
            if self.frame.sequence != self.last_sequence:
                now = time.monotonic()
                if self.last_paint_at is not None:
                    self.max_gap_ms = max(self.max_gap_ms, (now - self.last_paint_at) * 1000)
                self.last_paint_at = now
                self.last_sequence = self.frame.sequence
                self.painted_frames += 1
        finally:
            painter.end()

    def draw_overlay(self, painter, area, detections, keypoint_confidence, regions):
        def point(x, y):
            return QPointF(area.left() + x * area.width(), area.top() + y * area.height())

        painter.setClipRect(area)
        painter.setFont(self.box_font)
        painter.setRenderHint(QPainter.Antialiasing)
        for name, polygon in regions.items():
            painter.setPen(QPen(QColor("#4ade80" if name in ("bed", "safe") else "#38bdf8"), 2))
            painter.drawPolygon(QPolygonF([point(x, y) for x, y in polygon]))
        for detection in detections:
            x1, y1, x2, y2 = detection['box']
            box = QRectF(point(x1, y1), point(x2, y2))
            label = detection['label']
            fall = detection.get('fall')
            identity = detection.get('identity')
            alert = fall in ('fall_candidate', 'lying_candidate')
            default_color = '#ffc478' if label.endswith('_open') else '#8be2ca'
            color = QColor('#ff8c87' if alert else LIGHT_BOX_COLORS.get(label, default_color))
            painter.setPen(QPen(color, 3 if alert else 2))
            painter.drawRect(box)
            points = detection.get('keypoints')
            if points:
                for a, b in SKELETON:
                    if points[a][2] >= keypoint_confidence and points[b][2] >= keypoint_confidence:
                        painter.drawLine(point(*points[a][:2]), point(*points[b][:2]))
                for x, y, confidence in points:
                    if confidence >= keypoint_confidence:
                        painter.drawEllipse(point(x, y), 2.6, 2.6)
            if identity == 'registered':
                text = f"已登记 · {detection['name']}"
            else:
                text = LABELS.get(identity or fall) or LABELS.get(label, label)
            text += f" {detection['confidence']:.0%}"
            tag_width = painter.fontMetrics().horizontalAdvance(text) + 14
            tag = QRectF(max(area.left(), min(box.left(), area.right() - tag_width)),
                         max(area.top(), box.top()), tag_width, 28.)
            painter.fillRect(tag, color)
            painter.setPen(QColor('#091718'))
            painter.drawText(tag.adjusted(7, 0, -7, 0), Qt.AlignVCenter, text)


class ConsoleWindow(QMainWindow):
    def __init__(self, pipeline, stats=False, mq2_port=None, web_launch=None):
        super().__init__()
        self.pipeline = pipeline
        self.show_stats = stats
        self.sample_time = time.monotonic()
        self.last_input = self.last_output = 0
        self.notice = ''
        self.setWindowTitle('HOMEGUARD 本地视觉控制台')
        self.setMinimumSize(720, 500)

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 18, 20, 18)
        heading = QHBoxLayout()
        title = QLabel('HOMEGUARD 本地视觉控制台')
        title.setObjectName('Title')
        heading.addWidget(title, 1)
        fullscreen = QPushButton('全屏 / 窗口')
        fullscreen.clicked.connect(self.toggle_fullscreen)
        heading.addWidget(fullscreen)
        exit_button = QPushButton('退出')
        exit_button.clicked.connect(self.close)
        heading.addWidget(exit_button)
        layout.addLayout(heading)

        body = QHBoxLayout()
        self.video = VideoView()
        body.addWidget(self.video, 1)
        panel = QFrame()
        panel.setObjectName('Panel')
        panel.setMinimumWidth(228)
        panel.setMaximumWidth(320)
        side = QVBoxLayout(panel)
        side.setContentsMargins(14, 14, 14, 14)
        side.addWidget(QLabel('相机分辨率'))
        self.resolution = QComboBox()
        self.resolution.setAccessibleName('相机分辨率')
        for profile in RGB_PROFILES:
            width, height, _ = profile
            crop_label = {720: ' · 裁切', 960: ' · 全幅'}.get(height, '')
            self.resolution.addItem(f'{width}×{height}{crop_label}', profile)
        self.resolution.activated.connect(self.change_resolution)
        side.addWidget(self.resolution)
        self.web_launch = web_launch
        self.web_bridge = None
        self.web_toggle = QPushButton('网页控制台：关闭')
        self.web_toggle.setCheckable(True)
        self.web_toggle.setVisible(web_launch is not None)
        self.web_toggle.clicked.connect(self.toggle_web)
        side.addWidget(self.web_toggle)
        self.web_process = QProcess(self)
        if web_launch is not None:
            self.web_log = web_launch.with_name('local_switch.log')
            self.web_process.setProcessChannelMode(QProcess.MergedChannels)
            self.web_process.setStandardOutputFile(str(self.web_log), QIODevice.Append)
            self.web_process.started.connect(self.web_started)
            self.web_process.finished.connect(self.web_finished)
            self.web_process.errorOccurred.connect(self.web_failed)
        side.addWidget(QLabel('巡检功能'))
        self.buttons = {}
        self.model_menus = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, name in MODE_LABELS.items():
            button = QPushButton(name)
            button.setCheckable(True)
            button.setMinimumHeight(52)
            button.clicked.connect(lambda _, mode=key: self.select(mode))
            group.addButton(button)
            side.addWidget(button)
            self.buttons[key] = button
            if key in MODEL_OPTIONS:
                combo = QComboBox()
                combo.setAccessibleName('门检测模型' if key == 'door' else '窗户检测模型')
                for model, label in MODEL_OPTIONS[key].items():
                    combo.addItem(label, model)
                combo.activated.connect(lambda index, mode=key, menu=combo: self.select(mode, menu.itemData(index)))
                side.addWidget(combo)
                self.model_menus[key] = combo

        self.confidence_selection = None
        self.confidence = QWidget()
        confidence_form = QFormLayout(self.confidence)
        confidence_form.setContentsMargins(0, 0, 0, 0)
        self.confidence_inputs = {}
        for key in ('detection', 'keypoints', 'posture'):
            label = QLabel()
            row = QWidget()
            steps = QHBoxLayout(row)
            steps.setContentsMargins(0, 0, 0, 0)
            steps.setSpacing(4)
            decrease = QPushButton('−', row)
            increase = QPushButton('+', row)
            field = QSpinBox(row)
            field.setRange(*CONFIDENCE_RANGE)
            field.setSuffix('%')
            field.setButtonSymbols(QSpinBox.NoButtons)
            field.setKeyboardTracking(False)
            for button in (decrease, increase):
                button.setObjectName('ConfidenceStep')
            decrease.clicked.connect(field.stepDown)
            increase.clicked.connect(field.stepUp)
            steps.addWidget(decrease)
            steps.addWidget(field, 1)
            steps.addWidget(increase)
            label.setBuddy(field)
            field.valueChanged.connect(lambda value, setting=key: self.set_confidence(setting, value))
            confidence_form.addRow(label, row)
            self.confidence_inputs[key] = (label, field)
        side.addWidget(self.confidence)
        self.confidence.hide()

        self.photo = QWidget()
        self.photo.setObjectName('Photo')
        form = QFormLayout(self.photo)
        form.setContentsMargins(0, 10, 0, 0)
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self.directory = QLineEdit(str(pipeline.output_root))
        self.prefix = QLineEdit('photo')
        self.prefix.setMaxLength(64)
        form.addRow('保存目录', self.directory)
        locate = QPushButton('选择目录')
        locate.clicked.connect(self.browse_folder)
        form.addRow(locate)
        form.addRow('文件名前缀', self.prefix)
        self.capture = QPushButton('拍照并保存')
        self.capture.setObjectName('Snap')
        self.capture.clicked.connect(lambda: pipeline.take_photo(self.directory.text(), self.prefix.text()))
        form.addRow(self.capture)
        side.addWidget(self.photo)
        side.addStretch()
        controls = QScrollArea()
        controls.setFrameShape(QFrame.NoFrame)
        controls.setMinimumWidth(246)
        controls.setMaximumWidth(338)
        controls.setWidgetResizable(True)
        controls.setWidget(panel)
        body.addWidget(controls, 0)
        layout.addLayout(body, 1)
        self.mq2_monitor = None
        self.next_gas_snapshot = 0.
        if mq2_port or os.environ.get('HOMEGUARD_PHASE2') == '1':
            self.mq2_monitor = Mq2SerialMonitor(mq2_port)
            self.mq2_label = QLabel()
            self.mq2_label.setTextFormat(Qt.PlainText)
            self.mq2_label.setWordWrap(True)
            self.mq2_label.setAccessibleName('气体传感器监测')
            layout.addWidget(self.mq2_label)
            self.mq2_timer = QTimer(self)
            self.mq2_timer.setInterval(100)
            self.mq2_timer.timeout.connect(self.update_mq2)
            self.update_mq2()
            self.mq2_timer.start()
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.metrics = QLabel()
        self.metrics.setObjectName('Metrics')
        layout.addWidget(self.message)
        layout.addWidget(self.metrics)
        self.setCentralWidget(root)

        self.refresh = QTimer(self)
        self.refresh.setTimerType(Qt.PreciseTimer)
        self.refresh.setInterval(16)
        self.refresh.timeout.connect(self.tick)
        self.refresh.start()
        self.tick()

    def update_mq2(self):
        now = time.monotonic()
        status = self.mq2_monitor.poll(now)
        if now >= self.next_gas_snapshot:
            publish_snapshot(status, now)
            self.next_gas_snapshot = now + .5
        reading = status.reading
        if reading is None:
            text = f'MQ-2 · 传感器不可用（{status.unavailable_reason}）'
            style = 'SensorUnavailable'
            if status.last_threshold_active:
                text += ' · 最后状态为模块超阈值'
                style = 'Alert'
        else:
            state = '模块阈值告警' if reading.threshold_active else '监测中'
            if reading.propane_below_range:
                estimate = '<300 ppm（低于模型范围）'
            elif reading.propane_ppm is None:
                estimate = '不可用'
            else:
                estimate = f'{reading.propane_ppm} ppm'
            text = (f'MQ-2 · {state} · {reading.adc_pin} {reading.pa0_mv / 1000:.3f} V'
                    f' · 模块阈值进度 {reading.threshold_percent}% · 参考浓度 {estimate}')
            style = 'Alert' if reading.threshold_active else 'Muted'
        mq7 = status.mq7
        if mq7.mv is None:
            text += f'\nMQ-7 · 传感器不可用（{mq7.unavailable_reason}）'
            if mq7.last_threshold_active:
                text += ' · 最后状态为模块超阈值'
        else:
            ppm = mq7.reference_ppm
            estimate = f'{ppm} ppm' if ppm is not None else '不可用'
            state = '模块阈值告警' if mq7.last_threshold_active else '监测中'
            text += f'\nMQ-7 · {state} · PA4 {mq7.mv / 1000:.3f} V'
            if mq7.threshold_percent is not None:
                text += f' · 模块阈值进度 {mq7.threshold_percent}%'
            text += f' · 参考浓度 {estimate}'
        if mq7.last_threshold_active:
            style = 'Alert'
        if self.mq2_label.objectName() != style:
            self.mq2_label.setObjectName(style)
            self.mq2_label.style().unpolish(self.mq2_label)
            self.mq2_label.style().polish(self.mq2_label)
        if self.mq2_label.text() != text:
            self.mq2_label.setText(text)

    def select(self, mode, door_model=None):
        self.pipeline.select(mode, door_model)
        self.tick()

    def set_confidence(self, key, value):
        if self.confidence_selection is not None:
            self.pipeline.set_confidence(*self.confidence_selection[1:], key, value)
            self.tick()

    def show_confidence(self, request, loaded):
        selection = loaded if loaded == request else None
        if selection == self.confidence_selection:
            return
        self.confidence_selection = selection
        controls = self.pipeline.confidence_controls() if selection is not None else {}
        self.confidence.setVisible(bool(controls))
        for key, (label, field) in self.confidence_inputs.items():
            control = controls.get(key)
            row = field.parentWidget()
            label.setVisible(control is not None)
            row.setVisible(control is not None)
            if control is not None:
                label.setText(control['label'])
                field.setAccessibleName(control['label'])
                row.layout().itemAt(0).widget().setAccessibleName(f"降低{control['label']}一个百分点")
                row.layout().itemAt(2).widget().setAccessibleName(f"提高{control['label']}一个百分点")
                field.blockSignals(True)
                field.setValue(control['value'])
                field.blockSignals(False)

    def change_resolution(self, index):
        self.pipeline.select_rgb_profile(self.resolution.itemData(index))
        self.tick()

    def toggle_web(self, enabled):
        self.web_toggle.setEnabled(False)
        if enabled:
            try:
                self.web_bridge = ResolutionBridge(self.pipeline)
            except OSError as exc:
                self.web_failed()
                self.web_toggle.setToolTip(f'无法建立相机控制连接：{exc}')
                return
            self.web_toggle.setText('网页控制台：正在启动')
            self.web_process.start('/usr/bin/bash', [str(self.web_launch), '--subscriber-only',
                                                    '--camera-control', str(self.web_bridge.path)])
        else:
            self.web_toggle.setText('网页控制台：正在关闭')
            self.web_process.terminate()

    def web_started(self):
        self.web_toggle.setChecked(True)
        self.web_toggle.setText('网页控制台：开启 · 8085')
        self.web_toggle.setToolTip('在电脑浏览器打开机器人 IP 的 8085 端口')
        self.web_toggle.setEnabled(True)

    def web_finished(self, code, status):
        self.close_web_bridge()
        self.web_toggle.setChecked(False)
        self.web_toggle.setEnabled(True)
        self.web_toggle.setText('网页控制台：关闭')
        self.web_toggle.setToolTip('')
        if code or status != QProcess.NormalExit:
            self.web_failed()

    def web_failed(self, *_):
        if self.web_process.state() == QProcess.NotRunning:
            self.close_web_bridge()
            self.web_toggle.setChecked(False)
            self.web_toggle.setEnabled(True)
            self.web_toggle.setText('网页控制台：启动失败')
            self.web_toggle.setToolTip(f'请检查端口 8085 和日志 {self.web_log}')

    def close_web_bridge(self):
        if self.web_bridge is not None:
            self.web_bridge.close()
            self.web_bridge = None

    def stop_web(self):
        if self.web_process.state() != QProcess.NotRunning:
            self.web_process.terminate()
            if not self.web_process.waitForFinished(4000):
                self.web_process.kill()
                self.web_process.waitForFinished(1000)
        self.close_web_bridge()

    def browse_folder(self):
        directory = QFileDialog.getExistingDirectory(self, '选择板端照片目录', self.directory.text())
        if directory:
            self.directory.setText(directory)

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Escape, Qt.Key_F11) and self.isFullScreen():
            self.showNormal()
        else:
            super().keyPressEvent(event)

    def tick(self):
        self.pipeline.set_visible(self.isVisible() and not self.isMinimized())
        frame, request, loaded, result, camera_error, mode_error, capture_message = self.pipeline.snapshot()
        profile, actual_size, owned, camera_notice, sensor_size = self.pipeline.rgb_status()
        now = time.monotonic()
        video_fresh = frame is not None and now - frame.received_at <= 1.
        display_profile = profile if owned is not False or actual_size is None else (*actual_size, profile[2])
        self.resolution.setCurrentIndex(self.resolution.findData(display_profile))
        self.resolution.setEnabled(bool(owned and actual_size and not camera_error))
        self.resolution.setToolTip('退出网页或其他相机程序后，本地将自动接管并解锁分辨率' if owned is False else
                                   '1280×960 保留完整有效画面，1280×720 从有效画面中央取景')
        _, active, door_model = request if not mode_error else loaded
        is_photo = loaded[1] == 'photo' and loaded == request
        for name, button in self.buttons.items():
            if name == active and not button.isChecked():
                button.setChecked(True)
        self.photo.setVisible(is_photo)
        for mode, menu in self.model_menus.items():
            menu.setVisible(active == mode)
            menu.setEnabled(loaded == request)
            if active == mode and door_model is not None:
                menu.setCurrentIndex(menu.findData(door_model))
        self.show_confidence(request, loaded)
        self.capture.setEnabled(video_fresh and capture_message != '正在保存…')

        overlay = result[1] if result and now - result[0] <= .6 and video_fresh else None
        self.video.display(frame if video_fresh else None, overlay)
        alert = bool(overlay and overlay.get('fall_alert'))
        if camera_error or mode_error:
            text = camera_error or mode_error
        elif loaded[0] != request[0]:
            text = '正在切换至' + MODE_LABELS[active]
        elif actual_size is None:
            text = f'正在打开 {profile[0]}×{profile[1]} RGB'
        elif not video_fresh:
            text = '正在等待 Astra 新画面'
        elif alert:
            states = {item.get('fall') for item in overlay['detections']}
            text = '疑似跌倒，请复核' if 'fall_candidate' in states else '地板持续横躺，请复核'
        elif overlay and overlay.get('error'):
            text = overlay['error']
        elif active == 'pose' and overlay and not overlay['detections']:
            text = '未检出可供姿态检查的人员 · 待复核'
        elif active == 'pose' and overlay and not overlay.get('pose_view_calibrated'):
            text = '当前画面无匹配的床区和地板区标定 · 横躺待复核'
        elif is_photo and capture_message:
            text = capture_message
        elif overlay is not None:
            gallery_count = ''
            if active == 'face':
                count = overlay.get('registered_members')
                gallery_count = '正在确认登记库  ·  ' if count is None else f'登记库 {count} 人  ·  '
            text = f"{gallery_count}检出 {len(overlay['detections'])} 个目标  ·  NPU {overlay['total_ms']} ms"
        else:
            text = '相机在线 · ' + MODE_LABELS[active]
        if door_model is not None:
            text = MODEL_OPTIONS[active][door_model] + ' · ' + text
        if camera_notice:
            text = camera_notice + ' · ' + text
        if owned is False:
            text = '其他程序正在管理相机，请退出该程序以切换分辨率 · ' + text
        if self.notice != text or bool(self.message.property('alert')) != alert:
            self.notice = text
            self.message.setProperty('alert', alert)
            self.message.setObjectName('Alert' if alert else 'Muted')
            self.message.style().unpolish(self.message)
            self.message.style().polish(self.message)
            self.message.setText(text)

        elapsed = now - self.sample_time
        if elapsed >= 2:
            inputs = frame.sequence if frame else self.last_input
            outputs = self.video.painted_frames
            sample = {'mode': loaded[1], 'source_fps': round((inputs - self.last_input) / elapsed, 1),
                      'door_model': loaded[2] if loaded[1] == 'door' else None,
                      'window_model': loaded[2] if loaded[1] == 'window' else None,
                      'display_fps': round((outputs - self.last_output) / elapsed, 1),
                      'max_display_gap_ms': round(self.video.max_gap_ms, 1), 'video_fresh': video_fresh,
                      'rgb_size': actual_size, 'sensor_size': sensor_size}
            size_label = f'{actual_size[0]}×{actual_size[1]}  ·  ' if actual_size else ''
            if actual_size == (1280, 960) and sensor_size == (1280, 1024):
                size_label = '1280×960 全幅  ·  '
            self.metrics.setText(f"{size_label}相机 {sample['source_fps']:.1f} FPS  ·  屏幕 {sample['display_fps']:.1f} FPS")
            if self.show_stats:
                print(json.dumps(sample), flush=True)
            self.video.max_gap_ms = 0.
            self.last_input, self.last_output, self.sample_time = inputs, outputs, now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--camera-launch', type=Path, required=True)
    parser.add_argument('--face-model', type=Path, required=True)
    parser.add_argument('--gallery', type=Path, default=Path.home() / 'face-test-gallery.json')
    parser.add_argument('--output-root', type=Path, default=Path.home() / 'captures')
    parser.add_argument('--mode', choices=MODE_LABELS, default='preview')
    parser.add_argument('--door-model', choices=DOOR_MODELS)
    parser.add_argument('--window-model', choices=WINDOW_MODELS)
    resolutions = {f'{w}x{h}': (w, h, fps) for w, h, fps in RGB_PROFILES}
    parser.add_argument('--resolution', choices=resolutions, default='640x480')
    parser.add_argument('--windowed', action='store_true')
    parser.add_argument('--stats', action='store_true')
    parser.add_argument('--web-launch', type=Path,
                        default=Path(__file__).resolve().parents[1] /
                        'vision_console_20261126_actions/run_vision_console.sh')
    parser.add_argument('--enable-web', action='store_true', help='Enable the web console on startup')
    parser.add_argument('--mq2-port', default=os.environ.get('HOMEGUARD_MQ2_PORT'),
                        help='Serial device for STM32 gas telemetry, e.g. /dev/serial/by-path/…')
    args = parser.parse_args()
    if args.door_model is not None and args.mode != 'door':
        parser.error('--door-model requires --mode door')
    if args.window_model is not None and args.mode != 'window':
        parser.error('--window-model requires --mode window')
    cv2.setNumThreads(2)
    app = QApplication([sys.argv[0]])
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    lock = QLockFile(str(Path(args.output_root).resolve().parent / '.homeguard-native-console.lock'))
    if not lock.tryLock(0):
        print('A local HOMEGUARD console is already running or the lock directory is unavailable.', file=sys.stderr)
        return 1
    pipeline = NativePipeline(args.camera_launch, args.face_model, args.gallery, args.output_root, args.mode,
                              rgb_profile=resolutions[args.resolution], door_model=args.window_model or args.door_model)
    window = ConsoleWindow(pipeline, args.stats, mq2_port=args.mq2_port, web_launch=args.web_launch)
    if args.windowed:
        window.resize(1100, 750)
        window.show()
    else:
        window.showFullScreen()
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    pipeline.start()
    if args.enable_web:
        QTimer.singleShot(0, window.web_toggle.click)
    try:
        return app.exec_()
    finally:
        window.refresh.stop()
        window.stop_web()
        if window.mq2_monitor is not None:
            window.mq2_timer.stop()
            window.mq2_monitor.close()
        pipeline.close()
        lock.unlock()


if __name__ == '__main__':
    raise SystemExit(main())
