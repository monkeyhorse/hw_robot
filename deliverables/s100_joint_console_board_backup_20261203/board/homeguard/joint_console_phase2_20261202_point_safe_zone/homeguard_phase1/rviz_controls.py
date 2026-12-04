"""RViz navigation mode and readback of the active inflation parameters."""

import os
from pathlib import Path
import signal

from PyQt5.QtCore import QSignalBlocker, QProcess, QProcessEnvironment, QTimer, pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QWidget

from .motion_interlock import BUSY_MESSAGE
from .rviz_actions import RvizActions


class RvizControls(QWidget):
    message = pyqtSignal(str)
    planner_ready = pyqtSignal()

    def __init__(self, reader, phase):
        super().__init__()
        self.reader, self.phase = reader, phase
        self.armed = phase.armed
        self.backend = RvizActions(reader, self.message.emit, armed=self.armed)
        self.status = QLabel("停车规划预览 · Nav2 Goal 点选" if not self.armed else "实车导航待现场确认")
        self.values = QLabel("等待 Nav2 膨胀参数")
        self.authorize = QCheckBox("现场已确认路线与净空")
        self.authorize.setVisible(self.armed)
        self.authorize.toggled.connect(self.set_authorized)
        row = QHBoxLayout(self)
        row.setContentsMargins(7, 4, 7, 4)
        row.addWidget(self.status, 2)
        row.addWidget(self.values, 1)
        row.addWidget(self.authorize)
        self.message.connect(self.status.setText)
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.refresh)
        self.preview = QProcess(self)
        self.preview.setProcessChannelMode(QProcess.MergedChannels)
        self.preview.readyReadStandardOutput.connect(self.preview_output)
        self.preview.finished.connect(self.preview_finished)
        self.preview.errorOccurred.connect(self.preview_error)
        self.closing = False
        self.log_tail = ""
        self.backend.worker.start()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def start(self):
        if self.closing or self.armed or self.preview.state() != QProcess.NotRunning:
            return
        self.status.setText("正在启动停车规划预览…")
        self.log_tail = ""
        environment = QProcessEnvironment.systemEnvironment()
        tf_runtime = Path.home() / "hec_extension_20261123/src/map1124_toolbox/tf2_runtime_arm64"
        if tf_runtime.is_dir():
            environment.insert("LD_LIBRARY_PATH", f"{tf_runtime}:{environment.value('LD_LIBRARY_PATH')}")
        self.preview.setProcessEnvironment(environment)
        self.preview.start("ros2", ["launch", str(Path(__file__).with_name("rviz_preview.launch.py"))])

    def preview_output(self):
        output = bytes(self.preview.readAllStandardOutput()).decode(errors="replace")
        if output:
            print(output.strip(), flush=True)
        observed = self.log_tail + output
        if "Managed nodes are active" in observed and not self.backend.ready.is_set():
            self.backend.ready.set()
            self.status.setText("停车规划预览 · 用 Nav2 Goal 选位置和朝向")
            self.planner_ready.emit()
        self.log_tail = observed[-120:]

    def preview_finished(self, *_):
        self.backend.ready.clear()
        self.backend.cancelled.set()
        if not self.closing:
            self.status.setText("停车规划预览已退出 · 重新打开 RViz 标签重试")

    def preview_error(self, error):
        if error == QProcess.FailedToStart:
            self.status.setText("无法启动停车规划预览")

    def set_authorized(self, enabled):
        if enabled and self.armed and self.phase.worker is None:
            try:
                granted = self.backend.authorize(True)
                message = BUSY_MESSAGE
            except OSError:
                granted = False
                message = "运动权限暂不可用"
            if granted:
                self.status.setText("已允许 RViz 提交导航 · 终点停稳确认")
            else:
                with QSignalBlocker(self.authorize):
                    self.authorize.setChecked(False)
                self.status.setText(message)
        else:
            self.backend.authorize(False)
            if self.armed:
                self.status.setText("实车导航待现场确认")
        self.phase.update_start_button()

    @property
    def claims_motion(self):
        return self.armed and (self.backend.authorized.is_set() or self.backend.reserved)

    def refresh(self):
        data = self.reader.snapshot().obstacles
        labels = []
        for name, pair in (("全局", data.global_inflation), ("局部", data.local_inflation)):
            labels.append(f"{name} R={pair[0]:.2f} m / k={pair[1]:g}" if pair is not None else f"{name}待数据")
        self.values.setText("   ".join(labels))
        if self.armed:
            self.authorize.setEnabled(self.phase.worker is None)
            self.phase.update_start_button()

    def shutdown(self):
        self.closing = True
        self.timer.stop()
        self.backend.stop()
        if self.preview.state() != QProcess.NotRunning:
            try:
                os.kill(self.preview.processId(), signal.SIGINT)
            except ProcessLookupError:
                pass
            if not self.preview.waitForFinished(5000):
                self.preview.terminate()
                self.preview.waitForFinished(1500)
