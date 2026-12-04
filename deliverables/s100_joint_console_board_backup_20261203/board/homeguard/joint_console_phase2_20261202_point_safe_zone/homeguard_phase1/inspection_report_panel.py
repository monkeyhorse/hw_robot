"""Interactive mission report for the touchscreen and its browser mirror."""

from datetime import datetime

from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QIcon, QPixmap
from PyQt5.QtWidgets import (QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
                             QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QSplitter,
                             QVBoxLayout, QWidget)

from .inspection_points import STATE_LABELS, TARGET_LABELS
from .inspection_report_data import (RISK_ORDER, STATUS, TIMELINE, evidence_file, history,
                                     load_report, revision, xy)
from .inspection_report_map import COLORS, ReportMap


STYLE = """
QWidget#inspectionReport { background: #eef3f8; color: #182b43; }
QFrame[reportCard="true"] { background: #ffffff; border: 1px solid #cfdae6; border-radius: 6px; }
QLabel { color: #182b43; background: transparent; }
QLabel[muted="true"] { color: #475b74; }
QListWidget, QComboBox { background: #ffffff; color: #182b43; border: 1px solid #c7d4e3; }
QListWidget::item { padding: 4px 6px; }
QListWidget::item:selected { color: #102d4c; background: #cde2f7; }
QPushButton { color: #193754; padding: 4px 8px; background: #edf4fb; border: 1px solid #b6cbe0; border-radius: 4px; }
QPushButton:disabled { color: #64758b; background: #eff2f5; }
"""


def text_label(text="", *, size=None, bold=False, muted=False):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setProperty("muted", muted)
    font = label.font()
    if size:
        font.setPixelSize(size)
    if bold:
        font.setBold(True)
    label.setFont(font)
    return label


def card():
    frame = QFrame()
    frame.setProperty("reportCard", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(9, 6, 9, 6)
    layout.setSpacing(4)
    return frame, layout


def task_time(path):
    try:
        return datetime.strptime(path.name[:15], "%Y%m%d-%H%M%S").strftime("%m-%d  %H:%M:%S")
    except ValueError:
        return path.name


class EvidencePicture(QPushButton):
    def __init__(self, title):
        super().__init__(title)
        self.title = title
        self.image = QPixmap()
        self.setAccessibleName(title)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumHeight(55)
        self.clicked.connect(self.enlarge)

    def set_image(self, path):
        self.image = QPixmap(str(path)) if path else QPixmap()
        self.setEnabled(not self.image.isNull())
        self.fit()

    def fit(self):
        if self.image.isNull():
            self.setIcon(QIcon())
            self.setText(f"{self.title}暂无")
        else:
            self.setText("")
            self.setIcon(QIcon(self.image))
            self.setIconSize(QSize(max(1, self.width() - 12), max(1, self.height() - 10)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def enlarge(self):
        dialog = QDialog(self)
        dialog.setStyleSheet(self.window().styleSheet())
        dialog.setWindowTitle(self.title)
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea(dialog)
        image = QLabel()
        image.setPixmap(self.image)
        scroll.setWidget(image)
        scroll.setAlignment(Qt.AlignCenter)
        layout.addWidget(scroll)
        close = QPushButton("关闭图片", dialog)
        close.clicked.connect(dialog.reject)
        layout.addWidget(close, alignment=Qt.AlignRight)
        screen = self.screen().availableGeometry()
        dialog.resize(min(screen.width() - 50, self.image.width() + 36),
                      min(screen.height() - 70, self.image.height() + 72))
        dialog.exec_()


class InspectionReportPanel(QWidget):
    def __init__(self, missions, map_path, is_running, open_html, *, gas_text=None):
        super().__init__()
        self.missions, self.is_running, self.open_html = missions, is_running, open_html
        self.gas_text = gas_text
        self.report, self.report_revision = None, None
        self.directories = []
        self.setObjectName("inspectionReport")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 7, 9, 7)
        layout.setSpacing(6)

        heading = QHBoxLayout()
        heading.addWidget(text_label("巡检报告", size=22, bold=True), 1)
        self.history = QComboBox()
        self.history.setAccessibleName("选择历史巡检任务")
        self.history.setMinimumWidth(150)
        heading.addWidget(self.history)
        if self.gas_text is not None:
            gas = QPushButton("实时气体")
            gas.clicked.connect(self.show_gas)
            heading.addWidget(gas)
        self.html = QPushButton("原始报告")
        self.html.clicked.connect(self.show_html)
        heading.addWidget(self.html)
        layout.addLayout(heading)

        metrics = QHBoxLayout()
        self.values = {}
        for key, title, color in (("job", "任务状态", "#193d62"), ("coverage", "已检查点位", "#193d62"),
                                  ("ABNORMAL", "异常", COLORS["ABNORMAL"]),
                                  ("INDETERMINATE", "待复核", COLORS["INDETERMINATE"]),
                                  ("NOT_CHECKED", "未检查项", COLORS["NOT_CHECKED"]),
                                  ("return", "返位结果", "#193d62")):
            frame, column = card()
            column.addWidget(text_label(title, size=13, muted=True))
            label = self.values[key] = text_label("—", size=19, bold=True)
            label.setStyleSheet(f"color: {color}")
            column.addWidget(label)
            metrics.addWidget(frame, 1)
        layout.addLayout(metrics)
        self.note = text_label(muted=True)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)

        main = QSplitter(Qt.Horizontal)
        map_frame, map_layout = card()
        map_layout.addWidget(text_label("巡检地图", size=16, bold=True))
        legend = QHBoxLayout()
        for status in ("NORMAL", "ABNORMAL", "INDETERMINATE", "NOT_CHECKED"):
            label = text_label("● " + STATUS[status], size=12)
            label.setStyleSheet(f"color: {COLORS[status]}")
            legend.addWidget(label)
        map_layout.addLayout(legend)
        self.map = ReportMap(map_path)
        self.map.selected.connect(self.select_station)
        map_layout.addWidget(self.map, 1)
        main.addWidget(map_frame)

        detail, detail_layout = card()
        evidence_heading = QHBoxLayout()
        evidence_heading.addWidget(text_label("检查证据", size=16, bold=True), 1)
        self.filter = QComboBox()
        for key, label in (("all", "全部检查"), ("ABNORMAL", "异常"), ("INDETERMINATE", "待复核"),
                           ("NOT_CHECKED", "未检查"), ("NORMAL", "正常"), ("route", "途中观察")):
            self.filter.addItem(label, key)
        self.filter.currentIndexChanged.connect(self.fill_checks)
        evidence_heading.addWidget(self.filter)
        detail_layout.addLayout(evidence_heading)
        self.checks = QListWidget()
        self.checks.setMinimumHeight(42)
        self.checks.setMaximumHeight(67)
        self.checks.currentRowChanged.connect(self.show_check)
        detail_layout.addWidget(self.checks)
        self.verdict, self.reason = text_label(bold=True), text_label(size=13, muted=True)
        self.reason.setWordWrap(True)
        detail_layout.addWidget(self.verdict)
        detail_layout.addWidget(self.reason)
        images = QHBoxLayout()
        self.pictures = {}
        for key, title in (("original", "现场原图"), ("marked", "检测框图")):
            panel = QVBoxLayout()
            panel.addWidget(text_label(title, size=12, muted=True))
            image = self.pictures[key] = EvidencePicture(title)
            panel.addWidget(image, 1)
            images.addLayout(panel, 1)
        detail_layout.addLayout(images, 1)
        main.addWidget(detail)
        main.setStretchFactor(0, 4)
        main.setStretchFactor(1, 6)
        main.setChildrenCollapsible(False)

        lower, lower_layout = card()
        lower_layout.addWidget(text_label("任务时间轴", size=16, bold=True))
        self.timeline = QListWidget()
        self.timeline.setMinimumHeight(40)
        self.timeline.itemClicked.connect(self.select_event)
        lower_layout.addWidget(self.timeline)
        vertical = QSplitter(Qt.Vertical)
        vertical.setChildrenCollapsible(False)
        vertical.addWidget(main)
        vertical.addWidget(lower)
        vertical.setSizes([320, 100])
        layout.addWidget(vertical, 1)

        self.history.currentIndexChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.timer.setInterval(900)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def show_gas(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("实时气体监测")
        dialog.setStyleSheet("QDialog { background: #ffffff; }")
        layout = QVBoxLayout(dialog)
        readings = text_label(size=16)
        readings.setWordWrap(True)
        layout.addWidget(readings)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignRight)

        def refresh_readings():
            text = self.gas_text()
            if readings.text() != text:
                readings.setText(text)

        timer = QTimer(dialog)
        timer.timeout.connect(refresh_readings)
        refresh_readings()
        timer.start(250)
        dialog.resize(450, dialog.sizeHint().height())
        dialog.exec_()
        timer.stop()
        dialog.deleteLater()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        directories = history(self.missions)
        if directories != self.directories or not self.history.count():
            previous = self.history.currentData()
            self.directories = directories
            self.history.blockSignals(True)
            self.history.clear()
            self.history.addItem("最近一次任务", None)
            for path in directories:
                self.history.addItem(task_time(path), path)
            self.history.setCurrentIndex(max(0, self.history.findData(previous)))
            self.history.blockSignals(False)
        path = self.history.currentData() or (directories[0] if directories else None)
        running = bool(path and path == directories[0] and self.is_running())
        key = (path, revision(path) if path else (), running)
        if key == self.report_revision:
            return
        same_task = self.report is not None and self.report.directory == path
        selected = self.selected_key() if same_task else None
        self.report_revision = key
        self.report = load_report(path, running) if path else None
        self.map.set_report(self.report)
        self.render_metrics()
        self.fill_checks(selected=selected)
        self.fill_timeline()

    def render_metrics(self):
        report = self.report
        for label in self.values.values():
            label.setText("—")
        self.html.setEnabled(bool(report and (report.directory / "report.html").is_file()))
        if not report:
            self.note.setText("暂无巡检报告。任务开始后会在这里显示进度。")
            return
        checks = report.checks
        by_station = {row["number"]: [] for row in report.stations}
        for check in checks:
            by_station.setdefault(check.get("station", 1), []).append(check.get("status"))
        observed = {"NORMAL", "ABNORMAL", "INDETERMINATE"}
        inspected = sum(bool(by_station[row["number"]]) and all(status in observed for status in by_station[row["number"]])
                        for row in report.stations)
        coverage = f"{inspected} / {len(report.stations)}" if report.stations else "—"
        self.values["job"].setText(STATUS.get(report.status, report.status))
        self.values["return"].setText("返位失败" if report.return_status == "FAILED"
                                      else STATUS.get(report.return_status, report.return_status))
        self.values["coverage"].setText(coverage)
        for key in ("ABNORMAL", "INDETERMINATE", "NOT_CHECKED"):
            self.values[key].setText(str(sum(check.get("status") == key for check in checks)))
        note = f"任务 {task_time(report.directory)}  ·  {report.directory.name[16:]}"
        if report.summary.get("test", report.mission.get("test")):
            note += " · 隔离测试"
        if report.summary.get("reason"):
            note += " · " + report.summary["reason"]
        self.note.setText(note)

    def selected_key(self):
        item = self.checks.currentItem()
        return self.record_key(item.data(Qt.UserRole)) if item is not None else None

    @staticmethod
    def record_key(record):
        return ("route", record.get("event_id")) if record.get("event") in ("route_face_observed", "route_pose_observed") else ("check", record.get("number"))

    def fill_checks(self, _index=None, *, selected=None):
        report = self.report
        mode = self.filter.currentData()
        records = []
        if report and mode == "route":
            records = report.encounters
        elif report:
            records = sorted((check for check in report.checks if mode == "all" or check.get("status") == mode),
                             key=lambda check: (RISK_ORDER.get(check.get("status"), 4), check["number"]))
        self.checks.blockSignals(True)
        self.checks.clear()
        active = 0
        for index, record in enumerate(records):
            kind = TARGET_LABELS.get(record.get("kind"), "检查项")
            status = record.get("status", "NOT_CHECKED")
            area = self.area(record) if mode == "route" else self.station_label(record.get("station", 1))
            item = QListWidgetItem(f"{STATUS.get(status, status)}   ·   {area}   ·   {kind}")
            item.setForeground(QColor(COLORS.get(status, "#182b43")))
            item.setData(Qt.UserRole, record)
            self.checks.addItem(item)
            if self.record_key(record) == selected:
                active = index
        self.checks.setCurrentRow(active if records else -1)
        self.checks.blockSignals(False)
        self.show_check(self.checks.currentRow())

    def station_label(self, number):
        station = next((row for row in self.report.stations if row["number"] == number), {})
        return f"{number:02d}  {station.get('name', '巡检点')}"

    def area(self, record):
        if record.get("station") is not None:
            return self.station_label(record["station"])
        leg = str(record.get("leg", ""))
        if leg == "parking" or leg.startswith("return"):
            return "返程"
        if leg.startswith("observation_") and leg[12:].isdigit():
            return self.station_label(int(leg[12:]))
        return "去程" if leg == "observation" else ""

    def show_check(self, row):
        item = self.checks.item(row) if row >= 0 else None
        record = item.data(Qt.UserRole) if item else {}
        expected = STATE_LABELS.get(record.get("expected"), "—")
        observed = STATE_LABELS.get(record.get("observed"), "无法确认")
        if record:
            self.verdict.setText(f"预期 {expected}   →   实测 {observed}" if record.get("status") != "NOT_CHECKED"
                                 else f"预期 {expected}   ·   尚未采集")
        else:
            self.verdict.setText("暂无匹配的检查记录")
        details = [record.get("observation_reason")]
        if record.get("sample_count"):
            details.append(f"采样 {record['sample_count']} 帧")
        hits = [hit.get("confidence") for hit in record.get("detections", [])
                if type(hit.get("confidence")) in (float, int)]
        if hits and record.get("kind") != "face":
            details.append(f"检测框最高置信度 {max(hits):.0%}")
        if (pose := xy(record.get("pose"))) is not None:
            details.append(f"采集位置 {pose[0]:.2f}, {pose[1]:.2f} m")
        self.reason.setText(" · ".join(part for part in details if part))
        self.reason.setVisible(bool(self.reason.text()))
        self.map.focus = record.get("station", 1) if record and self.record_key(record)[0] == "check" else None
        self.map.update()
        for key, picture in self.pictures.items():
            path = evidence_file(self.report.directory, record.get("evidence", {}).get(key)) if record else None
            picture.set_image(path)

    def select_station(self, station):
        if self.report:
            candidates = [record for record in self.report.checks if record.get("station", 1) == station]
            if candidates:
                record = min(candidates, key=lambda check: RISK_ORDER.get(check.get("status"), 4))
                self.select_check(record)

    def select_check(self, record):
        key = self.record_key(record)
        index = self.filter.findData("route" if key[0] == "route" else "all")
        self.filter.blockSignals(True)
        self.filter.setCurrentIndex(index)
        self.filter.blockSignals(False)
        self.fill_checks(selected=key)

    def fill_timeline(self):
        self.timeline.clear()
        if not self.report:
            return
        for record in reversed(self.report.events):
            event = record.get("event")
            if event not in TIMELINE:
                continue
            time = str(record.get("time", ""))[11:19]
            segments = [time, TIMELINE[event], self.area(record)]
            if event == "inspection_recorded":
                segments.append(STATUS.get(record.get("status"), ""))
            item = QListWidgetItem("  ·  ".join(part for part in segments if part))
            item.setData(Qt.UserRole, record)
            self.timeline.addItem(item)

    def select_event(self, item):
        record = item.data(Qt.UserRole)
        if record.get("event") in ("inspection_started", "inspection_recorded", "route_face_observed", "route_pose_observed"):
            self.select_check(record)
        elif record.get("station") is not None:
            self.select_station(record["station"])

    def show_html(self):
        if self.report:
            self.open_html(self.report.directory / "report.html")
