"""Bring the existing S100 voice session into the joint console."""

from pathlib import Path
from time import monotonic

from PyQt5.QtCore import QEvent, QProcess, Qt, QTimer
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolBar, QWidget


SESSION = "s100_voice"
SESSION_TARGET = f"={SESSION}:"
VOICE_ENTRY = Path.home() / "s100_llm_ws/bin/voice-control"


def read_voice_status(output):
    state, transcript, obstacle = "启动中", "", ""
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("等待“小薇小薇”"):
            state = "待唤醒"
        elif line.startswith(("已唤醒", "开始录音")):
            state, obstacle = "录音中", ""
        elif line.startswith("录音结束"):
            state = "识别中"
        elif line.startswith("识别结果："):
            state, transcript, obstacle = "处理中", line.split("：", 1)[1], ""
        elif line.startswith(("执行中。", "正在执行 ", "导航中。", "跟随中。")):
            state = "动作执行中"
        elif line.startswith("请面向车头相机"):
            state = "等待人体锁定"
        elif "有障碍，无法" in line and len(line) < 160:
            obstacle = line
    detail = "最近识别　" + transcript if transcript else "说「小薇小薇」唤醒"
    if obstacle:
        detail = f"{detail} · {obstacle}"
    return state, detail


class VoiceToolbar(QToolBar):
    def __init__(self, parent=None):
        super().__init__("语音控制", parent)
        self.console_window = parent
        self.setObjectName("voiceControlBar")
        self.setAccessibleName("语音控制")
        self.setAllowedAreas(Qt.TopToolBarArea)
        self.setMovable(False)
        self.setFloatable(False)

        row = QWidget(self)
        row.setObjectName("voiceControlRow")
        row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row.setMinimumHeight(44)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(10)
        title = QLabel("语音控制", row)
        title.setObjectName("voiceControlTitle")
        self.status = QLabel(row)
        self.status.setObjectName("voiceControlStatus")
        self.detail = QLabel(row)
        self.detail.setObjectName("voiceControlDetail")
        self.detail.setTextFormat(Qt.PlainText)
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.button = QPushButton(row)
        self.button.setMinimumHeight(32)
        self.button.setMinimumWidth(92)
        self.button.clicked.connect(self.toggle_voice)
        self.fullscreen_button = QPushButton("全屏", row)
        self.fullscreen_button.setMinimumHeight(32)
        self.fullscreen_button.setMinimumWidth(92)
        self.fullscreen_button.clicked.connect(self.toggle_fullscreen)
        self.exit_button = QPushButton("退出控制台", row)
        self.exit_button.setObjectName("consoleExitButton")
        self.exit_button.setMinimumHeight(32)
        self.exit_button.setMinimumWidth(108)
        self.exit_button.clicked.connect(self.close_console)
        self.fullscreen_button.setEnabled(parent is not None)
        self.exit_button.setEnabled(parent is not None)
        if parent is not None:
            parent.installEventFilter(self)
            self.update_fullscreen_button()
        for widget in (title, self.status):
            layout.addWidget(widget)
        layout.addWidget(self.detail, 1)
        layout.addWidget(self.button)
        layout.addWidget(self.fullscreen_button)
        layout.addWidget(self.exit_button)
        self.addWidget(row)
        self.setStyleSheet("""
            QToolBar#voiceControlBar { background: #15232d; border: 0; border-bottom: 1px solid #385363; }
            QWidget#voiceControlRow { background: #15232d; }
            QLabel#voiceControlTitle { background: transparent; color: #f0f6fa; font-weight: 700; }
            QLabel#voiceControlStatus { background: #233f53; color: #e0f4ff; border-radius: 6px; padding: 3px 9px; }
            QLabel#voiceControlDetail { background: transparent; color: #b7cad7; }
            QPushButton#consoleExitButton { background: #382b32; color: #f2e2e7; }
        """)

        self.running = self.stopping = self.sent_exit = False
        self.starting_until = 0.0
        self.state, self.last_detail = "检查中", "正在读取车机语音状态"
        self.command_error = ""
        self.probe = QProcess(self)
        self.probe.finished.connect(self.read_status)
        self.probe.errorOccurred.connect(self.probe_error)
        self.control = QProcess(self)
        self.control.finished.connect(self.command_finished)
        self.control.errorOccurred.connect(self.control_error)
        self.refresh = QTimer(self)
        self.refresh.timeout.connect(self.refresh_status)
        self.refresh.start(650)
        self.render()
        self.refresh_status()

    def eventFilter(self, watched, event):
        if watched is self.console_window and event.type() == QEvent.WindowStateChange:
            self.update_fullscreen_button()
        return super().eventFilter(watched, event)

    def update_fullscreen_button(self):
        window = self.console_window
        self.fullscreen_button.setText("退出全屏" if window is not None and window.isFullScreen() else "全屏")

    def toggle_fullscreen(self):
        window = self.console_window
        if window is None:
            return
        if window.isFullScreen():
            window.showNormal()
        else:
            window.showFullScreen()
        self.update_fullscreen_button()

    def close_console(self):
        if self.console_window is not None:
            self.console_window.close()

    def refresh_status(self):
        if self.probe.state() == QProcess.NotRunning:
            self.probe.start("tmux", ["capture-pane", "-p", "-J", "-S", "-80", "-t", SESSION_TARGET])

    def read_status(self, code, exit_status):
        self.running = code == 0 and exit_status == QProcess.NormalExit
        output = bytes(self.probe.readAllStandardOutput()).decode("utf-8", errors="replace")
        self.probe.readAllStandardError()
        if self.running:
            self.starting_until = 0.0
            self.state, self.last_detail = read_voice_status(output)
            if (self.stopping and not self.sent_exit and self.state == "待唤醒"
                    and self.control.state() == QProcess.NotRunning):
                self.sent_exit = True
                self.control.start("tmux", ["send-keys", "-t", SESSION_TARGET, "q", "Enter"])
        elif monotonic() >= self.starting_until:
            if self.starting_until:
                self.command_error = "语音进程启动后退出"
                self.starting_until = 0.0
            self.stopping = self.sent_exit = False
            self.state, self.last_detail = "未启动", ""
        self.render()

    def probe_error(self, error):
        if error == QProcess.FailedToStart:
            self.refresh.stop()
            self.state, self.last_detail = "不可用", "车机缺少 tmux"
            self.render()

    def toggle_voice(self):
        if self.control.state() != QProcess.NotRunning:
            return
        self.command_error = ""
        if self.running:
            self.stopping = True
            self.sent_exit = False
            # Interrupt via the existing console so active Nav2 goals are cancelled there.
            self.control.start("tmux", ["send-keys", "-t", SESSION_TARGET, "C-c"])
        elif VOICE_ENTRY.is_file():
            self.starting_until = monotonic() + 4
            self.state, self.last_detail = "启动中", "正在初始化六麦"
            # Detach the tmux server from the GUI service's lifetime.
            self.control.start("systemd-run", [
                "--user", "--scope", "--quiet", "tmux", "new-session", "-d", "-s", SESSION, str(VOICE_ENTRY),
            ])
        else:
            self.command_error = "车机找不到语音启动程序"
        self.render()

    def command_finished(self, code, exit_status):
        self.control.readAllStandardOutput()
        if code != 0 or exit_status != QProcess.NormalExit:
            self.command_error = bytes(self.control.readAllStandardError()).decode("utf-8", errors="replace").strip()
            self.command_error = self.command_error or "车机语音会话操作失败"
            self.stopping = self.sent_exit = False
            self.starting_until = 0.0
        else:
            self.control.readAllStandardError()
        self.refresh_status()
        self.render()

    def control_error(self, error):
        if error == QProcess.FailedToStart:
            self.command_error = "车机无法启动语音会话操作"
            self.stopping = self.sent_exit = False
            self.starting_until = 0.0
            self.render()

    def render(self):
        state = "正在结束" if self.stopping else self.state
        detail = self.command_error or self.last_detail
        self.status.setText(state)
        self.detail.setText(detail[:260])
        self.detail.setToolTip(detail[:800])
        self.button.setText("结束语音" if self.running else "启动语音")
        self.button.setEnabled(
            self.state not in {"检查中", "不可用"} and not self.stopping and not self.starting_until
            and self.control.state() == QProcess.NotRunning
        )
