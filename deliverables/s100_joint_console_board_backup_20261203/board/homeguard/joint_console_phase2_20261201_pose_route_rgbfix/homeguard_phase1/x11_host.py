"""Reparent one external X11 window to a native Qt widget on XWayland."""

from ctypes import CDLL, Structure, c_char_p, c_int, c_int16, c_uint16, c_uint32, c_void_p

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QWidget


class Cookie(Structure):
    _fields_ = [("sequence", c_uint32)]


class X11Host(QWidget):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setFocusPolicy(Qt.StrongFocus)
        self.window_id = window
        self.connection = None
        self.attached = False
        self.xcb = CDLL("libxcb.so.1")
        self.free = CDLL(None).free
        self.free.argtypes = [c_void_p]
        definitions = {
            "connect": (c_void_p, (c_char_p, c_void_p)),
            "connection_has_error": (c_int, (c_void_p,)),
            "reparent_window_checked": (Cookie, (c_void_p, c_uint32, c_uint32, c_int16, c_int16)),
            "change_window_attributes_checked": (Cookie, (c_void_p, c_uint32, c_uint32, c_void_p)),
            "configure_window_checked": (Cookie, (c_void_p, c_uint32, c_uint16, c_void_p)),
            "map_window_checked": (Cookie, (c_void_p, c_uint32)),
            "unmap_window_checked": (Cookie, (c_void_p, c_uint32)),
            "request_check": (c_void_p, (c_void_p, Cookie)),
            "disconnect": (None, (c_void_p,)),
        }
        for name, (result, arguments) in definitions.items():
            function = getattr(self.xcb, f"xcb_{name}")
            function.restype, function.argtypes = result, arguments
        self.connection = self.xcb.xcb_connect(None, None)
        if not self.connection or self.xcb.xcb_connection_has_error(self.connection):
            self.detach()
            raise OSError("cannot connect to XWayland")

    def request(self, cookie):
        error = self.xcb.xcb_request_check(self.connection, cookie)
        if error:
            self.free(error)
            return False
        return True

    def attach(self):
        container = int(self.winId())
        self.attached = (self.request(self.xcb.xcb_reparent_window_checked(
            self.connection, self.window_id, container, 0, 0)) and self.fit()
            and self.request(self.xcb.xcb_map_window_checked(self.connection, self.window_id)))
        return self.attached

    def release_from_manager(self):
        # Let Mutter stop managing the old top-level window before mapping it as a child.
        override = (c_uint32 * 1)(1)
        return (self.request(self.xcb.xcb_unmap_window_checked(self.connection, self.window_id))
                and self.request(self.xcb.xcb_change_window_attributes_checked(
                    self.connection, self.window_id, 1 << 9, override)))

    def fit(self):
        size = self.devicePixelRatioF()
        values = (c_uint32 * 2)(max(1, round(self.width() * size)), max(1, round(self.height() * size)))
        # XCB_CONFIG_WINDOW_WIDTH | XCB_CONFIG_WINDOW_HEIGHT.
        return self.request(self.xcb.xcb_configure_window_checked(self.connection, self.window_id, 12, values))

    def resizeEvent(self, event):
        if self.attached and self.connection:
            self.fit()
        super().resizeEvent(event)

    def detach(self):
        if self.connection:
            self.xcb.xcb_disconnect(self.connection)
            self.connection = None
