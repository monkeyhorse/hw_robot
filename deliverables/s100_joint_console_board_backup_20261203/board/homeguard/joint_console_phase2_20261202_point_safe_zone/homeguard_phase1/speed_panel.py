"""Adjust and read the live outbound and return navigation limits."""

from concurrent.futures import Future
from math import isfinite
from threading import Event, Thread

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .phase2_nav import Navigation


CONTROLLER = "/controller_server"
SPEED_PARAMETERS = ("FollowPath.vx_max", "FollowPath.vx_min",
                    "FollowPathReturn.vx_max", "FollowPathReturn.vx_min")
MIN_SPEED = 0.05
MAX_OUTBOUND_SPEED = 0.50
MAX_RETURN_SPEED = 0.50


def validate_speeds(outbound, returning, reverse):
    if not (isfinite(outbound) and MIN_SPEED <= outbound <= MAX_OUTBOUND_SPEED
            and isfinite(reverse) and MIN_SPEED <= reverse <= MAX_OUTBOUND_SPEED
            and isfinite(returning) and MIN_SPEED <= returning <= MAX_RETURN_SPEED):
        raise ValueError(f"去程前进和倒车速度须为 {MIN_SPEED:.2f}–{MAX_OUTBOUND_SPEED:.2f} m/s，"
                         f"返程速度须为 {MIN_SPEED:.2f}–{MAX_RETURN_SPEED:.2f} m/s")


def controller_speeds(requested=None):
    from lifecycle_msgs.msg import State
    from lifecycle_msgs.srv import GetState
    from rcl_interfaces.msg import Parameter, ParameterType, ParameterValue
    from rcl_interfaces.srv import GetParameters, SetParametersAtomically

    if requested is not None:
        validate_speeds(*requested)

    nav = Navigation(Event(), lambda *_args, **_kwargs: None)
    try:
        def request(service, name, message):
            client = nav.node.create_client(service, f"{CONTROLLER}/{name}")
            try:
                nav._wait(client.service_is_ready, 3, "导航控制器参数服务不可用")
                return nav._future(client.call_async(message), 3, "导航控制器响应超时，请刷新速度")
            finally:
                nav.node.destroy_client(client)

        state = request(GetState, "get_state", GetState.Request())
        if state.current_state.id != State.PRIMARY_STATE_ACTIVE:
            raise RuntimeError("导航控制器尚未激活")

        if requested is not None:
            nav.wait_stopped()
            if any(nav.active_goals.values()):
                raise RuntimeError("导航任务正在执行，请停稳并等待任务结束")
            outbound, returning, reverse = requested
            expected = (outbound, -reverse, returning, -returning)
            params = [Parameter(name=name, value=ParameterValue(type=ParameterType.PARAMETER_DOUBLE,
                                                               double_value=value))
                      for name, value in zip(SPEED_PARAMETERS, expected)]
            outcome = request(SetParametersAtomically, "set_parameters_atomically",
                              SetParametersAtomically.Request(parameters=params)).result
            if not outcome.successful:
                raise RuntimeError(outcome.reason or "Nav2 拒绝调整速度")

        result = request(GetParameters, "get_parameters", GetParameters.Request(names=list(SPEED_PARAMETERS)))
        if len(result.values) != len(SPEED_PARAMETERS) or any(
                item.type != ParameterType.PARAMETER_DOUBLE for item in result.values):
            raise RuntimeError("未读到两套导航控制器的速度参数")
        actual = tuple(item.double_value for item in result.values)
        if requested is not None and actual != expected:
            raise RuntimeError("速度已提交，读回值未确认，请刷新速度")
        return actual[0], actual[2], -actual[1]
    finally:
        nav.close()


def load_in_background(outcome, requested):
    try:
        outcome.set_result(controller_speeds(requested))
    except Exception as error:
        outcome.set_exception(error)


class SpeedPanel(QWidget):
    updating_changed = pyqtSignal()

    def __init__(self, armed):
        super().__init__()
        self.armed = armed
        self.available = False
        self.updating = False
        self.actual = None
        self.pending = None
        self.outbound = self.speed_field("去程前进上限", MAX_OUTBOUND_SPEED)
        self.reverse = self.speed_field("去程倒车上限", MAX_OUTBOUND_SPEED)
        self.returning = self.speed_field("返程速度上限", MAX_RETURN_SPEED)
        self.apply_button = QPushButton("应用速度")
        self.apply_button.clicked.connect(self.apply)
        self.read_button = QPushButton("刷新")
        self.read_button.setAccessibleName("刷新导航速度")
        self.read_button.clicked.connect(self.read)
        self.status = QLabel("等待读取导航速度")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)

        fields = QGridLayout()
        for column, (title, field) in enumerate((
                ("去程前进", self.outbound), ("去程倒车", self.reverse), ("返程", self.returning))):
            fields.addWidget(QLabel(title), 0, column)
            fields.addWidget(field, 1, column)
        buttons = QHBoxLayout()
        buttons.addWidget(self.apply_button)
        buttons.addWidget(self.read_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(fields)
        layout.addLayout(buttons)
        layout.addWidget(self.status)

        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.finish)
        self.refresh_buttons()

    def speed_field(self, name, maximum):
        field = QDoubleSpinBox()
        field.setAccessibleName(name)
        field.setToolTip(name + "，单位为米每秒")
        field.setDecimals(2)
        field.setRange(MIN_SPEED, maximum)
        field.setSingleStep(0.05)
        field.setSuffix(" m/s")
        field.setValue(maximum)
        return field

    def showEvent(self, event):
        super().showEvent(event)
        if self.actual is None:
            self.read()

    def set_available(self, available):
        self.available = available
        self.refresh_buttons()

    def refresh_buttons(self):
        ready = self.available and self.actual is not None and self.pending is None
        self.outbound.setEnabled(ready)
        self.reverse.setEnabled(ready)
        self.returning.setEnabled(ready)
        self.apply_button.setEnabled(ready)
        self.read_button.setEnabled(self.armed and self.pending is None)

    def read(self):
        if self.armed and self.pending is None:
            self.start_operation()

    def selected_speeds(self):
        return self.outbound.value(), self.returning.value(), self.reverse.value()

    def apply(self):
        if self.apply_button.isEnabled():
            self.start_operation(self.selected_speeds())

    def start_operation(self, requested=None):
        self.pending = outcome = Future()
        self.updating = requested is not None
        self.status.setText("正在应用速度…" if self.updating else "正在读取速度…")
        self.refresh_buttons()
        if self.updating:
            self.updating_changed.emit()
        self.timer.start()
        Thread(target=load_in_background, args=(outcome, requested),
               name="homeguard-navigation-speed", daemon=True).start()

    def finish(self):
        if not self.pending.done():
            return
        self.timer.stop()
        updating = self.updating
        outcome = self.pending
        self.pending = None
        self.updating = False
        try:
            self.actual = outcome.result()
            outbound, returning, reverse = self.actual
            self.reverse.setValue(reverse)
            self.outbound.setValue(outbound)
            self.returning.setValue(returning)
            self.status.setText(f"当前生效：去程前进 {outbound:.2f} m/s · 倒车 {reverse:.2f} m/s · 返程 {returning:.2f} m/s")
        except Exception as error:
            self.actual = None
            self.status.setText(f"速度设置：{error}")
        self.refresh_buttons()
        if updating:
            self.updating_changed.emit()
