"""Render the live occupancy grid, active plan, robot pose, and taught inspection points."""

import math
import os
from pathlib import Path

from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QMenu, QToolButton, QToolTip, QWidget

from .obstacle_layers import ObstacleLayers


DEFAULT_MAP = Path.home() / "hec_extension_20261123/output/map1124_toolbox/map1124_toolbox.yaml"
SAVED_MAP = Path(os.environ.get("HOMEGUARD_MAP_YAML", DEFAULT_MAP)).with_suffix(".pgm")
LAYERS = (
    ("scan", "雷达回波 · 红点", True),
    ("cloud", "深度点云 · 绿点", False),
    ("global_costmap", "全局代价地图 · 紫色", False),
    ("local_costmap", "局部代价地图 · 黄色", True),
    ("footprint", "Nav2 车身轮廓 · 青绿线", True),
)
LEGEND = "代价 1–252：紫色（全局）或黄色（局部）\n253：粉红（车身内切区）\n254：深红（致命障碍）\n0、255：透明（自由、未知）\n悬停地图可查看该处原始代价值。"


def cost_palette(red, green, blue):
    return ([0] + [QColor(red, green, blue, 24 + 135 * value // 252).rgba()
                   for value in range(1, 253)]
            + [QColor(244, 51, 132, 190).rgba(), QColor(146, 16, 32, 228).rgba(), 0])


COST_PALETTES = {"global_costmap": cost_palette(112, 50, 216),
                 "local_costmap": cost_palette(244, 181, 14)}


class MapLayerControls(QWidget):
    def __init__(self, view):
        super().__init__()
        self.view = view
        button = QToolButton(self)
        button.setText("地图图层")
        button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(button)
        self.actions = {}
        for name, label, enabled in LAYERS:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(enabled)
            action.toggled.connect(lambda checked, key=name: view.show_layer(key, checked))
            self.actions[name] = (action, label)
        menu.addSeparator()
        legend = menu.addAction("粉红 253 · 深红 254")
        legend.setToolTip(LEGEND)
        menu.setToolTipsVisible(True)
        button.setMenu(menu)
        self.parameters = QLabel()
        self.parameters.setWordWrap(True)
        self.parameters.setTextFormat(Qt.PlainText)
        self.parameters.setToolTip("R 为膨胀半径，k 为代价缩放系数。\n" + LEGEND)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(button)
        layout.addWidget(self.parameters, 1)
        self.refresh(ObstacleLayers())

    def refresh(self, layers):
        labels = []
        for name, values in (("局部", layers.local_inflation), ("全局", layers.global_inflation)):
            labels.append(f"{name} R={values[0]:.3g} m / k={values[1]:.3g}" if values is not None
                          else f"{name}参数待数据")
        status = "    ".join(labels)
        if status != self.parameters.text():
            self.parameters.setText(status)
        for name, (action, label) in self.actions.items():
            current = label if getattr(layers, name) else f"{label}（待数据）"
            if action.text() != current:
                action.setText(current)


class MapView(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(270, 250)
        self.saved = QImage(str(SAVED_MAP))
        self.grid = self.live = self.pose = None
        self.points = ()
        self.plan = ()
        self.route = ()
        self.destination = None
        self.obstacles = ObstacleLayers()
        self.visible_layers = {name for name, _, enabled in LAYERS if enabled}
        self.cost_images = {}

    def show_layer(self, name, enabled):
        if enabled:
            self.visible_layers.add(name)
            if name in COST_PALETTES:
                self.make_cost_image(name)
        else:
            self.visible_layers.discard(name)
            self.cost_images.pop(name, None)
        self.update()

    def set_route(self, waypoints, destination):
        self.route, self.destination = waypoints, destination
        self.update()

    def update_map(self, grid, pose, points=(), *, plan=(), obstacles=ObstacleLayers()):
        if (grid is self.grid and pose == self.pose and points is self.points and plan is self.plan
                and all(getattr(obstacles, name) is getattr(self.obstacles, name) for name, _, _ in LAYERS)):
            return
        if grid is not self.grid:
            self.grid = grid
            self.live = None
            if grid is not None:
                raw = QImage(grid.pixels, grid.width, grid.height,
                             grid.width, QImage.Format_Grayscale8)
                self.live = raw.mirrored(False, True)
        previous = self.obstacles
        self.pose, self.points, self.plan, self.obstacles = pose, points, plan, obstacles
        for name in COST_PALETTES:
            if name in self.visible_layers and getattr(obstacles, name) is not getattr(previous, name):
                self.make_cost_image(name)
        self.update()

    def make_cost_image(self, name):
        self.cost_images.pop(name, None)
        layer = getattr(self.obstacles, name)
        if layer is not None:
            raw = QImage(layer.cells, layer.width, layer.height, layer.width, QImage.Format_Indexed8)
            raw.setColorTable(COST_PALETTES[name])
            self.cost_images[name] = raw.mirrored(False, True)

    def project(self, x, y, target, scale, *, clip=True):
        grid = self.grid
        dx, dy = x - grid.x, y - grid.y
        cosine, sine = math.cos(grid.yaw), math.sin(grid.yaw)
        u = (cosine * dx + sine * dy) / grid.resolution
        v = (-sine * dx + cosine * dy) / grid.resolution
        if clip and not (0 <= u < grid.width and 0 <= v < grid.height):
            return None
        return QPointF(target.left() + u * scale, target.bottom() - v * scale)

    def draw_costmaps(self, painter, target, scale):
        for name, image in self.cost_images.items():
            if name not in self.visible_layers:
                continue
            layer = getattr(self.obstacles, name)
            cell = layer.resolution / self.grid.resolution * scale
            anchor = self.project(layer.x, layer.y, target, scale, clip=False)
            painter.save()
            painter.setClipRect(target)
            painter.translate(anchor)
            painter.rotate(-math.degrees(layer.yaw - self.grid.yaw))
            painter.drawImage(QRectF(0, -layer.height * cell, layer.width * cell, layer.height * cell), image)
            painter.restore()

    def draw_obstacles(self, painter, target, scale):
        painter.save()
        painter.setClipRect(target)
        for name, color in (("cloud", "#31843e"), ("scan", "#ed361e")):
            if name in self.visible_layers:
                dots = QPolygonF([self.project(x, y, target, scale, clip=False)
                                  for x, y in getattr(self.obstacles, name)])
                painter.setPen(QPen(QColor(color), 2.4, Qt.SolidLine, Qt.RoundCap))
                painter.drawPoints(dots)
        if "footprint" in self.visible_layers and len(self.obstacles.footprint) >= 3:
            polygon = QPolygonF([self.project(x, y, target, scale, clip=False)
                                for x, y in self.obstacles.footprint])
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#063c39"), 3.4))
            painter.drawPolygon(polygon)
            painter.setPen(QPen(QColor("#4af3ce"), 1.7))
            painter.drawPolygon(polygon)
        painter.restore()

    def map_target(self, image):
        scale = min((self.width() - 12) / image.width(), (self.height() - 12) / image.height())
        width, height = image.width() * scale, image.height() * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height), scale

    def event(self, event):
        if event.type() == QEvent.ToolTip and self.grid is not None:
            target, scale = self.map_target(self.live)
            pos = event.pos()
            details = []
            if target.contains(QPointF(pos)):
                u = (pos.x() - target.left()) * self.grid.resolution / scale
                v = (target.bottom() - pos.y()) * self.grid.resolution / scale
                co, si = math.cos(self.grid.yaw), math.sin(self.grid.yaw)
                x = self.grid.x + co * u - si * v
                y = self.grid.y + si * u + co * v
                for name, label in (("global_costmap", "全局"), ("local_costmap", "局部")):
                    layer = getattr(self.obstacles, name)
                    if name in self.visible_layers and layer is not None:
                        dx, dy = x - layer.x, y - layer.y
                        c, s = math.cos(layer.yaw), math.sin(layer.yaw)
                        col = math.floor((c * dx + s * dy) / layer.resolution)
                        row = math.floor((-s * dx + c * dy) / layer.resolution)
                        if 0 <= col < layer.width and 0 <= row < layer.height:
                            cost = layer.cells[row * layer.width + col]
                            details.append(f"{label}代价 {cost}" + ("（未知）" if cost == 255 else ""))
            if details:
                QToolTip.showText(event.globalPos(), "\n".join(details) + f"\nmap ({x:.2f}, {y:.2f}) m", self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def numbered_points(self, target, scale):
        if self.grid is None:
            return
        for number, point in enumerate(self.points, 1):
            if point["map_id"] != self.grid.map_id:
                continue
            anchor = self.project(point["x"], point["y"], target, scale)
            if anchor is not None:
                yield number, anchor

    def draw_points(self, painter, target, scale):
        occupied = []
        bounds = self.rect().adjusted(2, 2, -2, -2)
        for number, anchor in self.numbered_points(target, scale):
            label = str(number)
            width = max(24, painter.fontMetrics().horizontalAdvance(label) + 12)
            offsets = ((12, -30), (-width-12, -30), (12, 7), (-width-12, 7),
                       (12, -57), (-width-12, -57), (12, 34), (-width-12, 34))
            for dx, dy in offsets:
                x = max(bounds.left(), min(anchor.x() + dx, bounds.right() - width))
                y = max(bounds.top(), min(anchor.y() + dy, bounds.bottom() - 23))
                rect = QRectF(x, y, width, 23)
                if not any(rect.intersects(previous) for previous in occupied):
                    break
            occupied.append(rect)
            painter.setPen(QPen(QColor("#995117"), 1.5))
            painter.drawLine(anchor, rect.center())
            painter.setBrush(QColor("#ffc478"))
            painter.drawEllipse(anchor, 3, 3)
            painter.drawRoundedRect(rect, 8, 8)
            painter.setPen(QColor("#17212a"))
            painter.drawText(rect, Qt.AlignCenter, label)

    def draw_plan(self, painter, target, scale):
        curve = QPainterPath()
        connected = False
        for x, y in self.plan:
            anchor = self.project(x, y, target, scale)
            if anchor is None:
                connected = False
            elif connected:
                curve.lineTo(anchor)
            else:
                curve.moveTo(anchor)
                connected = True
        if curve.isEmpty():
            return
        edge = QColor("#102c3b")
        color = QColor("#28bbff")
        painter.setBrush(Qt.NoBrush)
        for stroke, width in ((edge, 5), (color, 2.8)):
            painter.setPen(QPen(stroke, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(curve)
        label = "Nav2 规划路径"
        badge_width = painter.fontMetrics().horizontalAdvance(label) + 32
        badge = QRectF(self.width() - badge_width - 8, 8, badge_width, 24)
        painter.setPen(Qt.NoPen)
        painter.setBrush(edge)
        painter.drawRoundedRect(badge, 7, 7)
        painter.setPen(QPen(color, 3, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(badge.left() + 8, badge.center().y()),
                         QPointF(badge.left() + 20, badge.center().y()))
        painter.setPen(QColor("#eff8fa"))
        painter.drawText(badge.adjusted(25, 0, -6, 0), Qt.AlignVCenter | Qt.AlignLeft, label)

    def draw_route(self, painter, target, scale):
        if not self.route or self.route[0]["map_id"] != self.grid.map_id:
            return
        points = [self.project(point["x"], point["y"], target, scale, clip=False) for point in self.route]
        anchors = list(points)
        if self.destination and self.destination["map_id"] == self.grid.map_id:
            anchors.append(self.project(self.destination["x"], self.destination["y"], target, scale, clip=False))
        painter.save()
        painter.setClipRect(target)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#056b5b"), 2, Qt.DashLine))
        painter.drawPolyline(QPolygonF(anchors))
        for number, (point, anchor) in enumerate(zip(self.route, points), 1):
            angle = point["yaw"] - self.grid.yaw
            direction = QPointF(math.cos(angle), -math.sin(angle))
            normal = QPointF(-direction.y(), direction.x())
            tip = anchor + direction * 22
            painter.setPen(QPen(QColor("#075448"), 2.8))
            painter.drawLine(anchor, tip)
            painter.drawLine(tip, tip - direction * 7 + normal * 4)
            painter.drawLine(tip, tip - direction * 7 - normal * 4)
            label = str(number)
            width = painter.fontMetrics().horizontalAdvance(label) + 9
            badge = QRectF(anchor.x() - width / 2, anchor.y() - 9, width, 18)
            painter.setBrush(QColor("#dcfaee"))
            painter.drawRoundedRect(badge, 5, 5)
            painter.drawText(badge, Qt.AlignCenter, label)
        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#182a32"))
        image = self.live if self.live is not None else self.saved
        if image.isNull():
            painter.setPen(QColor("#eef4f4"))
            painter.drawText(self.rect(), Qt.AlignCenter, "等待地图")
            return
        target, scale = self.map_target(image)
        painter.drawImage(target, image)
        if self.grid is None:
            return
        self.draw_costmaps(painter, target, scale)
        painter.setRenderHint(QPainter.Antialiasing)
        self.draw_obstacles(painter, target, scale)
        self.draw_route(painter, target, scale)
        self.draw_plan(painter, target, scale)
        if self.pose is not None:
            x, y, yaw = self.pose
            start = self.project(x, y, target, scale)
            if start is not None:
                heading = yaw - self.grid.yaw
                tip = start + QPointF(16 * math.cos(heading), -16 * math.sin(heading))
                painter.setPen(QPen(QColor("#101d24"), 2))
                painter.setBrush(QColor("#38d4ae"))
                painter.drawEllipse(start, 6, 6)
                painter.setPen(QPen(QColor("#00795e"), 3))
                painter.drawLine(start, tip)
        self.draw_points(painter, target, scale)
