"""Extend the installed HOMEGUARD PyQt window with a navigation/readback tab."""

import json
import os
import signal
import sys
import time

from PyQt5.QtCore import QEvent, Qt, QTimer
from PyQt5.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPlainTextEdit,
                             QPushButton, QStyledItemDelegate, QTabWidget, QVBoxLayout, QWidget)

import native_console

from .map_view import MapLayerControls, MapView, SAVED_MAP
from .replay import SCENARIOS, run_replay
from .telemetry import TelemetryReader
from .voice_toolbar import VoiceToolbar

class NavigationPanel(QWidget):
    def __init__(self, pipeline):
        super().__init__()
        self.pipeline = pipeline
        self.reader = TelemetryReader()
        self.map_view = MapView()
        self.map_layers = MapLayerControls(self.map_view)
        self.status = QLabel("正在读取板端数据")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.scenario = QComboBox()
        for key, label in SCENARIOS.items():
            self.scenario.addItem(label, key)
        run = QPushButton("运行回放")
        run.clicked.connect(self.replay)
        replay_controls = QHBoxLayout()
        replay_controls.addWidget(self.scenario, 1)
        replay_controls.addWidget(run)
        self.events = QPlainTextEdit()
        self.events.setReadOnly(True)
        self.events.setMaximumHeight(150)
        self.events.setPlaceholderText("回放事件")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("第一阶段 · 导航观测与任务回放"))
        layout.addWidget(self.status)
        layout.addWidget(self.map_layers)
        layout.addWidget(self.map_view, 1)
        layout.addLayout(replay_controls)
        layout.addWidget(self.events)
        self.reader.start()
        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.refresh)
        self.stats_timer = QTimer(self)
        if os.environ.get("HOMEGUARD_PHASE1_STATS") == "1":
            self.stats_timer.timeout.connect(self.report_stats)
            self.stats_timer.start(2000)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        data = self.reader.snapshot()
        rgb, *_ = self.pipeline.snapshot()
        now = time.monotonic()
        size = (rgb.pixels.shape[1], rgb.pixels.shape[0]) if rgb and now - rgb.received_at <= 1 else None
        self.map_view.update_map(data.grid, data.pose, plan=data.plan, obstacles=data.obstacles)
        self.map_layers.refresh(data.obstacles)
        map_text = (f"实时地图 {data.grid.width}×{data.grid.height}" if data.grid
                    else "存档地图" if not self.map_view.saved.isNull() else "地图无数据")
        pose_text = (f"TF {data.pose[0]:.3f}, {data.pose[1]:.3f}, {data.pose[2]:.3f} rad"
                     if data.pose is not None else "TF 无有效数据")
        odom_text = (f"轮速 {data.odom[0]:.4f} m/s · {data.odom[1]:.4f} rad/s"
                     if data.odom is not None else "轮速无有效数据")
        camera_text = f"RGB {size[0]}×{size[1]}" if size else "RGB 等待新帧"
        self.status.setText(f"{SAVED_MAP.stem} · {map_text}    {pose_text}\n{odom_text}    {camera_text}"
                            f"    雷达发布者 {data.scan_publishers}    "
                            f"Nav2 {'已发现' if data.nav2_visible else '无节点'}"
                            + (f"\nROS 观测异常：{data.error}" if data.error else ""))

    def report_stats(self):
        data = self.reader.snapshot()
        rgb, *_ = self.pipeline.snapshot()
        size = (rgb.pixels.shape[1], rgb.pixels.shape[0]) if rgb and time.monotonic() - rgb.received_at <= 1 else None
        grid = [data.grid.width, data.grid.height] if data.grid else None
        overlays = data.obstacles
        print("PHASE1_STATUS " + json.dumps({"map": grid, "pose": data.pose, "odom": data.odom,
              "rgb": size, "rgb_sequence": rgb.sequence if size else None,
              "scan_publishers": data.scan_publishers, "nav2_visible": data.nav2_visible,
              "plan_vertices": len(data.plan),
              "scan_points": len(overlays.scan), "cloud_points": len(overlays.cloud),
              "footprint_points": len(overlays.footprint),
              "global_costmap": bool(overlays.global_costmap), "local_costmap": bool(overlays.local_costmap),
              "global_inflation": overlays.global_inflation, "local_inflation": overlays.local_inflation,
              "error": data.error}), flush=True)

    def replay(self):
        result = run_replay(self.scenario.currentData())
        self.events.setPlainText("\n".join(
            f"{record['seq']:02d}   {record['event']}   →   {record['state']}"
            for record in result.records
        ))

    def shutdown(self):
        self.timer.stop()
        self.stats_timer.stop()
        self.reader.close()


class ComboRowDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), option.fontMetrics.height() + 14, 38))
        return size


class JointConsole(native_console.ConsoleWindow):
    def __init__(self, pipeline, stats=False, mq2_port=None, web_launch=None):
        sensor_port = mq2_port if os.environ.get("HOMEGUARD_PHASE2") == "1" else None
        super().__init__(pipeline, stats, mq2_port=sensor_port, web_launch=web_launch)
        self.setStyleSheet(self.styleSheet() + """
            QScrollBar { background: #dbe5eb; border-radius: 5px; }
            QScrollBar:vertical { width: 28px; margin: 0; }
            QScrollBar:horizontal { height: 28px; margin: 0; }
            QScrollBar::handle { background: #637f92; border: 3px solid #dbe5eb; border-radius: 6px; }
            QScrollBar::handle:vertical { min-height: 44px; }
            QScrollBar::handle:horizontal { min-width: 44px; }
            QScrollBar::handle:hover, QScrollBar::handle:pressed { background: #375c72; }
            QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
            QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
            QComboBox QAbstractItemView {
                background: #f4f8fc; color: #142d46; border: 1px solid #7893ab;
                selection-background-color: #c7e1f5; selection-color: #102a43;
            }
            QComboBox QAbstractItemView::item { padding: 5px 10px; }
            QComboBox QAbstractItemView::item:disabled { color: #63758a; }
        """)
        self.vision = self.takeCentralWidget()
        self.navigation = NavigationPanel(pipeline)
        def pose_context():
            snapshot = self.navigation.reader.snapshot()
            if snapshot.grid and snapshot.pose and time.monotonic() - snapshot.observed_at <= .3:
                return snapshot.grid.map_id, snapshot.pose, not snapshot.stationary
            return None, None, False

        pipeline.models.pose_context = pose_context
        tabs = QTabWidget()
        tabs.addTab(self.vision, "视觉控制台")
        tabs.addTab(self.navigation, "地图与回放")
        if os.environ.get("HOMEGUARD_PHASE2") == "1":
            from .face_gallery_panel import FaceGalleryPanel
            from .inspection_report_panel import InspectionReportPanel
            from .native_rviz import NativeRvizPanel
            from .phase2_mission import MAP, MISSIONS
            from .phase2_panel import Phase2Panel
            from .pose_region_panel import PoseRegionPanel
            from .site_mapping import in_progress
            from .site_mapping_panel import SiteMappingPanel

            self.phase2 = Phase2Panel(self, tabs)
            self.phase2.activity_changed.connect(self.sync_visual_page)
            tabs.addTab(self.phase2, "巡检任务")
            self.pose_regions = PoseRegionPanel(pipeline, self.navigation.reader, tabs)
            tabs.addTab(self.pose_regions, "姿态区域标定")
            self.inspection_report = InspectionReportPanel(
                MISSIONS, MAP, lambda: self.phase2.worker is not None,
                lambda path: self.phase2.open_report(report=path),
                gas_text=self.mq2_label.text)
            self.phase2.open_button.clicked.disconnect(self.phase2.open_report)
            self.phase2.open_button.clicked.connect(lambda: tabs.setCurrentWidget(self.inspection_report))
            self.rviz = NativeRvizPanel(self.navigation.reader, self.phase2)
            tabs.addTab(self.rviz, "原生 RViz")
            self.site_mapping = SiteMappingPanel(self)
            tabs.addTab(self.site_mapping, "现场建图")
            self.face_gallery = FaceGalleryPanel(self, tabs)
            tabs.addTab(self.face_gallery, "人脸管理")
            tabs.addTab(self.inspection_report, "巡检报告")
            native_console.QApplication.instance().aboutToQuit.connect(self.face_gallery.shutdown)
            mapping_only = os.environ.get("HOMEGUARD_SITE_OPEN_MAPPING") == "1"

            self.pose_mapping_blocked = False

            def lock_navigation(blocked):
                blocked = blocked or mapping_only
                self.pose_mapping_blocked = blocked
                if blocked:
                    tabs.setCurrentWidget(self.site_mapping)
                for panel in (self.phase2, self.rviz, self.pose_regions):
                    tabs.setTabEnabled(tabs.indexOf(panel), not blocked)
                self.sync_visual_page()

            self.site_mapping.blocking_motion.connect(lock_navigation)
            if in_progress() or mapping_only:
                lock_navigation(True)
                if mapping_only and not in_progress():
                    self.site_mapping.status.setText("当前地图导航未就绪。可以在这里开始现场建图。")
            else:
                tabs.setCurrentWidget(self.rviz if os.environ.get("HOMEGUARD_SITE_OPEN_RVIZ") == "1" else self.phase2)
            native_console.QApplication.instance().aboutToQuit.connect(self.phase2.shutdown)
            native_console.QApplication.instance().aboutToQuit.connect(self.rviz.shutdown)
            print(f"PHASE2_PANEL ready motion_enabled={int(self.phase2.armed)}", flush=True)
            signal.signal(signal.SIGUSR1, lambda *_: QTimer.singleShot(0, self.reopen))
            QTimer.singleShot(0, self.report_window_mode)
        self.setCentralWidget(tabs)
        self.voice_toolbar = VoiceToolbar(self)
        self.addToolBar(Qt.TopToolBarArea, self.voice_toolbar)
        for combo in self.findChildren(QComboBox):
            combo.setItemDelegate(ComboRowDelegate(combo))
        self.pages = tabs
        tabs.currentChanged.connect(self.request_inspection_teaching)
        tabs.tabBarClicked.connect(self.request_inspection_teaching)
        tabs.currentChanged.connect(self.sync_visual_page)
        self.sync_visual_page()
        self.setWindowTitle("HOMEGUARD 联合控制台")
        self.joint_web = None
        self.web_toggle.installEventFilter(self)
        if hasattr(self, "phase2"):
            from .family_link import FamilyLink

            try:
                self.family_link = FamilyLink(self)
            except OSError as error:
                print(f"HOMEGUARD family link: {error}", flush=True)
        self.web_toggle.setVisible(True)
        self.web_toggle.setText("网页联合控制台：关闭")
        self.web_toggle.setToolTip("开启后可从局域网访问网页联合控制台")
        native_console.QApplication.instance().aboutToQuit.connect(self.stop_web)
        print("网页联合控制台：已关闭", flush=True)
        native_console.QApplication.instance().aboutToQuit.connect(self.navigation.shutdown)
        if os.environ.get("HOMEGUARD_PHASE2") == "1" and os.environ.get("HOMEGUARD_WEB_AUTOSTART", "1") == "1":
            QTimer.singleShot(0, lambda: self.toggle_web(True))

    def report_window_mode(self):
        print(f"PHASE2_WINDOW fullscreen={int(self.isFullScreen())}", flush=True)

    def request_inspection_teaching(self, index):
        inspection = getattr(self, "phase2", None)
        if inspection is not None and self.pages.widget(index) is inspection:
            inspection.preview.enable_teaching()

    def sync_visual_page(self, _index=None):
        if not hasattr(self, "pages"):
            return
        page = self.pages.currentWidget()
        visible = self.isVisible() and not self.isMinimized()
        vision_active = visible and page is self.vision
        inspection = getattr(self, "phase2", None)
        mission_active = inspection is not None and inspection.worker is not None
        gallery = getattr(self, "face_gallery", None)
        if gallery is not None:
            self.pages.setTabEnabled(self.pages.indexOf(gallery), not mission_active)
        regions = getattr(self, "pose_regions", None)
        if regions is not None:
            self.pages.setTabEnabled(self.pages.indexOf(regions), not mission_active and not self.pose_mapping_blocked)
        self.pipeline.set_visible(vision_active or (visible and page in (inspection, gallery, regions)) or mission_active)
        if vision_active and not self.refresh.isActive():
            self.confidence_selection = None
            self.tick()
            self.refresh.start()
        elif not vision_active:
            self.refresh.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_visual_page()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.sync_visual_page()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self.sync_visual_page()

    def eventFilter(self, obj, event):
        if obj is self.web_toggle and event.type() == QEvent.ToolTip and self.joint_web is not None:
            self.update_web_tooltip()
        return super().eventFilter(obj, event)

    def update_web_tooltip(self):
        urls = self.joint_web.server.browser_urls()
        hint = "\n".join(urls) if urls else "等待板端取得局域网 IPv4 地址"
        self.web_toggle.setToolTip(hint)

    def toggle_web(self, enabled):
        self.web_toggle.setEnabled(False)
        if enabled:
            try:
                from .joint_web import WebConsole
                from .web_network import browser_listener

                interface, host = browser_listener(os.environ.get("HOMEGUARD_WEB_HOST"), allow_unconfigured=True)
                self.joint_web = WebConsole(self, host=host, interface=interface)
            except OSError as error:
                self.joint_web = None
                self.web_toggle.setChecked(False)
                self.web_toggle.setText("网页联合控制台：启动失败")
                self.web_toggle.setToolTip(f"端口 8086 或浏览器桥接不可用 · {error}")
                self.web_toggle.setEnabled(True)
                print(f"网页联合控制台启动失败：{error}", flush=True)
                return
            self.web_toggle.setChecked(True)
            self.web_toggle.setText("网页联合控制台：开启 · 8086")
            self.update_web_tooltip()
            print(f"HOMEGUARD_WEB ready port=8086 host={host} interface={interface}", flush=True)
        else:
            self.stop_web()
        self.web_toggle.setEnabled(True)

    def stop_web(self):
        if self.joint_web is not None:
            self.joint_web.close()
            self.joint_web = None
        super().stop_web()
        from PyQt5.QtCore import QSignalBlocker

        blocker = QSignalBlocker(self.web_toggle)
        self.web_toggle.setChecked(False)
        self.web_toggle.setText("网页联合控制台：关闭")
        self.web_toggle.setToolTip("点击后可打开 8086 浏览器联合控制台")
        self.web_toggle.setEnabled(True)
        del blocker
        print("网页联合控制台：已关闭", flush=True)


    def reopen(self):
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.report_window_mode()


def main():
    if os.environ.get("HOMEGUARD_PHASE2") != "1" and any(
        arg == "--mq2-port" or arg.startswith("--mq2-port=") for arg in sys.argv[1:]
    ):
        raise SystemExit("MQ-2 is disabled in phase 1")
    # Reuse the installed entry point, lock, camera setup and lifecycle.
    if os.environ.get("HOMEGUARD_PHASE2") == "1":
        from .teaching_preview import TeachingPipeline

        native_console.NativePipeline = TeachingPipeline
        if not any(arg == "--resolution" or arg.startswith("--resolution=") for arg in sys.argv[1:]):
            sys.argv.extend(("--resolution", "1280x960"))

        from pathlib import Path
        import run_model
        from vision_modes import WINDOW_MODELS

        assets = Path(__file__).resolve().parents[1] / "window_site_v8m_assets"
        run_model.ROOT = assets
        WINDOW_MODELS["window_site_v8m"] = "11-30 实拍版 · YOLOv8m"
        WINDOW_MODELS["window_n3_hardneg_20261203"] = "12-03 负样本加训 · YOLOv8n（n3）"
        WINDOW_MODELS["window_11301347_v8n"] = "11-30 混训版 · YOLOv8n（n3）"
        WINDOW_MODELS["window_11301347_v8s"] = "11-30 混训版 · YOLOv8s"
        WINDOW_MODELS["window_11301347_v8m2"] = "11-30 混训版 · YOLOv8m（m2）"
    native_console.ConsoleWindow = JointConsole
    return native_console.main()


if __name__ == "__main__":
    raise SystemExit(main())
