"""Draw planned visit order and selectable inspection points."""

from hashlib import sha256
from math import cos, isfinite, sin

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QImage, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from .inspection_report_data import RISK_ORDER, xy


COLORS = {"NORMAL": "#2a7157", "ABNORMAL": "#b9343f",
          "INDETERMINATE": "#926000", "NOT_CHECKED": "#667487"}


class ReportMap(QWidget):
    selected = pyqtSignal(int)

    def __init__(self, yaml_path):
        super().__init__()
        self.yaml_path = yaml_path
        self.nodes = []
        self.hits = []
        self.focus = None
        self.source_key = None
        self.base = None
        self.setMinimumSize(250, 150)

    def set_report(self, report):
        self.nodes = []
        if report is None:
            self.base = None
            self.source_key = None
            self.update()
            return
        start = next((row.get("pose") for row in report.events if row.get("event") == "ready"), None)
        self.add_node("起", start)
        waypoint_count = 0
        if not any("waypoints" in station for station in report.stations):
            for waypoint_count, pose in enumerate(report.mission.get("waypoints", []), 1):
                self.add_node(f"T{waypoint_count}", pose)
        for station in report.stations:
            for pose in station.get("waypoints", []):
                waypoint_count += 1
                self.add_node(f"T{waypoint_count}", pose)
            number = station["number"]
            statuses = [check.get("status", "NOT_CHECKED") for check in report.checks
                        if check.get("station", 1) == number]
            status = min(statuses, key=lambda item: RISK_ORDER.get(item, 4), default="NOT_CHECKED")
            self.add_node(str(number), station.get("target"), number, status)
        self.add_node("返", report.mission.get("parking"))
        key = report.mission.get("map_sha256"), report.mission.get("pgm_sha256")
        if self.source_key != key:
            self.source_key = key
            self.base = self.load_base(*key)
        self.update()

    def add_node(self, label, pose, station=None, status=None):
        point = xy(pose)
        if point is not None:
            self.nodes.append((label, point, station, status))

    def load_base(self, yaml_hash, image_hash):
        if not yaml_hash or not image_hash or self.yaml_path is None:
            return None
        try:
            import yaml
        except ImportError:
            return None
        try:
            yaml_data = self.yaml_path.read_bytes()
            image_data = self.yaml_path.with_suffix(".pgm").read_bytes()
            if sha256(yaml_data).hexdigest() != yaml_hash or sha256(image_data).hexdigest() != image_hash:
                return None
            metadata = yaml.safe_load(yaml_data)
            resolution = float(metadata["resolution"])
            ox, oy, yaw = map(float, metadata["origin"])
            image = QImage.fromData(image_data)
            if not all(map(isfinite, (resolution, ox, oy, yaw))) or resolution <= 0 or image.isNull():
                return None
            return image, resolution, ox, oy, yaw
        except (OSError, TypeError, ValueError, KeyError, yaml.YAMLError):
            return None

    def project_nodes(self, painter, rect):
        points = [node[1] for node in self.nodes]
        if self.base is not None:
            image, resolution, ox, oy, yaw = self.base
            scale = min(rect.width() / image.width(), rect.height() / image.height())
            width, height = image.width() * scale, image.height() * scale
            target = QRectF(rect.center().x() - width / 2, rect.center().y() - height / 2, width, height)
            painter.drawImage(target, image)
            factor = scale / resolution
            c, s = cos(yaw), sin(yaw)
            return [QPointF(target.left() + (c * (x - ox) + s * (y - oy)) * factor,
                            target.bottom() - (-s * (x - ox) + c * (y - oy)) * factor) for x, y in points]
        xs, ys = zip(*points)
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        scale = min(rect.width() / max(0.5, max(xs) - min(xs)),
                    rect.height() / max(0.5, max(ys) - min(ys)))
        return [QPointF(rect.center().x() + (x - cx) * scale, rect.center().y() - (y - cy) * scale)
                for x, y in points]

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#e8eef4"))
        self.hits = []
        if not self.nodes:
            painter.setPen(QColor("#51627a"))
            painter.drawText(self.rect(), Qt.AlignCenter, "暂无可定位的巡检点")
            return
        rect = QRectF(self.rect()).adjusted(23, 22, -23, -30)
        positions = self.project_nodes(painter, rect)
        painter.setPen(QPen(QColor("#49617d"), 2, Qt.DashLine))
        for first, second in zip(positions, positions[1:]):
            painter.drawLine(first, second)
        for (label, _, number, status), position in zip(self.nodes, positions):
            if number is None:
                self.draw_marker(painter, position, label, "#354d68", False, 10)
        for (label, _, number, status), position in zip(self.nodes, positions):
            if number is not None:
                self.draw_marker(painter, position, label, COLORS.get(status, COLORS["NOT_CHECKED"]),
                                 number == self.focus, 13)
                self.hits.append((position, number))
        painter.setPen(QColor("#334961"))
        caption = "任务地图 · 计划顺序" if self.base is not None else "点位示意 · 计划顺序"
        painter.drawText(self.rect().adjusted(10, 0, -10, -5), Qt.AlignBottom | Qt.AlignLeft, caption)

    @staticmethod
    def draw_marker(painter, position, label, color, focused, radius):
        if focused:
            painter.setPen(QPen(QColor("#1469ad"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(position, radius + 4, radius + 4)
        painter.setPen(QPen(QColor("#ffffff"), 1))
        painter.setBrush(QColor(color))
        painter.drawEllipse(position, radius, radius)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(QRectF(position.x() - radius, position.y() - radius,
                                radius * 2, radius * 2), Qt.AlignCenter, label)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.hits:
            position = event.localPos()
            distance, number = min(((marker - position).manhattanLength(), number)
                                   for marker, number in self.hits)
            if distance <= 23:
                self.selected.emit(number)
                return
        super().mousePressEvent(event)
