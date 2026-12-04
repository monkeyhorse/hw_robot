"""Draw calibrated bed and floor polygons over a stationary RGB frame."""

from time import monotonic

import cv2
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QHBoxLayout,
                             QLabel, QPushButton, QVBoxLayout, QWidget)

from pose_observation import (MAX_POSE_PERSISTENCE, MIN_POSE_PERSISTENCE, PointSafetyZone,
                              save_pose_persistence)
from pose_regions import save_reference
from rgb_stream import RESOLUTIONS, sensor_profile

from .inspection_points import recorded_pose


class RegionCanvas(QWidget):
    def __init__(self, *, colors=None):
        super().__init__()
        self.setMinimumSize(320, 240)
        self.image = None
        self.colors = colors or {"bed": "#4ade80", "floor": "#38bdf8"}
        self.active = next(iter(self.colors))
        self.regions = {name: [] for name in self.colors}

    def set_image(self, image):
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        self.image = QImage(rgb.data, width, height, rgb.strides[0], QImage.Format_RGB888).copy()
        for points in self.regions.values():
            points.clear()
        self.update()

    def image_rect(self):
        scale = min(self.width() / self.image.width(), self.height() / self.image.height())
        width, height = self.image.width() * scale, self.image.height() * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def mousePressEvent(self, event):
        if self.image is None or event.button() != Qt.LeftButton:
            return
        rect = self.image_rect()
        if rect.contains(event.localPos()):
            normalized = [(event.localPos().x() - rect.x()) / rect.width(),
                          (event.localPos().y() - rect.y()) / rect.height()]
            self.regions[self.active].append(normalized)
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#101820"))
        if self.image is None:
            painter.setPen(Qt.white)
            painter.drawText(self.rect(), Qt.AlignCenter, "停稳后抓取当前画面")
            return
        rect = self.image_rect()
        painter.drawImage(rect, self.image)
        for kind, coordinates in self.regions.items():
            points = QPolygonF([QPointF(rect.x() + x * rect.width(), rect.y() + y * rect.height())
                                for x, y in coordinates])
            color = QColor(self.colors[kind])
            painter.setPen(QPen(color, 3))
            if len(points) >= 3:
                fill = QColor(color)
                fill.setAlpha(46)
                painter.setBrush(fill)
                painter.drawPolygon(points)
            elif len(points) == 2:
                painter.drawPolyline(points)
            painter.setBrush(color)
            for point in points:
                painter.drawEllipse(point, 4, 4)


class PointSafetyDialog(QDialog):
    def __init__(self, pipeline, telemetry, resolution, existing, parent=None):
        super().__init__(parent)
        self.setWindowTitle("绘制巡检点姿态安全区")
        self.resize(680, 520)
        self.pipeline = pipeline
        self.telemetry = telemetry
        self.profile = RESOLUTIONS[resolution]
        self.existing = PointSafetyZone(existing) if existing else None
        self.reference = None
        self.zone = None
        self.canvas = RegionCanvas(colors={"safe": "#4ade80"})
        self.status = QLabel()
        self.status.setWordWrap(True)

        actions = QHBoxLayout()
        for title, action in (("抓取当前帧", self.capture), ("撤销顶点", self.undo), ("清空重画", self.clear)):
            button = QPushButton(title)
            button.clicked.connect(action)
            actions.addWidget(button)
        if self.existing:
            remove = QPushButton("移除此点安全区")
            remove.clicked.connect(self.remove)
            actions.addWidget(remove)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.Save)
        self.save_button.setText("保存到姿态对象")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        self.save_button.setEnabled(False)

        layout = QVBoxLayout(self)
        layout.addLayout(actions)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.capture()

    def capture(self):
        try:
            frame, *_ = self.pipeline.snapshot()
            snapshot = self.telemetry.snapshot()
            location = recorded_pose(snapshot, "姿态安全区")
            profile, _, _, _, sensor = self.pipeline.rgb_status()
            if (frame is None or monotonic() - frame.received_at > .35
                    or frame.camera_revision != self.pipeline.camera_revision
                    or profile != self.profile or sensor != sensor_profile(self.profile)[:2]
                    or frame.pixels.shape[:2] != self.profile[:2][::-1]):
                width, height = self.profile[:2]
                raise ValueError(f"请等待 {width}×{height} 的新相机画面，然后点「抓取当前帧」")
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        pose = [location[key] for key in ("x", "y", "yaw")]
        size = self.profile[:2]
        self.reference = dict(map_id=location["map_id"], pose=pose, size=list(size))
        self.canvas.set_image(frame.pixels)
        if self.existing and self.existing.matches(location["map_id"], pose, size):
            self.canvas.regions["safe"] = self.existing.regions["safe"].tolist()
        self.status.setText("沿允许横躺的区域边缘顺序点选角点。人体跨出边界时仍可告警。")
        self.save_button.setEnabled(True)

    def undo(self):
        if self.canvas.regions["safe"]:
            self.canvas.regions["safe"].pop()
            self.canvas.update()

    def clear(self):
        self.canvas.regions["safe"].clear()
        self.canvas.update()

    def remove(self):
        self.zone = None
        self.accept()

    def save(self):
        if self.reference is None:
            return
        try:
            self.zone = PointSafetyZone(dict(self.reference, polygon=self.canvas.regions["safe"])).as_dict()
        except (TypeError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self.accept()


class PoseRegionPanel(QWidget):
    def __init__(self, pipeline, telemetry, parent=None):
        super().__init__(parent)
        self.pipeline = pipeline
        self.telemetry = telemetry
        self.sample = None
        self.canvas = RegionCanvas()
        self.layer = QComboBox()
        self.layer.addItem("床面（绿）", "bed")
        self.layer.addItem("地板（蓝）", "floor")
        self.layer.currentIndexChanged.connect(self.select_layer)
        capture = QPushButton("抓取当前帧")
        capture.clicked.connect(self.capture)
        undo = QPushButton("撤销顶点")
        undo.clicked.connect(self.undo)
        clear = QPushButton("清空当前区域")
        clear.clicked.connect(self.clear)
        self.save_button = QPushButton("保存标定")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save)

        self.persistence = QDoubleSpinBox()
        self.persistence.setDecimals(1)
        self.persistence.setRange(MIN_POSE_PERSISTENCE, MAX_POSE_PERSISTENCE)
        self.persistence.setSingleStep(.5)
        self.persistence.setSuffix(" 秒")
        self.persistence.setMinimumHeight(44)
        self.persistence.setValue(pipeline.models.pose_persistence_seconds)
        self.persistence.setAccessibleName("持续横躺告警时长")
        self.persistence.setToolTip("用于未确认在安全区的持续横躺告警。仍需同一人的连续有效姿态帧。")
        persistence_label = QLabel("持续横躺告警时长")
        persistence_label.setBuddy(self.persistence)
        save_settings = QPushButton("保存告警设置")
        save_settings.clicked.connect(self.save_settings)
        alert_controls = QHBoxLayout()
        alert_controls.addWidget(persistence_label)
        alert_controls.addWidget(self.persistence)
        alert_controls.addWidget(save_settings)
        alert_controls.addStretch()

        self.status = QLabel("沿床垫承托面和可见地板依次点选顶点，床缘留出空白。")
        self.status.setWordWrap(True)
        controls = QHBoxLayout()
        for widget in (capture, self.layer, undo, clear, self.save_button):
            controls.addWidget(widget)
        layout = QVBoxLayout(self)
        layout.addLayout(alert_controls)
        layout.addLayout(controls)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.status)

    def save_settings(self):
        seconds = self.persistence.value()
        try:
            save_pose_persistence(seconds)
        except (OSError, ValueError) as exc:
            self.status.setText(f"保存告警设置失败。{exc}")
            return
        self.pipeline.models.set_pose_persistence(seconds)
        self.status.setText(f"持续横躺告警时长已保存为 {seconds:g} 秒。")

    def select_layer(self, _):
        self.canvas.active = self.layer.currentData()

    def capture(self):
        frame, *_ = self.pipeline.snapshot()
        state = self.telemetry.snapshot()
        now = monotonic()
        if (not state.stationary or state.pose is None or not state.grid or not state.grid.map_id
                or now - state.observed_at > .3):
            self.status.setText("请等车辆停稳，并确认地图和定位有效。")
            return
        if frame is None or now - frame.received_at > .35:
            self.status.setText("没有收到足够新的 RGB 画面。")
            return
        image = frame.pixels.copy()
        if abs(image.shape[1] / image.shape[0] / (4 / 3) - 1) > .01:
            self.status.setText("请在视觉控制台选择 1280×960 全幅或 640×480，再抓取标定画面。")
            return
        self.sample = (image, state.grid.map_id, state.pose)
        self.canvas.set_image(image)
        self.save_button.setEnabled(True)
        self.status.setText("沿床面依次点选顶点，再切换到地板并点选顶点。建议在区域内无人时标定。")

    def undo(self):
        points = self.canvas.regions[self.canvas.active]
        if points:
            points.pop()
            self.canvas.update()

    def clear(self):
        self.canvas.regions[self.canvas.active].clear()
        self.canvas.update()

    def save(self):
        try:
            target, counts = save_reference(*self.sample, self.canvas.regions)
        except (ValueError, OSError, cv2.error) as exc:
            self.status.setText(f"保存失败。请确认两个区域各有至少三个有效顶点。{exc}")
            return
        self.save_button.setEnabled(False)
        self.pipeline.select("preview")
        detail = f"床面 {counts['bed']} 个参考特征，地板 {counts['floor']} 个参考特征。"
        if min(counts.values()) < 12:
            detail += " 纹理不足时该参考图只适合停稳视角。"
        self.status.setText(f"已保存 {target.stem[:8]}。{detail}")
