"""Host a native RViz process in the console's X11 window container."""

import os
from pathlib import Path
import re
import signal
from shutil import which
from subprocess import DEVNULL, CalledProcessError, TimeoutExpired, check_output
from time import monotonic

from PyQt5.QtCore import QProcess, QProcessEnvironment, QTimer
from PyQt5.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from .x11_host import X11Host
from .rviz_topics import RVIZ_NS, parked_rviz_remaps


RVIZ_TITLE = "HOMEGUARD inspection RViz"


def rviz_window_id(pid):
    try:
        clients = check_output(["xprop", "-root", "_NET_CLIENT_LIST"], text=True, stderr=DEVNULL, timeout=.3)
        for win_id in reversed(re.findall(r"0x[0-9a-f]+", clients.partition("#")[2], re.IGNORECASE)):
            properties = check_output(["xprop", "-id", win_id, "_NET_WM_PID", "_NET_WM_NAME"],
                                      text=True, stderr=DEVNULL, timeout=.3)
            owner = re.search(r"_NET_WM_PID.*=\s*(\d+)", properties)
            if owner and int(owner[1]) == pid and RVIZ_TITLE in properties:
                return int(win_id, 16)
    except (OSError, CalledProcessError, TimeoutExpired):
        pass
    return None


class NativeRvizPanel(QWidget):
    def __init__(self, reader=None, phase=None):
        super().__init__()
        self.embeddable = QApplication.platformName() == "xcb" and bool(which("xprop"))
        self.attempted = False
        self.closing = False
        self.container = None
        self.window_id = None
        self.suspended_pid = None
        self.retry = QPushButton("重试嵌入 RViz" if self.embeddable else "打开独立 RViz 窗口")
        self.retry.clicked.connect(self.start)
        self.status = QLabel("等待打开原生 RViz" if self.embeddable else "当前桌面会话使用独立 RViz 窗口")
        self.status.setWordWrap(True)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(2, 2, 2, 2)
        self.controls = None
        if reader is not None:
            from .rviz_controls import RvizControls

            self.controls = RvizControls(reader, phase)
            self.layout.addWidget(self.controls)
            self.controls.planner_ready.connect(self.start_embedded)
        self.layout.addWidget(self.status)
        self.layout.addWidget(self.retry)
        self.discovery = QTimer(self)
        self.discovery.setInterval(200)
        self.discovery.timeout.connect(self.attach)
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)

    def showEvent(self, event):
        super().showEvent(event)
        self.resume()
        if self.controls is not None:
            QTimer.singleShot(0, self.controls.start)
        parked_start = self.controls is not None and not self.controls.armed and not self.controls.backend.ready.is_set()
        if parked_start:
            QTimer.singleShot(7000, self.start_embedded)
        else:
            self.start_embedded()

    def hideEvent(self, event):
        super().hideEvent(event)
        QTimer.singleShot(0, self.pause_if_hidden)

    def pause_if_hidden(self):
        if (self.closing or self.isVisible() and not self.window().isMinimized()
                or self.container is None or not self.container.attached or self.suspended_pid):
            return
        if self.controls is not None:
            if self.controls.claims_motion:
                return
            if self.controls.backend.reserved:
                QTimer.singleShot(300, self.pause_if_hidden)
                return
        pid = self.process.processId()
        if pid:
            try:
                # Only the embedded visualizer is stopped. The action proxy and Nav2 stay live.
                os.kill(pid, signal.SIGSTOP)
                self.suspended_pid = pid
            except ProcessLookupError:
                pass

    def resume(self):
        pid, self.suspended_pid = self.suspended_pid, None
        if pid and self.process.processId() == pid:
            try:
                os.kill(pid, signal.SIGCONT)
            except ProcessLookupError:
                pass

    def start_embedded(self):
        if self.isVisible() and self.embeddable and not self.attempted:
            QTimer.singleShot(0, self.start)

    def start(self):
        if self.closing or self.process.state() != QProcess.NotRunning:
            return
        self.attempted = True
        self.retry.hide()
        self.status.show()
        self.status.setText("正在启动原生 RViz…")
        try:
            from ament_index_python.packages import get_package_prefix
            executable = Path(get_package_prefix("rviz2")) / "lib/rviz2/rviz2"
        except (ImportError, LookupError):
            self.status.setText("找不到板端 RViz 安装")
            self.retry.show()
            return
        env = QProcessEnvironment.systemEnvironment()
        if env.value("DISPLAY"):
            env.insert("QT_QPA_PLATFORM", "xcb")
        self.process.setProcessEnvironment(env)
        args = ["-d", str(Path(__file__).with_name("inspection.rviz")), "-t", RVIZ_TITLE,
                "--ros-args", "-r", f"__ns:={RVIZ_NS}"]
        if self.controls is not None and not self.controls.armed:
            args += parked_rviz_remaps()
        self.process.start(str(executable), args)
        if self.embeddable:
            self.deadline = monotonic() + 15
            self.discovery.start()
        else:
            self.status.setText("RViz 正在独立窗口运行")

    def read_output(self):
        output = bytes(self.process.readAllStandardOutput()).decode(errors="replace").strip()
        if output:
            print(output, flush=True)

    def attach(self):
        if monotonic() > self.deadline:
            self.discovery.stop()
            self.status.setText("原生 RViz 窗口未能嵌入，请重试")
            self.process.terminate()
            QTimer.singleShot(1800, self.kill_if_running)
            return
        pid = self.process.processId()
        if not pid:
            return
        identifier = rviz_window_id(pid)
        if not identifier:
            return
        try:
            container = X11Host(self, identifier)
        except OSError as exc:
            self.status.setText(f"无法连接原生 RViz · {exc}")
            self.discovery.stop()
            self.process.terminate()
            return
        self.layout.addWidget(container, 1)
        container.show()
        self.layout.activate()
        if not container.release_from_manager():
            self.drop(container)
            return
        self.discovery.stop()
        self.window_id = identifier
        self.container = container
        QTimer.singleShot(250, self.finish_embed)

    def finish_embed(self):
        container = self.container
        if self.closing or container is None:
            return
        if container.attach():
            self.status.hide()
            print(f"HOMEGUARD_RVIZ embedded pid={self.process.processId()} window=0x{self.window_id:x}", flush=True)
            self.pause_if_hidden()
        else:
            self.process.terminate()

    def drop(self, container):
        self.layout.removeWidget(container)
        container.detach()
        container.deleteLater()

    def kill_if_running(self):
        if self.process.state() != QProcess.NotRunning:
            self.process.kill()

    def failed(self, error):
        if error == QProcess.FailedToStart:
            self.discovery.stop()
            self.status.setText(f"无法启动原生 RViz · {self.process.errorString()}")
            self.retry.show()

    def finished(self, code, _status):
        self.suspended_pid = None
        self.discovery.stop()
        if self.container is not None:
            self.drop(self.container)
            self.container = None
            self.window_id = None
        if not self.closing:
            self.status.setText(f"原生 RViz 已退出（{code}）")
            self.status.show()
            self.retry.show()

    def shutdown(self):
        self.closing = True
        self.resume()
        self.discovery.stop()
        if self.controls is not None:
            self.controls.shutdown()
        if self.container is not None:
            self.container.detach()
        if self.process.state() != QProcess.NotRunning:
            self.process.terminate()
            if not self.process.waitForFinished(1800):
                self.process.kill()
                self.process.waitForFinished(800)
