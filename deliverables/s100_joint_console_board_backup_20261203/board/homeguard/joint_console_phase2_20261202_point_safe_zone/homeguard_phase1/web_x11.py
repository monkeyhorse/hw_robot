"""Send pointer events to a selected RViz window without moving the desktop pointer."""

from ctypes import CDLL, Structure, c_char_p, c_int, c_int16, c_uint8, c_uint32, c_void_p
from struct import pack, unpack_from
from time import monotonic

from PyQt5.QtCore import QObject, QProcess
from PyQt5.QtGui import QPixmap


class X11Frames(QObject):
    """Capture only the selected X11 child, whose OpenGL pixels Qt cannot grab."""

    def __init__(self, parent):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.finished.connect(self.finished)
        self.request = None
        self.cached = None
        self.pixmap = QPixmap()
        self.next_capture = 0.0

    def frame(self, identifier):
        if self.process.state() == QProcess.NotRunning and monotonic() >= self.next_capture:
            self.request = identifier
            self.next_capture = monotonic() + 0.33
            self.process.start("/usr/bin/timeout", ["2", "/usr/bin/import", "-silent", "-window", hex(identifier),
                                                    "-quality", "86", "jpeg:-"])
        return self.pixmap if self.cached == identifier else QPixmap()

    def finished(self, code, _status):
        data = bytes(self.process.readAllStandardOutput())
        self.process.readAllStandardError()
        if code == 0:
            frame = QPixmap()
            if frame.loadFromData(data, "JPEG"):
                self.cached, self.pixmap = self.request, frame

    def close(self):
        if self.process.state() != QProcess.NotRunning:
            self.process.kill()
            self.process.waitForFinished(500)


class Cookie(Structure):
    _fields_ = [("sequence", c_uint32)]


class X11Pointer:
    def __init__(self):
        self.xcb = CDLL("libxcb.so.1")
        self.free = CDLL(None).free
        self.free.argtypes = [c_void_p]
        self.free.restype = None
        signatures = {
            "connect": (c_void_p, (c_char_p, c_void_p)),
            "connection_has_error": (c_int, (c_void_p,)),
            "get_geometry": (Cookie, (c_void_p, c_uint32)),
            "get_geometry_reply": (c_void_p, (c_void_p, Cookie, c_void_p)),
            "translate_coordinates": (Cookie, (c_void_p, c_uint32, c_uint32, c_int16, c_int16)),
            "translate_coordinates_reply": (c_void_p, (c_void_p, Cookie, c_void_p)),
            "send_event": (Cookie, (c_void_p, c_uint8, c_uint32, c_uint32, c_void_p)),
            "flush": (c_int, (c_void_p,)),
            "disconnect": (None, (c_void_p,)),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(self.xcb, "xcb_" + name)
            function.restype, function.argtypes = result, arguments
        self.connection = self.xcb.xcb_connect(None, None)
        self.grab = None
        if not self.connection or self.xcb.xcb_connection_has_error(self.connection):
            self.close()
            raise OSError("无法连接 RViz 窗口")

    def close(self):
        if self.connection:
            self.xcb.xcb_disconnect(self.connection)
            self.connection = None

    def reply(self, method, *arguments):
        from ctypes import string_at

        call = getattr(self.xcb, "xcb_" + method)
        receive = getattr(self.xcb, f"xcb_{method}_reply")
        reply = receive(self.connection, call(self.connection, *arguments), None)
        if not reply:
            return None
        try:
            return string_at(reply, 32)
        finally:
            self.free(reply)

    def translate(self, source, target, x, y):
        data = self.reply("translate_coordinates", source, target, x, y)
        return unpack_from("=Ihh", data, 8) if data and data[1] else None

    def send(self, window, x, y, kind, button=0, buttons=0, modifiers=0, delta=0):
        geometry = self.reply("get_geometry", window)
        if not geometry:
            return
        root, = unpack_from("=I", geometry, 8)
        coordinates = self.translate(window, root, x, y)
        if coordinates is None:
            return
        _, root_x, root_y = coordinates
        target = window
        if self.grab and self.grab[0] == window and kind in ("move", "up"):
            target = self.grab[1]
            coordinates = self.translate(window, target, x, y)
            if coordinates is None:
                self.grab = None
                return
            _, x, y = coordinates
        else:
            for _ in range(12):
                layer = self.translate(target, target, x, y)
                if layer is None or not layer[0]:
                    break
                child = layer[0]
                child_coordinates = self.translate(target, child, x, y)
                if child_coordinates is None:
                    break
                _, x, y = child_coordinates
                target = child
        if kind == "down":
            self.grab = (window, target)
        if kind == "up" and not buttons:
            self.grab = None
        state = ((1 if modifiers & 1 else 0) | (4 if modifiers & 2 else 0)
                 | (256 if buttons & 1 else 0) | (1024 if buttons & 2 else 0)
                 | (512 if buttons & 4 else 0))
        xbutton = (1, 2, 3)[button]
        if kind == "wheel":
            wheel = 4 if delta > 0 else 5
            events = ((4, wheel, 1 << 2), (5, wheel, 1 << 3))
        elif kind == "down":
            events = ((4, xbutton, 1 << 2),)
        elif kind == "up":
            events = ((5, xbutton, 1 << 3),)
        else:
            events = ((6, 0, (1 << 6) | (1 << 13)),)
        for operation, detail, mask in events:
            data = pack("=BBHIIIIhhhhHBB", operation, detail, 0, 0, root, target, 0,
                        root_x, root_y, x, y, state, 1, 0)
            self.xcb.xcb_send_event(self.connection, 1, target, mask, data)
        self.xcb.xcb_flush(self.connection)
