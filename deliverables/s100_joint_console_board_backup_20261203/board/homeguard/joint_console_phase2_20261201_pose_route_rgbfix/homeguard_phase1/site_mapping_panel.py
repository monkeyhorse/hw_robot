"""Give the operator a complete SLAM-to-navigation workflow from the console."""

import os
from pathlib import Path

from PyQt5.QtCore import QProcess, QSignalBlocker, QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                             QMessageBox, QPushButton, QVBoxLayout, QWidget)

from .site_mapping import OUTPUT, PYTHON, RECORDS, saved_maps, session, validate_name


class SiteMappingPanel(QWidget):
    blocking_motion = pyqtSignal(bool)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.operation = ""
        self.last_blocked = None
        self.last_error = ""
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如 demo_site_a")
        self.name.setMaxLength(48)
        self.name.textChanged.connect(self.refresh)
        self.current = Path(os.environ.get("HOMEGUARD_MAP_YAML", "")).stem or "待加载"
        self.maps = QComboBox()
        self.saved_parking = QLabel()
        self.catalog = {}
        self.progress = QLabel()
        self.parking = QLabel()
        self.status = QLabel("输入一个新地图名。建图结束后，把车停在演示的起点并记录朝向。")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(50)
        self.locations = QLabel(f"地图：{OUTPUT}\n切换备份：{RECORDS / 'archives'}")
        self.locations.setTextFormat(Qt.PlainText)
        self.locations.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.locations.setWordWrap(True)

        self.buttons = {}
        for action, title in (("start", "开始建图"), ("view", "打开建图 RViz"),
                              ("keyboard", "打开键盘遥控"), ("record", "记录停车位姿"),
                              ("save", "保存新地图"), ("switch", "加载到原生 RViz"),
                              ("cancel", "结束建图"), ("switch-existing", "切换已有地图")):
            button = QPushButton(title)
            button.setMinimumHeight(36)
            button.clicked.connect(lambda _, step=action: self.start(step))
            self.buttons[action] = button

        existing = QGroupBox("已有地图")
        form = QFormLayout(existing)
        switch_actions = QHBoxLayout()
        switch_actions.addWidget(self.maps, 1)
        switch_actions.addWidget(self.buttons["switch-existing"])
        form.addRow("选择地图", switch_actions)
        form.addRow("停车位姿", self.saved_parking)

        mapping = QGroupBox("建图")
        form = QFormLayout(mapping)
        form.addRow("新地图名", self.name)
        form.addRow("会话", self.progress)
        mapping_actions = QHBoxLayout()
        for key in ("start", "view", "keyboard", "cancel"):
            mapping_actions.addWidget(self.buttons[key])
        form.addRow(mapping_actions)
        keys = QLabel("建图遥控：z 降速，i 前进，j / l 转向，k 或空格停车。")
        keys.setWordWrap(True)
        form.addRow(keys)

        output = QGroupBox("停车、保存和加载")
        form = QFormLayout(output)
        form.addRow("停车位姿", self.parking)
        save_actions = QHBoxLayout()
        for key in ("record", "save", "switch"):
            save_actions.addWidget(self.buttons[key])
        form.addRow(save_actions)
        form.addRow(self.locations)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(16)
        layout.addWidget(existing)
        layout.addWidget(mapping)
        layout.addWidget(output)
        layout.addWidget(self.status)
        layout.addStretch()
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.maps.currentIndexChanged.connect(self.refresh)
        self.refresh_catalog()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_catalog()

    def refresh_catalog(self):
        selected = self.maps.currentData()
        self.catalog = saved_maps()
        with QSignalBlocker(self.maps):
            self.maps.clear()
            for name in self.catalog:
                self.maps.addItem(f"{name}（当前）" if name == self.current else name, name)
            index = self.maps.findData(selected)
            if index < 0:
                alternate = next((name for name in self.catalog if name != self.current), self.current)
                index = self.maps.findData(alternate)
            self.maps.setCurrentIndex(index)
        self.refresh()

    def refresh(self):
        read_error = None
        try:
            data = session()
        except (OSError, ValueError) as error:
            read_error = str(error)
            data = {"name": "读取失败", "saved": False, "pose": None}
        busy = bool(self.operation)
        blocked = bool(data) or self.operation in ("start", "switch-existing")
        if blocked != self.last_blocked:
            self.last_blocked = blocked
            self.blocking_motion.emit(blocked)
        # Keep checking the mapping interlock while hidden without refreshing its controls.
        if not self.isVisible():
            return
        if read_error is not None:
            self.status.setText(f"建图会话无法读取：{read_error}")
        if data and data.get("error") and data["error"] != self.last_error:
            self.last_error = data["error"]
            self.status.setText(self.last_error)
        if data and self.name.text() != data["name"]:
            self.name.setText(data["name"])
        self.name.setEnabled(not data and not busy)
        saved = bool(data and data["saved"])
        selected = self.maps.currentData()
        saved_pose = self.catalog.get(selected)
        self.maps.setEnabled(bool(self.catalog) and not busy and not data)
        self.saved_parking.setText(self.pose_text(saved_pose) if saved_pose else "暂无带停车位姿的地图")
        pose = data["pose"] if data else None
        self.progress.setText(f"{data['name']} · {'已保存' if saved else '建图'}" if data else f"当前导航地图：{self.current}")
        self.parking.setText(self.pose_text(pose) if pose else "待记录")
        start = bool(self.name.text().strip()) and (not data or not (saved or data.get("mapping_ready")))
        for key, enabled in {"start": start, "view": data, "keyboard": data and data.get("mapping_ready") and not saved,
                             "record": data and not saved, "save": pose and not saved,
                             "switch": saved, "cancel": data,
                             "switch-existing": saved_pose and selected != self.current and not data}.items():
            self.buttons[key].setEnabled(bool(enabled) and not busy)

    @staticmethod
    def pose_text(pose):
        return f"x={pose[0]:.3f} m    y={pose[1]:.3f} m    yaw={pose[2]:.3f} rad"

    def start(self, action):
        if self.operation:
            return
        if action in ("start", "switch-existing"):
            phase = self.window.phase2
            controls = self.window.rviz.controls
            if phase.worker is not None or (controls is not None and controls.claims_motion):
                self.status.setText("请先结束巡检或导航，取消 RViz 现场确认，并确认小车已停稳。")
                return
        if action == "start":
            name = self.name.text().strip()
            try:
                validate_name(name)
            except RuntimeError as error:
                self.status.setText(str(error))
                return
            if QMessageBox.question(self, "开始现场建图", "确认小车已停稳，并切出实车巡检，开始在新场地建图？",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            args = [action, name]
        elif action == "switch-existing":
            name = self.maps.currentData()
            if name is None or name == self.current:
                return
            if QMessageBox.question(
                    self, "切换已有地图", f"确认小车已停在 {name} 的停车位置，且车头朝向与记录一致？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            args = [action, name]
        else:
            args = [action]
            if action == "switch" and QMessageBox.question(
                    self, "加载新地图", "确认小车仍在记录的停车位置和朝向？控制台将重新打开原生 RViz。",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            if action == "cancel" and QMessageBox.question(
                    self, "结束建图", "结束本次建图？已保存的地图会保留。",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        self.operation = action
        self.status.setText(f"正在{self.buttons[action].text()}…")
        self.refresh()
        self.process.start(PYTHON, ["-B", "-m", "homeguard_phase1.site_mapping", *args])

    def finished(self, code, _status):
        report = bytes(self.process.readAllStandardOutput()).decode(errors="replace").strip()
        self.operation = ""
        self.status.setText(report or ("操作完成" if code == 0 else f"操作退出码 {code}"))
        self.refresh_catalog()

    def failed(self, error):
        if error == QProcess.FailedToStart:
            self.operation = ""
            self.status.setText(self.process.errorString())
            self.refresh()
