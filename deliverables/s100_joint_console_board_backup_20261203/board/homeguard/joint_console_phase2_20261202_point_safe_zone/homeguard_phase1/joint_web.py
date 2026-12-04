"""Serve an independent browser dashboard and an on-demand Qt mirror."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import parse_qs

from PyQt5 import sip
from PyQt5.QtCore import QBuffer, QEvent, QIODevice, QObject, QPoint, QPointF, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPixmap, QWheelEvent
from PyQt5.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QPlainTextEdit, QTextEdit

from .mobile_faces_http import FACES_PATH, MobileFaces, serve_faces
from .rgb_web_stream import DRIVE_VIEW, MONITOR_VIEW, RgbWebStream
from .mobile_operations_http import OPERATIONS_PATH, OperationsBridge, serve_operations
from .web_dashboard import Dashboard, validate_command
from .web_mapping import DIRECTIONS, MappingDrive
from .web_network import bind_to_device
from .remote_gateway_auth import GATEWAY_PORT, gateway_peer
from .web_manual import WebManual
from .web_patrol_map import read_patrol_map
from .web_x11 import X11Frames, X11Pointer


WEB = Path(__file__).with_name("web")
REPORTS = Path.home() / "homeguard/missions"
DRIVE_PATH = "/api/drive"
DRIVE_STATUS_PATH = "/api/drive/status"
MIRROR_IDLE = 3.0
WEB_CSP = "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'"
REPORT_CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/console.js": ("console.js", "text/javascript; charset=utf-8")}
KEYS = {name: getattr(Qt, "Key_" + key) for name, key in {
    "ArrowLeft": "Left", "ArrowRight": "Right", "ArrowUp": "Up", "ArrowDown": "Down",
    "Tab": "Tab", "Enter": "Return", "Backspace": "Backspace", "Delete": "Delete",
    "Home": "Home", "End": "End", "PageUp": "PageUp", "PageDown": "PageDown",
}.items()}
BUTTONS = (Qt.LeftButton, Qt.MiddleButton, Qt.RightButton)
POINTER_TYPES = {"down": QEvent.MouseButtonPress, "up": QEvent.MouseButtonRelease,
                 "move": QEvent.MouseMove, "double": QEvent.MouseButtonDblClick}


def local_host(value, port):
    return value in {f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}"}


def validate_action(data):
    if not isinstance(data, dict):
        return False
    def integer(name, low, high):
        value = data.get(name)
        return type(value) is int and low <= value <= high

    kind = data.get("kind")
    if not isinstance(kind, str):
        return False
    if kind in ("wake", "console", "mapping"):
        return True
    if kind == "close_dialog":
        return integer("frame", 0, 10**9)
    if kind == "drive":
        direction = data.get("direction")
        return isinstance(direction, str) and direction in DIRECTIONS
    if kind == "tab":
        return integer("index", 0, 15) and integer("frame", 0, 10**9)
    if not integer("frame", 0, 10**9):
        return False
    if kind == "text":
        string = data.get("value")
        return isinstance(string, str) and 0 < len(string) <= 512 and string.isprintable()
    if kind == "key":
        key = data.get("key")
        return isinstance(key, str) and key in KEYS and integer("modifiers", 0, 1)
    if kind not in POINTER_TYPES and kind != "wheel":
        return False
    return (integer("x", 0, 10000) and integer("y", 0, 10000) and integer("button", 0, 2)
            and integer("buttons", 0, 7) and integer("modifiers", 0, 3)
            and (kind != "wheel" or integer("delta", -480, 480)))


class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, bridge, port, host, interface=None, *, gateway_link=False):
        if host == "0.0.0.0" or (interface is None and host != "127.0.0.1"):
            raise OSError("局域网网页必须绑定 RTL8188EE 接口及其 IPv4 地址")
        self.bridge = bridge
        self.interface = interface
        self.gateway_link = gateway_link
        self.display_host = host
        bind_host = "0.0.0.0" if interface else host
        super().__init__((bind_host, port), Handler)

    def server_bind(self):
        if self.interface is not None:
            bind_to_device(self.socket, self.interface)
        super().server_bind()

    def browser_urls(self):
        host, port = self.server_address
        return (f"http://{self.display_host if self.interface else host}:{port}/",)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def reply(self, code, body=b"", content_type="application/json; charset=utf-8", frame=None, *, csp=WEB_CSP):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        if code != 204:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", csp)
        if self.close_connection:
            self.send_header("Connection", "close")
        if frame is not None:
            self.send_header("X-Homeguard-Frame", str(frame))
        self.end_headers()
        if body:
            try:
                self.wfile.write(body)
            except (ConnectionError, TimeoutError):
                return False
        return True

    def json(self, response, status=200):
        self.reply(status, json.dumps(response, ensure_ascii=False).encode("utf-8"))

    def trusted_host(self):
        host = self.headers.get("Host")
        address, port = self.connection.getsockname()
        if address == "127.0.0.1":
            return local_host(host, port)
        return host == f"{address}:{port}"

    def trusted_token(self, bridge):
        return compare_digest(self.headers.get("X-Homeguard-Token", "").encode(), bridge.token.encode())

    def local_drive_source(self, controller, same_origin):
        address, port = self.connection.getsockname()
        return port == 8086 and controller.local_drive_source(
            self.headers, same_origin, self.client_address[0], address, getattr(self.server, "interface", None))

    def allow_gateway(self):
        try:
            self.gateway_peer = gateway_peer(self, self.server.bridge.manual_drive)
            if getattr(self.server, "gateway_link", False) and not self.gateway_peer:
                path = self.path.partition("?")[0]
                if self.command != "GET" or not (path in {"/api/dashboard", "/api/patrol-map", "/api/camera"}
                                                     or path.startswith(("/api/missions/", "/reports/"))):
                    raise ValueError("Unsupported forwarding route")
            return True
        except ValueError:
            self.close_connection = True
            self.reply(403)
            return False

    def do_GET(self):
        if not self.allow_gateway():
            return
        if self.path.partition("?")[0] == FACES_PATH:
            serve_faces(self, self.server.bridge)
            return
        if not self.trusted_host():
            self.reply(403)
            return
        if self.path in ASSETS:
            filename, media = ASSETS[self.path]
            try:
                root = WEB.resolve()
                asset = (root / filename).resolve(strict=True)
                if not asset.is_relative_to(root) or not asset.is_file():
                    self.reply(404)
                    return
                contents = asset.read_bytes()
            except (OSError, RuntimeError):
                self.reply(404)
                return
            self.reply(200, contents, media)
            return
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.reply(403)
            return
        bridge = self.server.bridge
        path, _, query = self.path.partition("?")
        manual = getattr(bridge, "manual_drive", None)
        if path == OPERATIONS_PATH:
            serve_operations(self, bridge)
            return
        if path == "/api/dashboard":
            self.json(bridge.read_dashboard())
        elif path == DRIVE_STATUS_PATH:
            origin = "http://" + self.headers.get("Host", "")
            source = self.headers.get("Origin")
            same_origin = source == origin or (source is None and (
                self.headers.get("Sec-Fetch-Site") == "same-origin"
                or self.headers.get("Referer", "").startswith(origin + "/")))
            local_access = self.local_drive_source(manual, same_origin)
            result = manual.status(self.gateway_peer or self.client_address[0], local_access=local_access)
            if self.gateway_peer:
                result["access_mode"] = "remote_account"
            elif local_access:
                result["access_mode"] = "local_network"
            result["paired"] = self.trusted_token(bridge) and (bool(self.gateway_peer) or local_access or manual.authorized(self.headers, same_origin))
            self.json(result)
        elif path == "/api/patrol-map":
            self.json(read_patrol_map(bridge.dashboard, parse_qs(query).get("known", [""])[0]))
        elif path == "/api/camera":
            params = parse_qs(query)
            after = params.get("after", ["0"])[0]
            views = params.get("view", [MONITOR_VIEW])
            if not re.fullmatch(r"[0-9]{1,12}", after) or len(views) != 1 or views[0] not in (MONITOR_VIEW, DRIVE_VIEW):
                self.reply(400)
                return
            result = bridge.camera.get_jpeg(views[0])
            if result is None or int(after) == result[1]:
                self.reply(204)
            else:
                jpeg, sequence = result
                offered_at = manual.clock() if manual is not None else None
                if self.reply(200, jpeg, "image/jpeg", frame=sequence) and manual is not None:
                    manual.record_preview(self.gateway_peer or self.client_address[0], sequence, offered_at)
        elif path == "/api/state":
            self.json(bridge.read_state())
        elif path == "/api/frame":
            frame, sequence = bridge.read_frame()
            self.reply(200 if frame else 204, frame, "image/jpeg", frame=sequence)
        elif path.startswith("/api/missions/"):
            identifier, _, view = path.removeprefix("/api/missions/").partition("/")
            if view == "detail":
                result = bridge.dashboard.mission_detail(identifier)
            elif view == "photos":
                result = bridge.dashboard.mission_photos(identifier)
            else:
                result = None
            if result is None:
                self.json({"error": "巡检报告不存在"}, 404)
            else:
                self.json(result)
        elif path.startswith("/reports/"):
            identifier, _, asset = path.removeprefix("/reports/").partition("/")
            report = bridge.dashboard.report_path(identifier, asset)
            try:
                contents = report.read_bytes() if report is not None else None
            except OSError:
                contents = None
            if contents is None:
                self.reply(404)
            else:
                media = "text/html; charset=utf-8" if asset == "report.html" else "image/jpeg"
                self.reply(200, contents, media, csp=REPORT_CSP)
        else:
            self.reply(404)

    def do_POST(self):
        if not self.allow_gateway():
            return
        bridge = self.server.bridge
        if self.path.partition("?")[0] == FACES_PATH:
            serve_faces(self, bridge, write=True)
            return
        origin = "http://" + self.headers.get("Host", "")
        manual = self.path == DRIVE_PATH
        same_origin = self.headers.get("Origin") == origin
        if not self.trusted_host() or not self.trusted_token(bridge):
            self.close_connection = True
            self.reply(403)
            return
        if self.path == OPERATIONS_PATH:
            serve_operations(self, bridge, write=True)
            return
        allowed_origin = same_origin
        if manual:
            controller = bridge.manual_drive
            allowed_origin = (bool(self.gateway_peer) or self.local_drive_source(controller, same_origin)
                              or controller.authorized(self.headers, same_origin))
        if not allowed_origin:
            self.close_connection = True
            self.reply(403)
            return
        dashboard = self.path == "/api/dashboard/action"
        if not (dashboard or manual or self.path == "/api/action"):
            self.close_connection = True
            self.reply(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < length <= 4096:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            validator = validate_command if dashboard else validate_action
            if not (isinstance(data, dict) if manual else validator(data)):
                raise ValueError
        except (ValueError, UnicodeError):
            self.close_connection = True
            self.json({"error": "操作参数无效"}, 400)
            return
        if manual:
            status, result = bridge.manual_drive.command(self.gateway_peer or self.client_address[0], data)
            self.json(result, status)
        elif dashboard:
            status, result = bridge.request_dashboard(data)
            self.json(result, status)
        elif not bridge.enqueue(data):
            self.json({"error": "控制台繁忙，请重试"}, 429)
        else:
            self.reply(202)


class WebConsole(QObject):
    action = pyqtSignal(object)
    dashboard_action = pyqtSignal(object)

    def __init__(self, window, port=8086, *, host="127.0.0.1", interface=None, reports_root=REPORTS):
        super().__init__(window)
        self.window = window
        self.token = token_urlsafe(32)
        self.lock = Lock()
        self.manual_drive = WebManual()
        self.frame = b""
        self.sequence = 0
        self.state = {"token": self.token, "tabs": [], "frame": 0, "available": False, "mapping": False}
        self.last_mirror = 0.0
        self.last_dashboard = 0.0
        self.queued = 0
        self.closed = False
        self.drive_stopped_at = 0.0
        self.layout_key = None
        self.surfaces = []
        self.shown_dialog = None
        self.target = None
        self.mapping_id = None
        self.mapping_surface = False
        self.dashboard = Dashboard(window, self.token, reports_root)
        self.mobile_operations_api = OperationsBridge(window, self.dashboard)
        self.mobile_faces_api = MobileFaces(window, self.dashboard.panel)
        self.mirror_blocked = self.dashboard.panel is not None and self.dashboard.panel.worker is not None
        self.server = ConsoleServer(self, port, host, interface)
        self.gateway_server = None
        if interface and port == 8086:
            try:
                self.gateway_server = ConsoleServer(self, GATEWAY_PORT, "127.0.0.1", gateway_link=True)
            except OSError:
                self.server.server_close()
                raise
        self.camera = RgbWebStream(self.camera_sample, max_fps=15, max_width=None, overlay=True)
        window.pipeline.web_frame_demand = lambda: self.camera.active() or self.mobile_faces_api.camera_active()
        self.drive = MappingDrive()
        self.foreign_frames = X11Frames(self)
        self.x11 = None
        self.action.connect(self.perform, Qt.QueuedConnection)
        self.dashboard_action.connect(self.perform_dashboard, Qt.QueuedConnection)
        if self.dashboard.panel is not None:
            self.dashboard.panel.activity_changed.connect(self.mission_changed)
        Thread(target=self.server.serve_forever, name="homeguard-web", daemon=True).start()
        if self.gateway_server is not None:
            Thread(target=self.gateway_server.serve_forever, name="homeguard-gateway-link", daemon=True).start()
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.capture)
        self.timer.timeout.connect(self.refresh_dashboard)
        self.timer.start()
        QApplication.instance().aboutToQuit.connect(self.close)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.mobile_operations_api.close()
        self.mobile_faces_api.close()
        if self.dashboard.panel is not None:
            self.dashboard.panel.activity_changed.disconnect(self.mission_changed)
        self.window.pipeline.web_frame_demand = None
        self.camera.close()
        self.drive.close()
        self.foreign_frames.close()
        self.server.shutdown()
        self.server.server_close()
        if self.gateway_server is not None:
            self.gateway_server.shutdown()
            self.gateway_server.server_close()
        if self.x11:
            self.x11.close()

    def read_state(self):
        with self.lock:
            return dict(self.state)

    def read_frame(self):
        with self.lock:
            if self.mirror_blocked or self.closed:
                return b"", self.state["frame"]
            self.last_mirror = monotonic()
            return self.frame, self.state["frame"]

    def read_dashboard(self):
        self.last_dashboard = monotonic()
        return {**self.dashboard.state, "reports": self.dashboard.reports()}

    def camera_sample(self):
        panel = self.dashboard.panel
        if panel is not None and panel.worker is not None:
            _, latest = panel.preview.task_preview
            if latest is not None and monotonic() - latest[0].received_at <= .8:
                return latest
        frame, _, _, result, *_ = self.window.pipeline.snapshot()
        if frame is not None and result is not None and result[0] == frame.received_at:
            return frame, result[1]
        return frame, None

    def refresh_dashboard(self):
        if monotonic() - self.last_dashboard < MIRROR_IDLE:
            self.dashboard.refresh()

    def request_dashboard(self, command):
        with self.lock:
            if self.closed or self.queued >= 12:
                return 429, {"error": "控制台繁忙，请重试"}
            self.queued += 1
        finished, result = Event(), {}
        self.dashboard_action.emit((monotonic() + 1.5, command, finished, result))
        if not finished.wait(2):
            return 409, {"error": "车端操作超时，请查看当前任务状态"}
        return (409 if "error" in result else 200), result

    def perform_dashboard(self, pending):
        deadline, command, finished, result = pending
        with self.lock:
            self.queued -= 1
        try:
            if self.closed or monotonic() >= deadline:
                raise ValueError("车端操作超时，请重试")
            self.dashboard.execute(command)
            result["ok"] = True
        except (OSError, RuntimeError, ValueError) as error:
            result["error"] = str(error)
        finally:
            finished.set()
        self.refresh_dashboard()

    def mission_changed(self):
        active = self.dashboard.panel.worker is not None
        with self.lock:
            self.mirror_blocked = active
            if active:
                self.last_mirror = 0.0
        if active:
            self.manual_drive.yield_to_auto()
            self.clear_mirror()
        self.refresh_dashboard()

    def clear_mirror(self):
        self.surfaces = []
        self.target = self.shown_dialog = None
        self.layout_key = None
        self.mapping_surface = False
        self.drive.renew("stop")
        with self.lock:
            self.drive_stopped_at = monotonic()
            self.state = {**self.state, "available": False, "mapping_drive": False,
                          "mapping_view": False, "dialog_open": False}
            self.frame = b""

    def enqueue(self, data):
        received = monotonic()
        with self.lock:
            if data["kind"] == "drive":
                if data["direction"] == "stop":
                    self.drive_stopped_at = received
                    self.drive.renew("stop")
                    return True
                data["received"] = received
            if (self.closed or self.mirror_blocked or self.queued >= 12
                    or received - self.last_mirror > MIRROR_IDLE):
                return False
            self.queued += 1
        self.action.emit(data)
        return True

    def belongs(self, widget, owner=None):
        owner = self.window if owner is None else owner
        while widget is not None:
            if widget is owner:
                return True
            widget = widget.parentWidget()
        return False

    def visible_dialog(self):
        if QApplication.activePopupWidget() is not None:
            return None
        modal = QApplication.activeModalWidget()
        if modal is not None:
            return modal if isinstance(modal, QDialog) and self.belongs(modal) else None
        return next((widget for widget, _, _ in reversed(self.surfaces)
                     if isinstance(widget, QDialog) and widget.isVisible() and self.belongs(widget)), None)

    def rviz_window(self):
        rviz = getattr(self.window, "rviz", None)
        if rviz is not None and rviz.isVisible() and rviz.container is not None and rviz.container.attached:
            return rviz.container, rviz.window_id
        return None, None

    def mapping_window(self):
        from subprocess import DEVNULL, SubprocessError, check_output

        if not getattr(self.window, "site_mapping", None) or not self.window.site_mapping.isVisible():
            return None
        try:
            pid = int(check_output(["systemctl", "--user", "show", "homeguard-site-mapping-rviz.service",
                                    "-p", "MainPID", "--value"], stderr=DEVNULL, timeout=.3))
            if pid <= 1:
                return None
            listing = check_output(["xprop", "-root", "_NET_CLIENT_LIST"], stderr=DEVNULL, text=True, timeout=.3)
            for identifier in re.findall(r"0x[0-9a-fA-F]+", listing):
                props = check_output(["xprop", "-id", identifier, "_NET_WM_PID", "_NET_WM_NAME"], stderr=DEVNULL,
                                     text=True, timeout=.3)
                if "HOMEGUARD 现场建图" in props and re.search(rf"_NET_WM_PID.*=\s*{pid}\s*$", props, re.M):
                    return int(identifier, 16)
        except (OSError, ValueError, SubprocessError):
            pass
        return None

    def mapping_ready(self):
        panel = getattr(self.window, "site_mapping", None)
        return bool(panel and panel.isVisible() and not panel.operation and panel.buttons["keyboard"].isEnabled()
                    and not QApplication.activeModalWidget())

    def snapshot(self):
        window = self.window
        if not window.isVisible() or window.isMinimized():
            return QPixmap(), []
        gallery = getattr(window, "face_gallery", None)
        if gallery is not None and gallery.isVisible():
            return QPixmap(), []
        popup = QApplication.activePopupWidget()
        modal = QApplication.activeModalWidget()
        origin = window.mapToGlobal(QPoint())
        if self.mapping_surface and self.mapping_id and not (modal and self.belongs(modal)):
            frame = self.foreign_frames.frame(self.mapping_id)
            if not frame.isNull():
                ratio = window.devicePixelRatioF()
                size = QSize(round(frame.width() / ratio), round(frame.height() / ratio))
                return frame, [(None, QRect(QPoint(), size), self.mapping_id)]
        frame = window.grab()
        surfaces = [(window, window.rect(), None)]
        painter = QPainter(frame)
        host, identifier = self.rviz_window()
        if identifier:
            position = host.mapToGlobal(QPoint()) - origin
            bounds = QRect(position, host.size())
            rviz_frame = self.foreign_frames.frame(identifier)
            if not rviz_frame.isNull():
                painter.drawPixmap(bounds, rviz_frame, rviz_frame.rect())
                surfaces.append((host, bounds, identifier))
        dialogs = [item for item in QApplication.topLevelWidgets()
                   if item not in (window, modal, popup) and item.isVisible() and self.belongs(item)]
        for child in (*dialogs, modal, popup):
            if child is None or child is window or not child.isVisible() or not self.belongs(child):
                continue
            if gallery is not None and self.belongs(child, gallery):
                continue
            position = child.mapToGlobal(QPoint()) - origin
            painter.fillRect(QRect(position, child.size()).adjusted(-2, -2, 2, 2), QColor("#192638"))
            painter.drawPixmap(position, child.grab())
            surfaces.append((child, QRect(position, child.size()), None))
        painter.end()
        return frame, surfaces

    def capture(self):
        if self.mirror_blocked or monotonic() - self.last_mirror > MIRROR_IDLE:
            if self.surfaces or self.frame:
                self.clear_mirror()
            return
        pages = self.window.pages
        if monotonic() >= getattr(self, "mapping_checked", 0):
            self.mapping_id = self.mapping_window()
            self.mapping_checked = monotonic() + 2
        if not self.mapping_id:
            self.mapping_surface = False
        frame, surfaces = self.snapshot()
        key = (pages.currentIndex(), tuple((id(widget), rect.getRect(), identifier) for widget, rect, identifier in surfaces))
        if key != self.layout_key:
            self.layout_key = key
            self.sequence += 1
        self.surfaces = surfaces
        dialog = self.visible_dialog()
        self.shown_dialog = dialog if any(widget is dialog for widget, _, _ in surfaces) else None
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        if not frame.isNull():
            frame.save(buffer, "JPEG", 78)
        state = {"token": self.token, "frame": self.sequence, "current": pages.currentIndex(),
                 "available": bool(surfaces), "mapping": bool(self.mapping_id), "mapping_view": self.mapping_surface,
                 "dialog_open": self.shown_dialog is not None,
                 "mapping_drive": self.mapping_ready(),
                 "tabs": [{"title": pages.tabText(index), "enabled": pages.isTabEnabled(index) and pages.tabBar().isEnabled()}
                          for index in range(pages.count())]}
        with self.lock:
            self.state = state
            self.frame = bytes(buffer.data())

    def perform(self, data):
        with self.lock:
            self.queued -= 1
        try:
            self.dispatch(data)
        except (RuntimeError, OSError, OverflowError) as exc:
            print(f"HOMEGUARD_WEB input: {exc}", flush=True)

    def dispatch(self, data):
        if self.closed or self.mirror_blocked or monotonic() - self.last_mirror > MIRROR_IDLE:
            return
        kind = data["kind"]
        if kind == "drive":
            received = data["received"]
            if self.drive_stopped_at < received and monotonic() - received < .16 and self.mapping_ready():
                self.drive.renew(data["direction"])
            return
        if kind != "move":
            self.drive.renew("stop")
        if kind == "wake":
            self.window.reopen()
            return
        if kind in ("console", "mapping"):
            self.mapping_surface = kind == "mapping" and bool(self.mapping_id)
            return
        if data["frame"] != self.sequence or not self.surfaces:
            return
        if kind == "close_dialog":
            dialog = self.visible_dialog()
            if dialog is not None and dialog is self.shown_dialog:
                dialog.close()
            return
        modal = QApplication.activeModalWidget()
        popup = QApplication.activePopupWidget()
        if kind == "tab":
            pages = self.window.pages
            index = data["index"]
            if not modal and not popup and index < pages.count() and pages.isTabEnabled(index) and pages.tabBar().isEnabled():
                self.mapping_surface = False
                pages.setCurrentIndex(index)
            return
        if kind in ("text", "key"):
            widget = QApplication.focusWidget()
            if not self.belongs(widget) or (modal is not None and widget.window() is not modal):
                return
            if kind == "text" and isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit)):
                if not widget.isReadOnly() and widget.isEnabled():
                    widget.insert(data["value"]) if isinstance(widget, QLineEdit) else widget.insertPlainText(data["value"])
            if kind == "key":
                mods = Qt.ShiftModifier if data["modifiers"] else Qt.NoModifier
                for operation in (QEvent.KeyPress, QEvent.KeyRelease):
                    QApplication.sendEvent(widget, QKeyEvent(operation, KEYS[data["key"]], mods))
            return
        rect = self.surfaces[0][1]
        point = QPoint(min(rect.width() - 1, data["x"] * rect.width() // 10000),
                       min(rect.height() - 1, data["y"] * rect.height() // 10000))
        candidates = (item for item in reversed(self.surfaces) if item[1].contains(point))
        surface = next(candidates, None)
        if surface is None:
            return
        owner, bounds, foreign = surface
        if (modal and owner is not modal and not (owner and modal.isAncestorOf(owner))) or (popup and owner is not popup):
            if kind == "down" and popup and self.belongs(popup):
                popup.close()
            return
        if foreign:
            if self.x11 is None:
                self.x11 = X11Pointer()
            relative = point - bounds.topLeft()
            ratio = self.window.devicePixelRatioF()
            call = (foreign, round(relative.x() * ratio), round(relative.y() * ratio))
            if kind == "double":
                self.x11.send(*call, "down", data["button"], data["buttons"], data["modifiers"])
                kind = "up"
            self.x11.send(*call, kind, data["button"], data["buttons"], data["modifiers"], data.get("delta", 0))
            return
        position = owner.mapToGlobal(point - bounds.topLeft())
        if owner is popup and kind in ("down", "up"):
            combo = popup.parentWidget()
            if isinstance(combo, QComboBox):
                view = combo.view()
                index = view.indexAt(view.viewport().mapFromGlobal(position))
                if index.isValid() and index.flags() & Qt.ItemIsEnabled and data["button"] == 0 and kind == "up":
                    combo.setCurrentIndex(index.row())
                    combo.hidePopup()
                    combo.activated[int].emit(index.row())
                return
        hit = owner.childAt(owner.mapFromGlobal(position)) or owner
        if kind in ("up", "move") and self.target is not None and not sip.isdeleted(self.target):
            if self.target.window() is owner:
                hit = self.target
        if kind == "down":
            self.target = hit
            focus = hit
            while focus is not owner and not (focus.focusPolicy() & Qt.ClickFocus):
                focus = focus.parentWidget()
            focus.setFocus(Qt.MouseFocusReason)
        elif kind == "up":
            self.target = None
        local = QPointF(hit.mapFromGlobal(position))
        screen = QPointF(position)
        modifiers = Qt.KeyboardModifiers((int(Qt.ShiftModifier) if data["modifiers"] & 1 else 0)
                                         | (int(Qt.ControlModifier) if data["modifiers"] & 2 else 0))
        buttons = Qt.MouseButtons(data["buttons"])
        if kind == "wheel":
            event = QWheelEvent(local, screen, QPoint(), QPoint(0, data["delta"]), buttons, modifiers, Qt.NoScrollPhase, False)
        else:
            button = Qt.NoButton if kind == "move" else BUTTONS[data["button"]]
            event = QMouseEvent(POINTER_TYPES[kind], local, screen, button, buttons, modifiers)
        QApplication.sendEvent(hit, event)
