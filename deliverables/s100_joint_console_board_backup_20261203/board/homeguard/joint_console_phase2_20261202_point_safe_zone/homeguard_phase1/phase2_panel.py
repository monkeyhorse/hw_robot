"""Edit inspection points and run a supervised inspection queue."""

import json
import math
import os
from html import escape
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep

from PyQt5.QtCore import QSignalBlocker, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import (QAbstractSlider, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                             QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                             QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from .patrol_plans import PlanStore, next_name, resolve_queue
from .inflation_panel import InflationPanel
from .inspection_points import (EXPECTED_STATES, STATE_LABELS, TARGET_LABELS, PointStore,
                                available_models, live_map_id, new_check, point_label, recorded_pose,
                                validate_checks, validate_waypoints)
from .inspection_vision import face_result_text
from .mission_outcome import MISSION_STATUS, legacy_cancel_terminal, read_mission_events, terminal_message, terminal_state
from .phase2_mission import (MISSIONS, RETURN_PROFILES, configured_parking_pose,
                             return_profile_text, run_mission)
from .waypoint_guard import check_new_waypoint, check_patrol_routes
from .pose_region_panel import PointSafetyDialog
from .motion_interlock import BUSY_MESSAGE, release_motion, try_claim_motion
from .site_mapping import in_progress
from .speed_panel import SpeedPanel, controller_speeds
from .teaching_preview import TeachingPreview


CHECK_STATUS = {"NORMAL": "正常", "ABNORMAL": "异常", "INDETERMINATE": "无法确认", "NOT_CHECKED": "未检查"}
CANCEL_PENDING = "已请求取消，等待导航终态和车轮停稳确认"


def check_result_text(check):
    item = TARGET_LABELS.get(check.get("kind"), "巡检对象")
    observed = STATE_LABELS.get(check.get("observed"), "无法确认")
    status = CHECK_STATUS.get(check.get("status"), "待检测")
    reason = check.get("observation_reason")
    faces = face_result_text(check.get("detections", ())) if check.get("kind") == "face" else ""
    return " · ".join(part for part in (item, observed, status, reason, faces) if part)


class Phase2Panel(QWidget):
    update_event = pyqtSignal(object)
    completed = pyqtSignal(object, object, object)
    activity_changed = pyqtSignal()

    def __init__(self, window, tabs, point_store=None):
        super().__init__()
        self.window = window
        self.tabs = tabs
        self.worker = None
        self.cancelled = Event()
        self.last_terminal = None
        self.report = None
        self.report_dialog = None
        self.point_store = point_store if point_store is not None else PointStore()
        self.loaded_point = None
        self.plan_store = PlanStore(self.point_store.path)
        self.plans = {}
        self.editing_plan = None
        self.points_map_id = None
        self.queue_points = []
        self.waypoints = []
        self.armed = os.environ.get("HOMEGUARD_PHASE2_MOTION") == "1"
        self.banner = QLabel("等待现场确认点位" if not self.armed else "现场受监督巡检")
        self.banner.setTextFormat(Qt.PlainText)
        self.banner.setWordWrap(True)
        explanation = QLabel("遥控到能看到目标的位置并停车。先选对象，在左侧看画面并调参。")
        explanation.setWordWrap(True)
        self.pose_fields = [QLineEdit() for _ in range(3)]
        self.add_kind = QComboBox()
        for kind, label in TARGET_LABELS.items():
            self.add_kind.addItem(label, kind)
        self.add_kind.setAccessibleName("要预览的巡检对象")
        self.add_kind.currentIndexChanged.connect(self.preview_kind)
        self.preview_hint = QLabel()
        self.preview_hint.setWordWrap(True)
        self.add_check_button = QPushButton("添加对象")
        self.add_check_button.clicked.connect(self.add_check)
        self.remove_check_button = QPushButton("移除所选")
        self.remove_check_button.clicked.connect(self.remove_check)
        self.check_list = QListWidget()
        self.check_list.setAccessibleName("点位巡检对象")
        self.check_list.setFixedHeight(104)
        self.check_list.currentRowChanged.connect(self.select_check)
        self.expected = QComboBox()
        self.expected.currentIndexChanged.connect(self.change_expected)
        self.point_picker = QComboBox()
        self.point_picker.activated.connect(self.select_saved_point)
        self.new_point_button = QPushButton("新建待巡检点")
        self.new_point_button.clicked.connect(self.new_pending_point)
        self.record_button = QPushButton("录入巡检点")
        self.record_button.clicked.connect(self.record_point)
        self.delete_button = QPushButton("删除巡检点")
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self.delete_point)
        self.update_button = QPushButton("保存对象设置")
        self.update_button.clicked.connect(self.update_point)
        self.update_button.setEnabled(False)
        self.safe_zone_button = QPushButton("绘制安全区")
        self.safe_zone_button.clicked.connect(self.edit_safe_zone)
        points = QHBoxLayout()
        points.addWidget(self.point_picker, 1)
        self.alias_button = QPushButton("编辑别名")
        self.alias_button.clicked.connect(self.edit_alias)
        points.addWidget(self.alias_button)
        points.addWidget(self.new_point_button)
        point_actions = QHBoxLayout()
        point_actions.addWidget(self.record_button)
        point_actions.addWidget(self.delete_button)
        self.enqueue_button = QPushButton("加入巡检队列")
        self.enqueue_button.clicked.connect(self.enqueue_point)
        point_actions.addWidget(self.enqueue_button)
        self.queue_picker = QComboBox()
        self.queue_picker.setAccessibleName("当前地图可加入的巡检点")
        self.queue_add = QPushButton("加入队列")
        self.queue_add.clicked.connect(self.enqueue_available_point)
        self.queue_picker.currentIndexChanged.connect(self.update_queue_buttons)
        queue_add_row = QHBoxLayout()
        queue_add_row.addWidget(QLabel("可加入巡检点"))
        queue_add_row.addWidget(self.queue_picker, 1)
        queue_add_row.addWidget(self.queue_add)
        self.queue_list = QListWidget()
        self.queue_list.setAccessibleName("按执行顺序排列的巡检点")
        self.queue_list.setFixedHeight(132)
        self.queue_list.currentRowChanged.connect(self.update_queue_buttons)
        self.queue_up = QPushButton("上移")
        self.queue_down = QPushButton("下移")
        self.queue_remove = QPushButton("移出队列")
        self.queue_up.clicked.connect(lambda: self.move_queued_point(-1))
        self.queue_down.clicked.connect(lambda: self.move_queued_point(1))
        self.queue_remove.clicked.connect(self.remove_queued_point)
        queue_actions = QHBoxLayout()
        for button in (self.queue_up, self.queue_down, self.queue_remove):
            queue_actions.addWidget(button)
        self.queue_controls = QWidget()
        queue_layout = QVBoxLayout(self.queue_controls)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.addLayout(queue_add_row)
        queue_layout.addWidget(QLabel("巡检队列 · 按从上到下的顺序执行"))
        queue_layout.addWidget(self.queue_list)
        queue_layout.addLayout(queue_actions)
        plan_row = QHBoxLayout()
        self.plan_picker = QComboBox()
        self.plan_picker.setAccessibleName("当前地图的巡检方案")
        self.plan_load = QPushButton("载入方案")
        self.plan_save = QPushButton("保存新方案…")
        self.plan_update = QPushButton("更新方案")
        self.plan_update.clicked.connect(self.update_plan)
        self.plan_status = QLabel()
        self.plan_status.setTextFormat(Qt.PlainText)
        self.plan_status.setWordWrap(True)
        self.plan_load.clicked.connect(self.load_plan)
        self.plan_save.clicked.connect(self.prompt_save_plan)
        for widget in (self.plan_picker, self.plan_load, self.plan_save):
            plan_row.addWidget(widget, int(widget is self.plan_picker))
        queue_layout.addLayout(plan_row)
        plan_edits = QHBoxLayout()
        plan_edits.addWidget(self.plan_status, 1)
        plan_edits.addWidget(self.plan_update)
        queue_layout.addLayout(plan_edits)
        self.queue_controls.hide()
        edit_checks = QHBoxLayout()
        edit_checks.addWidget(self.add_kind, 1)
        edit_checks.addWidget(self.add_check_button)
        edit_checks.addWidget(self.remove_check_button)
        form = QFormLayout()
        for label, field in zip(("观察点 X 米", "观察点 Y 米", "朝向 yaw 弧度"), self.pose_fields):
            form.addRow(label, field)
        self.route_list = QListWidget()
        self.route_list.setAccessibleName("按到达顺序排列的路线航点")
        self.route_list.setFixedHeight(79)
        self.route_list.currentRowChanged.connect(self.update_route_buttons)
        self.add_waypoint = QPushButton("添加当前位姿")
        self.up_waypoint = QPushButton("上移")
        self.down_waypoint = QPushButton("下移")
        self.remove_waypoint = QPushButton("移除航点")
        self.add_waypoint.clicked.connect(self.record_waypoint)
        self.up_waypoint.clicked.connect(lambda: self.move_waypoint(-1))
        self.down_waypoint.clicked.connect(lambda: self.move_waypoint(1))
        self.remove_waypoint.clicked.connect(self.delete_waypoint)
        route_actions = QHBoxLayout()
        for button in (self.add_waypoint, self.up_waypoint, self.down_waypoint, self.remove_waypoint):
            route_actions.addWidget(button)
        expectations = QFormLayout()
        expectations.addRow("所选对象期望状态", self.expected)
        self.mode_choice = QComboBox()
        self.mode_choice.setAccessibleName("巡检模式")
        self.mode_choice.addItem("单点巡检", "single")
        self.mode_choice.addItem("多点巡检", "multi")
        self.mode_choice.setToolTip("单点执行当前巡检点；多点按巡检队列执行。切换模式会保留队列。")
        self.route_faces = QCheckBox("途中检测人脸")
        self.route_faces.setChecked(False)
        self.route_faces.setToolTip("第一张合格新帧即可确认登记身份。")
        self.route_pose = QCheckBox("途中检测姿态")
        self.route_pose.setChecked(False)
        self.route_pose.toggled.connect(self.update_route_camera_controls)
        self.route_resolution = QComboBox()
        self.route_resolution.setAccessibleName("途中人脸分辨率")
        self.route_resolution.addItem("1280×960 全幅 · 优先细节", "1280x960")
        self.route_resolution.addItem("640×480 原生 · 优先刷新", "640x480")
        self.scale_from_hd = QCheckBox("用高清原帧缩放，避免到点切档")
        self.scale_from_hd.setChecked(True)
        self.scale_from_hd.setToolTip("到点时，640×480 检查由高清缩放，1280×720 检查取中央区域。")
        self.route_faces.toggled.connect(self.update_route_camera_controls)
        self.route_resolution.currentIndexChanged.connect(self.update_route_camera_controls)
        self.return_choice = QComboBox()
        self.return_choice.setAccessibleName("返程路线")
        for profile, label in RETURN_PROFILES.items():
            self.return_choice.addItem(label, profile)
        self.return_choice.setCurrentIndex(self.return_choice.findData("direct"))
        self.return_hint = QLabel("逐段重新规划。没有中间途径点时，直接回停车位。")
        self.return_hint.setWordWrap(True)
        return_row = QHBoxLayout()
        return_row.addWidget(QLabel("巡检模式"))
        return_row.addWidget(self.mode_choice)
        return_row.addWidget(QLabel("返程路线"))
        return_row.addWidget(self.return_choice, 1)
        self.confirm = QCheckBox("现场已确认点位与往返净空，并可监督停车")
        self.start_button = QPushButton("开始巡检")
        self.cancel_button = QPushButton("取消")
        self.open_button = QPushButton("打开最近报告")
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self.open_button.setEnabled(False)
        self.confirm.toggled.connect(self.update_start_button)
        self.mode_choice.currentIndexChanged.connect(self.change_inspection_mode)
        self.return_choice.currentIndexChanged.connect(self.change_return_profile)
        self.start_button.clicked.connect(self.start)
        self.cancel_button.clicked.connect(self.cancel)
        self.open_button.clicked.connect(self.open_report)
        actions = QHBoxLayout()
        for button in (self.start_button, self.cancel_button, self.open_button):
            actions.addWidget(button)
        self.events = QPlainTextEdit()
        self.events.setReadOnly(True)
        self.events.setFixedHeight(96)
        self.events.setPlaceholderText("导航、停稳、检测和返位事件")
        form_widget = QWidget()
        layout = QVBoxLayout(form_widget)
        layout.setContentsMargins(5, 0, 0, 0)
        layout.addWidget(self.banner)
        layout.addWidget(explanation)
        layout.addLayout(points)
        layout.addLayout(point_actions)
        layout.addWidget(self.queue_controls)
        layout.addLayout(form)
        layout.addWidget(QLabel("去程路线航点 · 按到达顺序"))
        layout.addWidget(self.route_list)
        layout.addLayout(route_actions)
        layout.addWidget(QLabel("巡检对象"))
        layout.addWidget(self.check_list)
        layout.addLayout(edit_checks)
        layout.addWidget(self.preview_hint)
        layout.addLayout(expectations)
        layout.addWidget(self.safe_zone_button)
        layout.addWidget(self.update_button)
        controls = QScrollArea()
        controls.setWidgetResizable(True)
        controls.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        controls.setWidget(form_widget)
        self.controls_scrollbar = controls.verticalScrollBar()
        self.add_touch_scroll_controls(controls)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(controls, 1)
        right_layout.addLayout(return_row)
        right_layout.addWidget(self.return_hint)
        right_layout.addWidget(self.route_faces)
        right_layout.addWidget(self.route_pose)
        right_layout.addWidget(self.route_resolution)
        right_layout.addWidget(self.scale_from_hd)
        self.return_hint.setVisible(self.return_choice.currentData() == "waypoints")
        self.speed_controls = SpeedPanel(self.armed)
        self.speed_controls.updating_changed.connect(self.update_start_button)
        right_layout.addWidget(self.speed_controls)
        right_layout.addWidget(InflationPanel(window.navigation.reader, self.armed))
        right_layout.addWidget(self.confirm)
        right_layout.addLayout(actions)
        right_layout.addWidget(self.events)
        self.preview = TeachingPreview(window.pipeline, window.navigation.reader, window.resolution)
        self.preview.check_changed.connect(self.update_check)
        self.add_kind.activated.connect(self.preview.enable_teaching)
        self.check_list.itemClicked.connect(self.preview.enable_teaching)
        self.point_picker.activated.connect(self.preview.enable_teaching)
        panes = QSplitter(Qt.Horizontal)
        panes.addWidget(self.preview)
        panes.addWidget(right)
        panes.setChildrenCollapsible(False)
        panes.setStretchFactor(0, 6)
        panes.setStretchFactor(1, 5)
        panes.setSizes([560, 460])
        body = QVBoxLayout(self)
        body.addWidget(panes)
        self.update_event.connect(self.show_event)
        self.completed.connect(self.finish)
        self.reload_points()
        self.load_latest_report()
        self.show_pending(reset=True)
        self.points_timer = QTimer(self)
        self.points_timer.setInterval(500)
        self.points_timer.timeout.connect(self.refresh_points)

    def add_touch_scroll_controls(self, controls):
        bar = controls.verticalScrollBar()
        bar.setStyleSheet("""
            QScrollBar:vertical { width: 46px; margin: 0; background: #15262e; }
            QScrollBar::handle:vertical { margin: 3px; min-height: 56px;
                                         border-radius: 8px; background: #64959b; }
            QScrollBar::handle:vertical:pressed { background: #8eddca; }
            QScrollBar::sub-line:vertical, QScrollBar::add-line:vertical { height: 0; }
            QScrollBar::sub-page:vertical, QScrollBar::add-page:vertical { background: transparent; }
        """)
        up, down = QPushButton("▲"), QPushButton("▼")
        for button, side, label, action in (
            (up, Qt.AlignTop, "向上翻页", QAbstractSlider.SliderPageStepSub),
            (down, Qt.AlignBottom, "向下翻页", QAbstractSlider.SliderPageStepAdd),
        ):
            button.setFixedSize(46, 50)
            button.setStyleSheet("font-size: 22px; padding: 0;")
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setAutoRepeat(True)
            button.setAutoRepeatDelay(400)
            button.setAutoRepeatInterval(180)
            button.clicked.connect(lambda _checked=False, value=action: bar.triggerAction(value))
            controls.addScrollBarWidget(button, side)

        def refresh_buttons():
            up.setEnabled(bar.value() > bar.minimum())
            down.setEnabled(bar.value() < bar.maximum())

        bar.valueChanged.connect(refresh_buttons)
        bar.rangeChanged.connect(refresh_buttons)
        refresh_buttons()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_points()
        self.points_timer.start()

    def hideEvent(self, event):
        self.points_timer.stop()
        super().hideEvent(event)

    def check_text(self, check):
        kind = check["kind"]
        model = available_models(kind)[check["model"]]
        size = check["resolution"].replace("x", "×")
        return f"{TARGET_LABELS[kind]} · {STATE_LABELS[check['expected']]} · {size} · {check['confidence']}% · {model}"

    def refresh_checks(self, index):
        with QSignalBlocker(self.check_list):
            self.check_list.clear()
            self.check_list.addItems([self.check_text(check) for check in self.checks])
            self.check_list.setCurrentRow(index)
        self.select_check(index)

    def select_check(self, index):
        if index >= 0:
            with QSignalBlocker(self.add_kind):
                self.add_kind.setCurrentIndex(self.add_kind.findData(self.checks[index]["kind"]))
        check = self.current_check()
        with QSignalBlocker(self.expected):
            self.expected.clear()
            for state in EXPECTED_STATES[check["kind"]]:
                self.expected.addItem(STATE_LABELS[state], state)
            self.expected.setCurrentIndex(self.expected.findData(check["expected"]))
        self.preview.configure(check)
        self.update_check_buttons()

    def preview_kind(self):
        kind = self.add_kind.currentData()
        index = next((i for i, check in enumerate(self.checks) if check["kind"] == kind), -1)
        with QSignalBlocker(self.check_list):
            self.check_list.setCurrentRow(index)
            if index < 0:
                self.check_list.clearSelection()
        self.select_check(index)

    def current_check(self):
        index = self.check_list.currentRow()
        return self.checks[index] if index >= 0 else self.drafts[self.add_kind.currentData()]

    def add_check(self):
        kind = self.add_kind.currentData()
        if any(check["kind"] == kind for check in self.checks):
            self.banner.setText(f"已添加「{TARGET_LABELS[kind]}」，请在列表中选择后调整")
            return
        self.checks.append(dict(self.drafts[kind]))
        self.refresh_checks(len(self.checks) - 1)

    def remove_check(self):
        index = self.check_list.currentRow()
        if index >= 0:
            removed = self.checks.pop(index)
            self.drafts[removed["kind"]] = removed
            self.refresh_checks(min(index, len(self.checks) - 1))

    def change_expected(self):
        check = self.current_check()
        check["expected"] = self.expected.currentData()
        index = self.check_list.currentRow()
        if index >= 0:
            self.check_list.item(index).setText(self.check_text(check))
        self.update_check_buttons()

    def edit_safe_zone(self):
        current = self.current_check()
        if self.worker is not None or current["kind"] != "pose":
            return
        dialog = PointSafetyDialog(self.window.pipeline, self.window.navigation.reader,
                                   current["resolution"], current.get("pose_safe_zone"), self)
        if dialog.exec_() != QDialog.Accepted:
            return
        if dialog.zone is None:
            current.pop("pose_safe_zone", None)
        else:
            current["pose_safe_zone"] = dialog.zone
        index = self.check_list.currentRow()
        if index >= 0:
            self.check_list.item(index).setText(self.check_text(current))
        self.update_check_buttons()

    def update_check(self, check):
        current = self.current_check()
        if current["resolution"] != check["resolution"] and current.pop("pose_safe_zone", None) is not None:
            self.banner.setText("姿态分辨率已变更，请重新绘制该点的安全区")
        current.update(model=check["model"], resolution=check["resolution"], confidence=check["confidence"])
        index = self.check_list.currentRow()
        if index >= 0:
            self.check_list.item(index).setText(self.check_text(current))
        self.update_check_buttons()

    def update_check_buttons(self):
        idle = self.worker is None
        selected = self.check_list.currentRow() >= 0
        saved = self.loaded_point is not None
        for control in (self.check_list, self.add_kind, self.expected, self.new_point_button):
            control.setEnabled(idle)
        self.record_button.setEnabled(idle and not saved)
        self.delete_button.setEnabled(idle and saved)
        self.add_check_button.setEnabled(idle and not selected)
        self.remove_check_button.setEnabled(idle and selected)
        self.update_button.setEnabled(idle and bool(self.checks) and self.saved_settings_changed())
        current = self.current_check()
        self.safe_zone_button.setVisible(current["kind"] == "pose")
        self.safe_zone_button.setEnabled(idle)
        self.safe_zone_button.setText("编辑安全区（已绘制）" if current.get("pose_safe_zone") else "绘制安全区")
        self.update_route_buttons()
        self.update_queue_buttons()
        label = TARGET_LABELS[self.add_kind.currentData()]
        if selected:
            text = f"正在调整列表中的「{label}」。"
        elif self.checks:
            text = f"正在试调「{label}」。点「添加对象」后才会随点位保存。"
        else:
            text = f"正在试调「{label}」。可直接录入单对象点，也可先添加对象。"
        self.preview_hint.setText(text)
        self.update_start_button()

    def update_start_button(self):
        rviz = getattr(self.window, "rviz", None)
        claims_motion = rviz is not None and rviz.controls is not None and rviz.controls.claims_motion
        single_ready = bool(self.checks) and (self.loaded_point is not None or not self.waypoints)
        multi = self.mode_choice.currentData() == "multi"
        self.mode_choice.setEnabled(self.worker is None)
        self.return_choice.setEnabled(self.worker is None)
        self.update_route_camera_controls()
        self.start_button.setText("开始多点巡检" if multi else "开始单点巡检")
        idle = self.armed and not in_progress() and self.worker is None and not claims_motion
        self.speed_controls.set_available(idle)
        self.start_button.setEnabled(idle and self.confirm.isChecked() and not self.speed_controls.updating
                                     and (bool(self.queue_points) if multi else single_ready))

    def update_route_camera_controls(self, *_):
        idle = self.worker is None
        self.route_faces.setEnabled(idle)
        self.route_pose.setEnabled(idle)
        enabled = idle and (self.route_faces.isChecked() or self.route_pose.isChecked())
        self.route_resolution.setEnabled(enabled)
        self.scale_from_hd.setEnabled(enabled and self.route_resolution.currentData() == "1280x960")

    def change_inspection_mode(self):
        multi = self.mode_choice.currentData() == "multi"
        self.queue_controls.setVisible(multi)
        if multi:
            self.controls_scrollbar.setValue(self.controls_scrollbar.minimum())
        self.confirm.setChecked(False)
        self.update_start_button()

    def change_return_profile(self):
        self.return_hint.setVisible(self.return_choice.currentData() == "waypoints")
        self.confirm.setChecked(False)

    def update_queue_buttons(self):
        row = self.queue_list.currentRow()
        idle = self.worker is None
        point = self.loaded_point
        current_point = point is not None and point["map_id"] == self.points_map_id
        queued = current_point and any(point_id == point["id"] for point_id, _ in self.queue_points)
        self.enqueue_button.setEnabled(idle and current_point and not queued)
        available = self.queue_picker.currentData() is not None
        self.queue_picker.setEnabled(idle and available)
        self.queue_add.setEnabled(idle and available)
        self.queue_list.setEnabled(idle)
        self.alias_button.setEnabled(idle and current_point)
        self.plan_update.setText(f"更新「{self.editing_plan[1]}」" if self.editing_plan else "更新方案")
        self.plan_update.setEnabled(idle and bool(self.queue_points and self.editing_plan
                                    and self.editing_plan[0] == self.points_map_id))
        self.plan_save.setEnabled(idle and bool(self.points_map_id and self.queue_points))
        self.plan_load.setEnabled(idle and bool(self.plans))
        self.plan_picker.setEnabled(idle and bool(self.plans))
        self.queue_up.setEnabled(idle and row > 0)
        self.queue_down.setEnabled(idle and 0 <= row < len(self.queue_points) - 1)
        self.queue_remove.setEnabled(idle and row >= 0)

    def refresh_plans(self, preferred=None):
        selected = preferred or self.plan_picker.currentText()
        try:
            self.plans = self.plan_store.for_map(self.points_map_id)
        except (ValueError, OSError) as exc:
            self.plans = {}
            self.banner.setText(str(exc))
        self.plan_picker.clear()
        self.plan_picker.addItems(list(self.plans) or ["暂无已保存方案"])
        if selected in self.plans:
            self.plan_picker.setCurrentText(selected)
        self.update_queue_buttons()

    def check_editor_map(self, map_id):
        grid = self.window.navigation.reader.snapshot().grid
        if self.worker is not None or not map_id or grid is None or grid.map_id != map_id:
            raise ValueError("请等待巡检空闲并核对当前地图后重试")

    def save_plan(self, map_id, name, point_ids, previous, profile):
        self.check_editor_map(map_id)
        _, missing = resolve_queue(point_ids, self.point_store.load(), map_id)
        if missing:
            raise ValueError("第 " + "、".join(missing) + " 站已失效，请先调整队列")
        self.plan_store.save(map_id, name, point_ids, previous, profile)
        if self.points_map_id == map_id:
            self.refresh_plans()

    def write_queue_plan(self, map_id, name, previous):
        ids = [identifier for identifier, _ in self.queue_points]
        try:
            self.save_plan(map_id, name, ids, previous, self.return_choice.currentData())
        except (ValueError, OSError) as exc:
            self.plan_status.setText(str(exc))
            return
        self.plan_picker.setCurrentText(name)
        self.editing_plan = (map_id, name, self.plans[name])
        self.plan_status.setText(f"已保存「{name}」 · {len(ids)} 站")
        self.update_queue_buttons()

    def prompt_save_plan(self):
        map_id = self.points_map_id
        name, ok = QInputDialog.getText(self, "保存新方案", "方案名称", text=next_name(self.plans))
        if ok:
            self.write_queue_plan(map_id, name.strip(), None)

    def update_plan(self):
        if self.editing_plan:
            self.write_queue_plan(*self.editing_plan)

    def load_plan(self):
        name = self.plan_picker.currentText()
        map_id = self.points_map_id
        plan = self.plans.get(name)
        if not plan:
            return
        try:
            self.check_editor_map(map_id)
            queue, missing = resolve_queue(plan["point_ids"], self.point_store.load(), map_id)
            if missing:
                message = "第 " + "、".join(missing) + f" 站已失效。载入其余 {len(queue)} 站以编辑方案？"
                if QMessageBox.question(self, "修复巡检方案", message, QMessageBox.Yes | QMessageBox.No,
                                        QMessageBox.No) != QMessageBox.Yes:
                    return
                self.check_editor_map(map_id)
        except (ValueError, OSError) as exc:
            self.plan_status.setText(str(exc))
            return
        self.queue_points = queue
        self.editing_plan = (map_id, name, plan)
        self.return_choice.setCurrentIndex(self.return_choice.findData(plan["return_profile"]))
        self.refresh_queue(0)
        note = " · 请补选点位后更新" if missing else ""
        self.plan_status.setText(f"已载入「{name}」 · {len(queue)} 站{note}")

    def set_point_alias(self, map_id, point_id, alias, previous):
        self.check_editor_map(map_id)
        updated = self.point_store.set_display_alias(map_id, point_id, alias, previous)
        if self.loaded_point and self.loaded_point["id"] == point_id:
            self.loaded_point = dict(self.loaded_point, display_alias=updated.get("display_alias", ""))
        self.reload_points()

    def edit_alias(self):
        point = self.loaded_point
        if not point:
            return
        previous = point.get("display_alias", "")
        alias, ok = QInputDialog.getText(self, "编辑巡检点别名", point["name"] + " 的别名（留空可清除）", text=previous)
        if ok:
            try:
                self.set_point_alias(point["map_id"], point["id"], alias, previous)
            except (ValueError, OSError) as exc:
                self.banner.setText(str(exc))

    def refresh_queue(self, row=-1):
        with QSignalBlocker(self.queue_list):
            self.queue_list.clear()
            self.queue_list.addItems([f"{number}. {name}" for number, (_, name) in enumerate(self.queue_points, 1)])
            self.queue_list.setCurrentRow(row)
        self.confirm.setChecked(False)
        self.refresh_queue_choices()
        self.update_queue_buttons()
        self.update_start_button()

    def enqueue_point(self):
        self.add_to_queue(self.loaded_point)

    def enqueue_available_point(self):
        self.add_to_queue(self.queue_picker.currentData())

    def add_to_queue(self, point):
        if (self.worker is not None or point is None or point["map_id"] != self.points_map_id
                or any(point_id == point["id"] for point_id, _ in self.queue_points)):
            return
        if not point["checks"]:
            self.banner.setText(f"请先为「{point['name']}」保存巡检对象，再加入队列")
            return
        self.queue_points.append((point["id"], point_label(point)))
        if len(self.queue_points) == 1:
            self.mode_choice.setCurrentIndex(self.mode_choice.findData("multi"))
        self.refresh_queue(len(self.queue_points) - 1)

    def refresh_queue_choices(self, preferred_id=None):
        selected = self.queue_picker.currentData()
        keep = preferred_id or (selected["id"] if selected is not None else None)
        queued = {point_id for point_id, _ in self.queue_points}
        with QSignalBlocker(self.queue_picker):
            self.queue_picker.clear()
            for index in range(1, self.point_picker.count()):
                point = self.point_picker.itemData(index)
                if point["id"] not in queued:
                    self.queue_picker.addItem(point_label(point), point)
                    if point["id"] == keep:
                        self.queue_picker.setCurrentIndex(self.queue_picker.count() - 1)
            if not self.queue_picker.count():
                self.queue_picker.addItem("当前地图没有其他可加入的点", None)

    def move_queued_point(self, offset):
        row = self.queue_list.currentRow()
        following = row + offset
        if self.worker is None and row >= 0 and 0 <= following < len(self.queue_points):
            self.queue_points[row], self.queue_points[following] = self.queue_points[following], self.queue_points[row]
            self.refresh_queue(following)

    def remove_queued_point(self):
        row = self.queue_list.currentRow()
        if self.worker is None and row >= 0:
            self.queue_points.pop(row)
            self.refresh_queue(min(row, len(self.queue_points) - 1))

    def update_route_buttons(self):
        idle = self.worker is None
        row = self.route_list.currentRow()
        self.route_list.setEnabled(idle)
        self.add_waypoint.setEnabled(idle)
        self.remove_waypoint.setEnabled(idle and row >= 0)
        self.up_waypoint.setEnabled(idle and row > 0)
        self.down_waypoint.setEnabled(idle and 0 <= row < len(self.waypoints) - 1)

    def refresh_route(self, row=-1):
        with QSignalBlocker(self.route_list):
            self.route_list.clear()
            self.route_list.addItems([
                f"{number}.   {point['x']:.2f}, {point['y']:.2f} m   ·   {math.degrees(point['yaw']):.0f}°"
                for number, point in enumerate(self.waypoints, 1)])
            self.route_list.setCurrentRow(row)
        self.preview.set_route(self.waypoints, self.loaded_point)
        self.update_route_buttons()

    def commit_route(self, waypoints, row, message):
        if self.loaded_point is None:
            self.pending_waypoints = self.waypoints = waypoints
        else:
            try:
                self.loaded_point = self.point_store.update_waypoints(
                    self.loaded_point["id"], waypoints, self.waypoints)
            except (OSError, ValueError) as exc:
                self.banner.setText(f"路线未保存：{exc}")
                self.reload_points()
                return
            self.waypoints = self.loaded_point["waypoints"]
            self.reload_points()
        self.refresh_route(row)
        self.confirm.setChecked(False)
        self.update_start_button()
        suffix = "已保存到巡检点" if self.loaded_point else "录入最终巡检点时一并保存"
        self.banner.setText(f"{message} · {suffix}")

    def record_waypoint(self):
        if self.worker is not None:
            return
        try:
            point = recorded_pose(self.window.navigation.reader.snapshot(), "路线航点")
            reference = self.loaded_point or (self.waypoints[0] if self.waypoints else point)
            updated = validate_waypoints([*self.waypoints, point], reference["map_id"])
            name = self.loaded_point["name"] if self.loaded_point else "待录入巡检点"
            check_new_waypoint(name, self.waypoints, point, self.loaded_point)
        except ValueError as exc:
            self.banner.setText(str(exc))
            return
        self.commit_route(updated, len(updated) - 1, f"已录入路线航点 {len(updated)}")

    def move_waypoint(self, offset):
        row = self.route_list.currentRow()
        destination = row + offset
        if self.worker is not None or row < 0 or not 0 <= destination < len(self.waypoints):
            return
        updated = list(self.waypoints)
        updated[row], updated[destination] = updated[destination], updated[row]
        self.commit_route(updated, destination, "已调整路线顺序")

    def delete_waypoint(self):
        row = self.route_list.currentRow()
        if self.worker is not None or row < 0:
            return
        updated = self.waypoints[:row] + self.waypoints[row + 1:]
        self.commit_route(updated, min(row, len(updated) - 1), "已移除路线航点")

    def refresh_points(self):
        grid = self.window.navigation.reader.snapshot().grid
        if grid is not None and grid.map_id != self.points_map_id and self.worker is None:
            if self.queue_points:
                self.queue_points.clear()
                self.refresh_queue()
            self.reload_points()
        elif self.worker is None and self.point_store.revision() != self.points_revision:
            self.reload_points()
        self.update_start_button()

    def reload_points(self, queue_preferred=None):
        self.points_revision = self.point_store.revision()
        grid = self.window.navigation.reader.snapshot().grid
        current_map = grid.map_id if grid is not None else None
        if self.points_map_id != current_map:
            self.editing_plan = None
            self.plan_status.clear()
        self.points_map_id = current_map
        self.point_picker.clear()
        self.point_picker.addItem("待巡检点（未录入）", None)
        try:
            points = [point for point in self.point_store.load() if point["map_id"] == self.points_map_id]
            for point in points:
                self.point_picker.addItem(point_label(point), point)
            self.preview.set_points(points)
            names = {point["id"]: point_label(point) for point in points}
            queue = [(point_id, names[point_id]) for point_id, _ in self.queue_points if point_id in names]
            if queue != self.queue_points:
                self.queue_points = queue
                self.refresh_queue()
        except (OSError, ValueError) as exc:
            self.preview.set_points(())
            self.banner.setText(f"无法读取巡检点：{exc}")
        self.refresh_plans()
        self.sync_point_picker()
        self.refresh_queue_choices(queue_preferred)
        self.update_queue_buttons()

    def sync_point_picker(self):
        if self.loaded_point is not None:
            for row in range(1, self.point_picker.count()):
                if self.point_picker.itemData(row)["id"] == self.loaded_point["id"]:
                    self.point_picker.setCurrentIndex(row)
                    return
        self.point_picker.setCurrentIndex(0)

    def saved_settings_changed(self):
        return self.loaded_point is not None and self.checks != self.loaded_point["checks"]

    def confirm_discard(self, message):
        return QMessageBox.question(self, "未保存的设置", message, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def show_pending(self, *, reset=False):
        if reset:
            self.pending_checks = []
            self.pending_waypoints = []
            self.pending_drafts = {kind: new_check(kind) for kind in TARGET_LABELS}
            self.pending_pose = ("", "", "")
            self.pending_kind = self.add_kind.itemData(0)
            self.draft_defaults = {kind: check.copy() for kind, check in self.pending_drafts.items()}
        self.loaded_point = None
        self.checks = self.pending_checks
        self.waypoints = self.pending_waypoints
        self.drafts = self.pending_drafts
        self.sync_point_picker()
        for field, value in zip(self.pose_fields, self.pending_pose):
            field.setReadOnly(False)
            field.setText(value)
        with QSignalBlocker(self.add_kind):
            self.add_kind.setCurrentIndex(self.add_kind.findData(self.pending_kind))
        index = next((i for i, check in enumerate(self.checks) if check["kind"] == self.pending_kind), -1)
        self.confirm.setChecked(False)
        self.refresh_checks(index)
        self.refresh_route()

    def new_pending_point(self):
        if self.worker is not None:
            return
        pose = self.pending_pose if self.loaded_point else tuple(field.text() for field in self.pose_fields)
        draft_changed = self.pending_drafts != self.draft_defaults
        if self.pending_checks or self.pending_waypoints or any(pose) or draft_changed or self.saved_settings_changed():
            if not self.confirm_discard("新建待巡检点会清除未保存的设置，是否继续？"):
                return
        self.show_pending(reset=True)
        self.banner.setText("已新建待巡检点 · 停稳后录入当前位姿")

    def delete_point(self):
        point = self.loaded_point
        if self.worker is not None or point is None:
            return
        answer = QMessageBox.question(self, "删除巡检点", f"删除「{point['name']}」？",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            self.point_store.delete(point["id"])
        except (OSError, ValueError) as exc:
            self.banner.setText(f"删除失败：{exc}")
            return
        self.show_pending()
        self.reload_points()
        self.banner.setText(f"已删除 {point['name']}")

    def fill_point(self, point):
        self.loaded_point = point
        for field, key in zip(self.pose_fields, ("x", "y", "yaw")):
            field.setReadOnly(True)
            field.setText(f"{point[key]:.6f}")
        self.checks = [dict(check) for check in point["checks"]]
        self.waypoints = point["waypoints"]
        self.drafts = {kind: new_check(kind) for kind in TARGET_LABELS}
        self.confirm.setChecked(False)
        self.refresh_checks(0)
        self.refresh_route()

    def record_point(self):
        if self.worker is not None or self.loaded_point is not None:
            return
        checks = self.checks or [self.current_check()]
        try:
            point = self.point_store.record(self.window.navigation.reader.snapshot(), checks, self.waypoints)
        except (OSError, ValueError) as exc:
            self.banner.setText(f"录入失败：{exc}")
            return
        self.show_pending(reset=True)
        self.reload_points(queue_preferred=point["id"])
        self.banner.setText(f"已录入 {point['name']} · {len(point['checks'])} 个对象"
                            f" · {len(point['waypoints'])} 个路线航点")

    def update_point(self):
        if self.worker is not None or self.loaded_point is None:
            return
        try:
            point = self.point_store.update_checks(self.loaded_point["id"], self.checks)
        except (OSError, ValueError) as exc:
            self.banner.setText(f"保存失败：{exc}")
            return
        self.loaded_point = point
        self.waypoints = point["waypoints"]
        self.reload_points()
        self.update_check_buttons()
        self.refresh_route()
        self.banner.setText(f"已保存 {point['name']} 的 {len(self.checks)} 个巡检对象")

    def select_saved_point(self, index):
        point = self.point_picker.itemData(index)
        if point == self.loaded_point:
            return
        if point is not None:
            try:
                if point["map_id"] != live_map_id(self.window.navigation.reader.snapshot()):
                    raise ValueError("该巡检点与当前地图不同，请重新录入")
            except ValueError as exc:
                self.sync_point_picker()
                self.banner.setText(str(exc))
                return
        if self.saved_settings_changed() and not self.confirm_discard("离开此巡检点会放弃未保存的对象修改，是否继续？"):
            self.sync_point_picker()
            return
        if point is None:
            self.show_pending()
            self.banner.setText("待巡检点 · 停稳后录入当前位姿")
        else:
            if self.loaded_point is None:
                self.pending_pose = tuple(field.text() for field in self.pose_fields)
                self.pending_kind = self.add_kind.currentData()
            self.fill_point(point)
            self.banner.setText(f"正在编辑 {point['name']} · 修改后点「保存对象设置」")

    def start(self):
        self.update_start_button()
        if not self.start_button.isEnabled():
            return
        stations = ()
        if self.mode_choice.currentData() == "multi":
            try:
                current_map = live_map_id(self.window.navigation.reader.snapshot())
                points = {point["id"]: point for point in self.point_store.load() if point["map_id"] == current_map}
                if any(point_id not in points for point_id, _ in self.queue_points):
                    raise ValueError("队列包含已删除或属于其他地图的点，请调整队列")
                if any(not points[point_id]["checks"] for point_id, _ in self.queue_points):
                    raise ValueError("请先为队列中的点保存巡检对象")
                if self.saved_settings_changed() and any(point_id == self.loaded_point["id"]
                                                        for point_id, _ in self.queue_points):
                    raise ValueError("请先保存当前巡检点的对象设置")
                stations = tuple(points[point_id] for point_id, _ in self.queue_points)
            except (OSError, ValueError) as exc:
                self.banner.setText(str(exc))
                return
            self.start_worker(None, None, (), stations)
            return
        if self.loaded_point is None and self.waypoints:
            self.banner.setText("请先录入最终巡检点，再执行带路线的任务")
            return
        if self.loaded_point is not None:
            try:
                if self.loaded_point["map_id"] != live_map_id(self.window.navigation.reader.snapshot()):
                    raise ValueError("该巡检点与当前地图不同，请重新录入")
            except ValueError as exc:
                self.banner.setText(str(exc))
                return
        try:
            target = tuple(float(field.text()) for field in self.pose_fields)
            if not all(map(math.isfinite, target)):
                raise ValueError
        except ValueError:
            self.banner.setText("请输入有效的 x、y、yaw")
            return
        try:
            checks = validate_checks(self.checks)
            waypoints = tuple(tuple(point[key] for key in ("x", "y", "yaw")) for point in self.waypoints)
        except ValueError as exc:
            self.banner.setText(str(exc))
            return
        self.start_worker(target, checks, waypoints, stations)

    def start_worker(self, target, checks, waypoints, stations, *, return_profile=None):
        if self.worker is not None or in_progress():
            self.banner.setText(BUSY_MESSAGE)
            return False
        try:
            motion = try_claim_motion()
        except OSError:
            self.banner.setText("运动权限暂不可用")
            return False
        if motion is None:
            self.banner.setText(BUSY_MESSAGE)
            return False
        try:
            self._start_worker(target, checks, waypoints, stations, motion, return_profile)
        except BaseException:
            release_motion(motion)
            raise
        if self.worker is None:
            release_motion(motion)
            return False
        return True

    def _run_with_motion(self, motion, *args):
        try:
            self._run(*args)
        finally:
            release_motion(motion)

    def _start_worker(self, target, checks, waypoints, stations, motion, return_profile=None):
        displayed = self.speed_controls.selected_speeds()
        if self.speed_controls.actual is not None and displayed != self.speed_controls.actual:
            self.banner.setText("速度数字已修改，请先点「应用速度」")
            return
        if return_profile is None:
            return_profile = self.return_choice.currentData()
        single_name = self.loaded_point["name"] if self.loaded_point is not None else "当前巡检点"
        try:
            check_patrol_routes(target, waypoints, stations, single_name=single_name,
                                return_parking=configured_parking_pose() if return_profile == "waypoints" else None)
        except ValueError as exc:
            self.banner.setText(str(exc))
            return
        route_faces = self.route_faces.isChecked()
        route_pose = self.route_pose.isChecked()
        map_id = None
        if stations or self.loaded_point is not None or route_pose or any(check["kind"] == "pose" for check in (checks or ())):
            try:
                map_id = live_map_id(self.window.navigation.reader.snapshot())
                point = stations[0] if stations else self.loaded_point
                if point is not None and point["map_id"] != map_id:
                    raise ValueError("巡检点与当前地图不一致")
            except ValueError as exc:
                self.banner.setText(str(exc))
                return
        route_resolution = self.route_resolution.currentData()
        scale_from_hd = self.scale_from_hd.isChecked()
        if getattr(self.window, "joint_web", None) is None:
            self.window.stop_web()
        self.preview.clear_observations()
        self.preview.set_paused(True)
        self.window.pipeline.select("preview")
        self.tabs.setTabEnabled(0, False)
        self.point_picker.setEnabled(False)
        self.delete_button.setEnabled(False)
        self.confirm.setEnabled(False)
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.open_button.setEnabled(False)
        self.events.clear()
        self.cancelled.clear()
        self.last_terminal = None
        self.banner.setText("巡检执行中")
        self.worker = Thread(target=self._run_with_motion, args=(motion, target, checks, waypoints, stations, map_id, return_profile, route_faces, route_pose,
                                   route_resolution, scale_from_hd, single_name),
                             name="homeguard-phase2")
        self.update_check_buttons()
        self.activity_changed.emit()
        self.worker.start()

    def _run(self, target, checks, waypoints, stations, map_id, return_profile, route_faces, route_pose,
             route_resolution, scale_from_hd, single_name):
        def verify_map():
            if in_progress() or live_map_id(self.window.navigation.reader.snapshot()) != map_id:
                raise ValueError("巡检地图已变化，任务停止")

        entered_mission = False
        try:
            deadline = monotonic() + 8
            while True:
                if self.cancelled.is_set() or monotonic() >= deadline:
                    raise RuntimeError("未确认预览模型已释放")
                _, requested, loaded, *_ = self.window.pipeline.snapshot()
                if requested == loaded and loaded[1] == "preview":
                    break
                sleep(0.05)
            try:
                configured_speeds = controller_speeds()
            except RuntimeError as exc:
                configured_speeds = None
                print(f"巡检速度参数未确认：{exc}", flush=True)
            if self.cancelled.is_set():
                raise RuntimeError("巡检已取消")
            entered_mission = True
            directory, summary = run_mission(target, checks, self.cancelled, self.update_event.emit,
                                             prepare_rgb=self.window.pipeline.prepare_rgb, waypoints=waypoints,
                                             stations=stations, map_id=map_id, verify_map=verify_map if map_id else None,
                                             return_profile=return_profile, route_faces=route_faces, route_pose=route_pose,
                                             route_resolution=route_resolution, scale_from_hd=scale_from_hd,
                                             configured_speeds=configured_speeds, single_name=single_name,
                                             preview=self.preview.publish_task_preview)
            terminal = terminal_state(summary)
            self.completed.emit(directory / "report.html", terminal_message(terminal), terminal)
        except Exception as exc:
            terminal = {"status": "CANCELLED", "action_terminal": None, "stop": {"status": "NOT_REQUIRED"}}
            if not entered_mission and self.cancelled.is_set():
                self.completed.emit(None, terminal_message(terminal), terminal)
            else:
                self.completed.emit(None, str(exc), None)

    def show_event(self, record):
        item = TARGET_LABELS.get(record.get("kind"), "")
        key = record["event"]
        if key == "task_interrupted" and "stop" in record:
            self.last_terminal = terminal_state(record)
        if key == "task_started":
            item = return_profile_text(record.get("return_profile"), record.get("return_profile_requested"))
        elif key == "inspection_started":
            self.preview.show_live()
        elif key == "inspection_recorded":
            self.show_check_image(MISSIONS / record["mission_id"], record)
            item = check_result_text(record)
        elif key in ("route_face_observed", "route_pose_observed"):
            self.show_check_image(MISSIONS / record["mission_id"], record)
            item = check_result_text(record)
        elif key == "leg_speed_measured":
            item = f"{record['leg']} · 轮速峰值 {record['peak_linear_mps']:.3f} m/s"
        elif key == "heading_correction_started":
            item = f"{abs(record['turn_deg']):.1f}°"
        elif key == "heading_correction_completed":
            item = f"剩余偏差 {abs(record['error_deg']):.1f}°"
        elif key == "heading_correction_failed":
            item = record["reason"]
        elif key in ("position_correction_started", "position_correction_completed"):
            item = f"距目标 {record['distance_m'] * 100:.1f} cm"
        elif key == "position_correction_failed":
            item = record["reason"]
        elif key == "route_rgb_fallback":
            item = f"切回按检查项切档 · {record['reason']}"
        elif key in ("route_face_unavailable", "route_pose_unavailable"):
            item = f"{record['leg']} · {record['reason']}"
        elif key in ("route_face_finished", "route_pose_finished"):
            item = f"{record['leg']} · {record['processed_frames']} 帧 · {record['encounters']} 次观察"
        event = {"task_started": "返程路线", "station_started": "前往巡检点", "station_completed": "巡检点完成",
                 "inspection_started": "开始检测", "inspection_recorded": "检测结果",
                 "leg_speed_measured": "航段轮速", "heading_checked": "复核巡检点朝向",
                 "heading_correction_started": "开始低速补转", "heading_correction_completed": "补转后停稳",
                 "heading_correction_failed": "补转未完成", "navigation_success_pose": "导航返回时的位姿",
                 "position_correction_started": "开始重新靠点", "position_correction_completed": "重新靠点后停稳",
                 "position_correction_failed": "重新靠点未完成",
                 "route_rgb_stats": "途中 RGB 采样统计",
                 "route_pose_started": "开始途中姿态观察", "route_pose_observed": "途中姿态结果",
                 "route_pose_unavailable": "途中姿态不可用", "route_pose_finished": "途中姿态观察结束",
                 "route_face_started": "开始途中人脸观察", "route_face_observed": "途中人脸结果",
                  "route_rgb_fallback": "巡检相机回退", "route_face_unavailable": "途中人脸观察不可用", "route_face_finished": "途中人脸观察结束",
                 "parked": "已返位停稳"}.get(key, key)
        detail = item if (key.startswith(("route_face_", "route_pose_", "heading_correction_", "position_correction_"))
                          or key in ("route_rgb_fallback", "leg_speed_measured")) and item else record.get("point", record.get("leg", item))
        self.events.appendPlainText(f"{record['seq']:02d}  {event}  {detail}".strip())

    def show_check_image(self, directory, check):
        marked = check.get("evidence", {}).get("marked")
        if marked:
            image = (directory / marked).resolve()
            if image.is_relative_to(directory.resolve()) and image.is_file():
                leg = check.get("leg")
                title = ("返程 · " if leg == "parking" else "途中 · " if leg else "") + check_result_text(check)
                self.preview.add_observation(image, title)

    def load_latest_report(self):
        for summary_path in sorted(MISSIONS.glob("*/summary.json"), reverse=True):
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(summary, dict) or summary.get("test"):
                continue
            records = read_mission_events(summary_path.with_name("events.jsonl"))
            self.last_terminal = (terminal_state(summary) if "stop" in summary else
                                  legacy_cancel_terminal(summary, records))
            if self.last_terminal:
                self.banner.setText(terminal_message(self.last_terminal))
            report = summary_path.with_name("report.html")
            if not report.is_file():
                break
            self.set_report(report)
            self.events.setPlainText("最近巡检 · " + report.parent.name + "\n" +
                                     MISSION_STATUS.get(summary.get("status"), "请查看报告"))
            for check in records or summary.get("checks", ()):
                if check.get("event") in ("inspection_recorded", "route_face_observed") or "event" not in check:
                    self.events.appendPlainText(check_result_text(check))
                    self.show_check_image(report.parent, check)
            self.preview.show_latest_observation()
            break

    def set_report(self, report):
        self.report = Path(report)
        self.open_button.setEnabled(self.report.is_file())

    def cancel(self):
        self.cancelled.set()
        self.banner.setText(CANCEL_PENDING)
        self.cancel_button.setEnabled(False)

    def mission_notice(self):
        if self.worker is not None:
            return CANCEL_PENDING if self.cancelled.is_set() else ""
        return terminal_message(self.last_terminal) if self.last_terminal else ""

    def finish(self, report, title, terminal):
        self.worker.join()
        self.worker = None
        if terminal is not None:
            self.last_terminal = terminal
        if report is not None:
            self.set_report(report)
        self.banner.setText(self.mission_notice() or title)
        self.preview.set_paused(False)
        self.preview.show_latest_observation()
        self.tabs.setTabEnabled(0, True)
        self.point_picker.setEnabled(True)
        self.confirm.setEnabled(True)
        self.confirm.setChecked(False)
        self.update_check_buttons()
        self.cancel_button.setEnabled(False)
        self.open_button.setEnabled(self.report is not None and self.report.is_file())
        self.activity_changed.emit()

    def open_report(self, *, report=None):
        report = self.report if report is None else report
        if report is None or not report.is_file():
            return
        if self.report_dialog is not None:
            if self.report_dialog.property("reportPath") == str(report):
                self.report_dialog.raise_()
                self.report_dialog.activateWindow()
                return
            self.report_dialog.close()
        dialog = QDialog(self)
        dialog.setProperty("reportPath", str(report))
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle("HOMEGUARD 巡检报告")
        dialog.resize(860, 640)
        browser = QTextBrowser(dialog)
        browser.setOpenLinks(False)
        back = QPushButton("返回报告")
        report_url = QUrl.fromLocalFile(str(report))
        try:
            html = report.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            QMessageBox.warning(self, "无法打开巡检报告", str(exc))
            dialog.deleteLater()
            return

        def show_report():
            browser.document().setBaseUrl(report_url)
            browser.setHtml(html)
            back.setEnabled(False)

        def show_evidence(url):
            url = report_url.resolved(url)
            if not url.isLocalFile():
                return
            path = Path(url.toLocalFile()).resolve()
            if not path.is_relative_to(report.parent.resolve()):
                return
            image = QImage(str(path))
            if image.isNull():
                QMessageBox.warning(dialog, "巡检取证", "图片不存在或无法读取")
                return
            src = escape(url.toString(QUrl.FullyEncoded), quote=True)
            width = min(image.width(), max(240, browser.viewport().width() - 28))
            browser.setHtml(f'<p><img src="{src}" width="{width}"></p>')
            back.setEnabled(True)

        browser.anchorClicked.connect(show_evidence)
        back.clicked.connect(show_report)
        show_report()
        layout = QVBoxLayout(dialog)
        actions = QHBoxLayout()
        actions.addWidget(back)
        actions.addStretch()
        close = QPushButton("关闭报告")
        close.clicked.connect(dialog.close)
        actions.addWidget(close)
        layout.addLayout(actions)
        layout.addWidget(browser)
        dialog.finished.connect(lambda _: setattr(self, "report_dialog", None))
        self.report_dialog = dialog
        dialog.show()

    def shutdown(self):
        self.points_timer.stop()
        self.cancelled.set()
        if self.worker is not None:
            self.worker.join()
