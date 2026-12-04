"""Read and apply the two live Nav2 inflation radii independently."""

from concurrent.futures import Future
from math import isfinite
from threading import Thread
from time import monotonic

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from .obstacle_layers import INFLATION_PARAMETERS, costmap_node


SCOPES = {"global": "全局", "local": "局部"}
INFLATION_RADIUS = INFLATION_PARAMETERS[0]


def write_radius(scope, radius):
    from lifecycle_msgs.msg import State
    from lifecycle_msgs.srv import GetState
    from rcl_interfaces.msg import Parameter, ParameterType, ParameterValue
    from rcl_interfaces.srv import GetParameters, SetParametersAtomically
    import rclpy
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.signals import SignalHandlerOptions

    if scope not in SCOPES or not isfinite(radius) or radius < 0:
        raise ValueError("请输入有限的非负膨胀半径（米）")

    target = costmap_node(scope)
    context = Context()
    node = executor = None
    rclpy.init(args=[], context=context, signal_handler_options=SignalHandlerOptions.NO)
    try:
        node = rclpy.create_node("homeguard_inflation_settings", context=context,
                                 enable_rosout=False, start_parameter_services=False)
        executor = SingleThreadedExecutor(context=context)
        executor.add_node(node)

        def request(service, name, message):
            client = node.create_client(service, f"{target}/{name}")
            if not client.wait_for_service(timeout_sec=2.0):
                raise RuntimeError(f"{SCOPES[scope]}代价地图服务不可用")
            future = client.call_async(message)
            executor.spin_until_future_complete(future, timeout_sec=3.0)
            if not future.done():
                raise RuntimeError("参数服务响应超时，请查看当前值")
            return future.result()

        state = request(GetState, "get_state", GetState.Request())
        if state.current_state.id != State.PRIMARY_STATE_ACTIVE:
            raise RuntimeError(f"{SCOPES[scope]}代价地图尚未激活")
        value = ParameterValue(type=ParameterType.PARAMETER_DOUBLE, double_value=radius)
        param = Parameter(name=INFLATION_RADIUS, value=value)
        result = request(SetParametersAtomically, "set_parameters_atomically",
                         SetParametersAtomically.Request(parameters=[param])).result
        if not result.successful:
            raise RuntimeError(result.reason or "Nav2 拒绝了参数设置")
        values = request(GetParameters, "get_parameters", GetParameters.Request(names=[INFLATION_RADIUS])).values
        if len(values) != 1 or values[0].type != ParameterType.PARAMETER_DOUBLE or values[0].double_value != radius:
            raise RuntimeError("参数已提交，读回值未确认，请查看当前值")
        return values[0].double_value
    finally:
        if executor is not None:
            executor.shutdown()
        if node is not None:
            node.destroy_node()
        if context.ok():
            context.try_shutdown()


def apply_in_background(scope, radius, outcome):
    try:
        outcome.set_result(write_radius(scope, radius))
    except Exception as error:
        outcome.set_exception(error)


class InflationPanel(QWidget):
    def __init__(self, reader, armed):
        super().__init__()
        self.reader = reader
        self.armed = armed
        self.controls = {}
        self.pending = None
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.hide()
        row = QHBoxLayout()
        for scope, label in SCOPES.items():
            name = f"{label}膨胀半径"
            field = QLineEdit()
            field.setAccessibleName(name)
            field.setToolTip("单位为米。半径决定障碍物周围的膨胀覆盖范围。")
            button = QPushButton("应用")
            button.setAccessibleName(f"应用{name}")
            button.clicked.connect(lambda _checked=False, scope=scope: self.apply(scope))
            field.returnPressed.connect(button.click)
            field.setPlaceholderText("输入米数")
            current = QLabel(name)
            self.controls[scope] = field, button, current
            row.addWidget(current)
            row.addWidget(field, 1)
            row.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if self.pending is not None and self.pending[1].done():
            scope, outcome = self.pending
            self.pending = None
            try:
                applied = outcome.result()
                self.controls[scope][0].setText(f"{applied:.12g}")
                self.status.setText(f"{SCOPES[scope]}膨胀半径已应用：{applied:.12g} m")
            except Exception as error:
                self.status.setText(f"{SCOPES[scope]}膨胀半径：{error}")
            self.status.show()

        snapshot = self.reader.snapshot()
        ready = self.armed and snapshot.nav2_visible and monotonic() - snapshot.observed_at <= 1.0
        for scope, (field, button, current) in self.controls.items():
            settings = getattr(snapshot.obstacles, f"{scope}_inflation")
            value = f"{settings[0]:.6g} m" if ready and settings else "等待参数"
            current.setText(f"{SCOPES[scope]}膨胀半径 · {value}")
            available = bool(ready and settings and self.pending is None)
            field.setEnabled(available)
            button.setEnabled(available)

    def apply(self, scope):
        field, button, _ = self.controls[scope]
        if self.pending is not None or not button.isEnabled():
            return
        try:
            radius = float(field.text())
            if not isfinite(radius) or radius < 0:
                raise ValueError
        except ValueError:
            self.status.setText("请输入有限的非负膨胀半径（米）")
            self.status.show()
            return
        outcome = Future()
        self.pending = scope, outcome
        self.status.setText(f"正在应用{SCOPES[scope]}膨胀半径…")
        self.status.show()
        self.refresh()
        Thread(target=apply_in_background, args=(scope, radius, outcome),
               name="homeguard-inflation-setting", daemon=True).start()
