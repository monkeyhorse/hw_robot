
"""Standalone touch-screen enrollment and deletion page."""

from threading import Thread
from time import monotonic

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from native_console import VideoView
from rgb_stream import RESOLUTIONS

from .face_gallery import Gallery, MAX_TEMPLATES_PER_MEMBER


CAPTURE_MAX_FRAME_AGE = .6
GALLERY_RGB_PROFILE = RESOLUTIONS["1280x960"]
GALLERY_RGB_SWITCH_TIMEOUT = 28


class FaceGalleryPanel(QWidget):
    completed = pyqtSignal(str)

    def __init__(self, window, tabs):
        super().__init__()
        self.window, self.tabs = window, tabs
        self.pipeline = window.pipeline
        self.gallery = Gallery(self.pipeline.models.gallery, self.pipeline.models.face_model)
        self.worker = None
        self.gallery_ok = False
        self.template_counts = {}
        self.last_submitted_sequence = None
        self.hd_deadline = None
        self.hd_requested = False
        self.hd_notice = ""

        self.video = VideoView()
        self.video_status = QLabel("等待相机画面")
        self.video_status.setTextFormat(Qt.PlainText)
        self.members = QListWidget()
        self.members.currentItemChanged.connect(self.refresh)
        self.name = QLineEdit()
        self.name.setPlaceholderText("姓名或代号")
        self.name.setMaxLength(40)
        self.name.textChanged.connect(self.change_member)
        self.consent = QCheckBox("已取得本人同意连续录入")
        self.consent.toggled.connect(self.refresh)
        self.enroll = QPushButton("录入当前画面")
        self.enroll.clicked.connect(self.enroll_current)
        self.use_selected = QPushButton("补录所选成员")
        self.use_selected.clicked.connect(self.choose_selected)
        self.end = QPushButton("结束录入")
        self.end.clicked.connect(self.end_session)
        self.progress = QLabel()
        self.delete = QPushButton("删除所选登记")
        self.delete.clicked.connect(self.delete_selected)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)

        controls = QVBoxLayout()
        controls.addWidget(QLabel("已登记人员"))
        controls.addWidget(self.members, 1)
        controls.addWidget(self.use_selected)
        controls.addWidget(self.name)
        controls.addWidget(self.progress)
        controls.addWidget(self.consent)
        capture = QHBoxLayout()
        capture.addWidget(self.enroll, 1)
        capture.addWidget(self.end)
        controls.addLayout(capture)
        controls.addWidget(self.delete)
        controls.addWidget(self.status)
        preview = QVBoxLayout()
        preview.addWidget(self.video, 1)
        preview.addWidget(self.video_status)
        layout = QHBoxLayout(self)
        layout.addLayout(preview, 2)
        layout.addLayout(controls, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.refresh)
        self.completed.connect(self.finish)

    def showEvent(self, event):
        super().showEvent(event)
        self.pipeline.select("preview")
        self.hd_deadline = monotonic() + GALLERY_RGB_SWITCH_TIMEOUT
        self.hd_requested = False
        self.hd_notice = ""
        self.reload()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        self.hd_deadline = None
        self.video.display(None, None)
        self.consent.setChecked(False)
        self.last_submitted_sequence = None
        super().hideEvent(event)

    def reload(self):
        selected = self.members.currentItem()
        selected_id = selected.data(Qt.UserRole) if selected is not None else None
        self.gallery_ok = False
        self.template_counts.clear()
        self.members.clear()
        try:
            for member in self.gallery.load()["members"]:
                name, count = member["name"], len(member["templates"])
                self.template_counts[name] = count
                item = QListWidgetItem(f"{name}  ·  {count} 个模板")
                item.setData(Qt.UserRole, member["id"])
                item.setData(Qt.UserRole + 1, name)
                self.members.addItem(item)
                if member["id"] == selected_id:
                    self.members.setCurrentItem(item)
            self.gallery_ok = True
            self.status.setText("请在画面中保留一张清晰、五官可见的人脸")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.gallery_ok = False
            self.status.setText(f"登记库暂不可用：{exc}")
        self.refresh()

    def change_member(self, *_):
        self.consent.setChecked(False)
        self.last_submitted_sequence = None
        self.refresh()

    def choose_selected(self):
        item = self.members.currentItem()
        if item is None or self.worker is not None or not self.gallery_ok:
            return
        self.consent.setChecked(False)
        self.name.setText(item.data(Qt.UserRole + 1))
        self.status.setText("请确认画面里是所选成员，并确认本人同意后开始补录")

    def end_session(self):
        self.consent.setChecked(False)
        self.status.setText("本次录入已结束")

    def current_frame(self):
        frame, request, loaded, _, error, *_ = self.pipeline.snapshot()
        if error:
            return None, False, "相机暂不可用"
        if (frame is None or monotonic() - frame.received_at > CAPTURE_MAX_FRAME_AGE
                or frame.camera_revision != self.pipeline.camera_revision):
            return None, False, "等待相机新帧"
        return frame, request == loaded and loaded[1] == "preview", "相机实时画面"

    def update_hd_profile(self, frame):
        if frame is not None and frame.pixels.shape[:2] == GALLERY_RGB_PROFILE[:2][::-1]:
            self.hd_deadline = None
            self.hd_notice = ""
            return
        if self.hd_deadline is None:
            return
        profile, size, owned, _, _ = self.pipeline.rgb_status()
        if monotonic() >= self.hd_deadline or (self.hd_requested and profile != GALLERY_RGB_PROFILE):
            self.hd_deadline = None
            self.hd_notice = "高清未就绪"
        elif not self.hd_requested and owned and size and profile != GALLERY_RGB_PROFILE:
            self.hd_requested = self.pipeline.select_rgb_profile(GALLERY_RGB_PROFILE)

    def refresh(self, *_):
        if not self.isVisible():
            return
        frame, ready, video_status = self.current_frame()
        self.update_hd_profile(frame)
        if self.hd_deadline is not None:
            ready = False
            video_status = "等待高清 1280×960 新帧"
        elif self.hd_notice:
            video_status = f"{self.hd_notice} · {video_status}"
        if frame is not None:
            self.video.display(frame, None)
        elif self.video.frame is not None:
            video_status += " · 当前显示上一帧"
        if self.video_status.text() != video_status:
            self.video_status.setText(video_status)
        idle = self.worker is None and self.gallery_ok
        name = self.name.text().strip()
        count = self.template_counts.get(name, 0)
        eligible = bool(idle and name and count < MAX_TEMPLATES_PER_MEMBER)
        progress = f"已录入 {count} / {MAX_TEMPLATES_PER_MEMBER} 个模板" if name else ""
        if self.progress.text() != progress:
            self.progress.setText(progress)
        self.consent.setEnabled(eligible)
        self.enroll.setEnabled(bool(eligible and ready and self.consent.isChecked()
                                    and frame.sequence != self.last_submitted_sequence))
        self.end.setEnabled(idle and self.consent.isChecked())
        selected = self.members.currentItem() is not None
        self.use_selected.setEnabled(idle and selected)
        self.delete.setEnabled(idle and selected)

    def enroll_current(self):
        frame, ready, _ = self.current_frame()
        if (self.worker is not None or self.hd_deadline is not None or not self.gallery_ok
                or not ready or not self.consent.isChecked()):
            return
        name = self.name.text().strip()
        if (not name or self.template_counts.get(name, 0) >= MAX_TEMPLATES_PER_MEMBER
                or frame.sequence == self.last_submitted_sequence):
            return
        self.last_submitted_sequence = frame.sequence

        def enroll():
            try:
                count, added = self.gallery.enroll(frame.pixels, name, consent=True)
                if not added:
                    status = "该模板已存在，请稍换角度后再试"
                elif count >= MAX_TEMPLATES_PER_MEMBER:
                    status = f"已录入 · 共 {count} 个模板，已达上限"
                else:
                    status = f"已录入 · 共 {count} 个模板，可以换个角度继续录入"
            except Exception as exc:
                status = f"录入失败：{exc}"
            self.completed.emit(status)

        self.status.setText("正在比对并保存人脸模板")
        self.tabs.tabBar().setEnabled(False)
        self.name.setEnabled(False)
        self.consent.setEnabled(False)
        self.worker = Thread(target=enroll, name="face-enrollment")
        self.refresh()
        self.worker.start()

    def finish(self, status):
        self.shutdown()
        self.tabs.tabBar().setEnabled(True)
        self.name.setEnabled(True)
        self.reload()
        if self.gallery_ok:
            self.status.setText(status)

    def delete_selected(self):
        selected = self.members.currentItem()
        if selected is None or self.worker is not None or not self.gallery_ok:
            return
        member_id = selected.data(Qt.UserRole)
        dialog = QMessageBox(QMessageBox.Question, "删除人脸登记", "删除这条记录及该人员的全部模板？",
                             QMessageBox.Yes | QMessageBox.No, self)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setInformativeText(selected.text())
        dialog.setDefaultButton(QMessageBox.No)
        if dialog.exec_() != QMessageBox.Yes:
            return
        try:
            self.gallery.delete(member_id)
            if selected.data(Qt.UserRole + 1) == self.name.text().strip():
                self.consent.setChecked(False)
            status = "已删除登记"
        except (OSError, ValueError, KeyError, TypeError) as exc:
            status = f"删除失败：{exc}"
        self.reload()
        if self.gallery_ok:
            self.status.setText(status)

    def shutdown(self):
        if self.worker is not None:
            self.worker.join()
            self.worker = None

