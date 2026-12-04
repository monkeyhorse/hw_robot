"""Qt-thread bridge for the native inspection controls on the existing vehicle web service."""

import json
import re
from secrets import compare_digest
from threading import Event, Lock
from time import monotonic

from PyQt5.QtCore import QObject, Qt, pyqtSignal

from .mobile_operations import MobileOperations


OPERATIONS_PATH = "/api/mobile/operations"
_KEY = re.compile(r"[A-Za-z0-9_-]{32,128}")
_MAX_BODY = 8192
_REQUEST_ID = re.compile(r"[a-f0-9]{32}")


def _request_identity(command):
    request_id = command.get("request_id") if isinstance(command, dict) else None
    return {"request_id": request_id} if isinstance(request_id, str) and _REQUEST_ID.fullmatch(request_id) else {}


def _authorized(handler, bridge):
    values = handler.headers.get_all("X-Homeguard-Operations", [])
    expected = getattr(bridge.manual_drive, "key", None)
    if len(values) != 1 or not expected or not _KEY.fullmatch(values[0]):
        return False
    if not compare_digest(values[0].encode("ascii"), expected):
        return False
    site = "http://" + handler.headers.get("Host", "")
    same_origin = handler.headers.get("Origin") == site
    return bool(getattr(handler, "gateway_peer", None)) or handler.local_drive_source(bridge.manual_drive, same_origin)


def serve_operations(handler, bridge, *, write=False):
    """Dispatch after the Host check. No secrets or authorization headers enter Qt."""
    authorized = _authorized(handler, bridge)
    if write and (not authorized or not handler.trusted_token(bridge)):
        handler.close_connection = True
        handler.json({"ok": False, "code": "access_denied", "error": "请检查已保存的车机遥控码并刷新连接"}, 403)
        return
    command = None
    if write:
        try:
            lengths = handler.headers.get_all("Content-Length", [])
            if (len(lengths) != 1 or not lengths[0].isdigit() or
                    handler.headers.get("Transfer-Encoding") is not None or
                    handler.headers.get_content_type() != "application/json"):
                raise ValueError
            size = int(lengths[0])
            if not 0 < size <= _MAX_BODY:
                raise ValueError
            command = json.loads(handler.rfile.read(size).decode("utf-8"))
            if not isinstance(command, dict):
                raise ValueError
        except (ValueError, UnicodeError, OSError, RecursionError):
            handler.close_connection = True
            handler.json({"ok": False, "code": "invalid_request", "error": "操作参数无效"}, 400)
            return
    status, result = bridge.mobile_operations_api.request(command)
    if not write and status == 200:
        result = {**result, "access": {"authorized": authorized}}
    handler.json(result, status)


class OperationsBridge(QObject):
    queued_request = pyqtSignal(object)

    def __init__(self, window, dashboard):
        super().__init__(window)
        self.operations = MobileOperations(window, dashboard)
        self.lock = Lock()
        self.closed = False
        self.queued = 0
        self.queued_request.connect(self._perform, Qt.QueuedConnection)

    def request(self, command):
        with self.lock:
            if self.closed or self.queued >= 12:
                return 503, {"ok": False, "code": "busy", "error": "车机忙，请稍后刷新",
                             **({"dispatched": False} if command is not None else {}), **_request_identity(command)}
            self.queued += 1
        done, result = Event(), {}
        self.queued_request.emit((monotonic() + 1.5, command, done, result))
        if not done.wait(2.5):
            return 503, {"ok": False, "code": "unconfirmed", "error": "尚未收到车机结果，请刷新任务状态",
                         **_request_identity(command)}
        if result.get("code") == "expired" and command is not None:
            return 503, result
        return (409 if result.get("ok") is False else 200), result

    def _perform(self, pending):
        deadline, command, done, result = pending
        with self.lock:
            self.queued -= 1
            closed = self.closed
        try:
            if closed or monotonic() >= deadline:
                result.update(ok=False, code="expired", error="本次请求未派发，请刷新车机状态")
                if command is not None:
                    result.update(dispatched=False, **_request_identity(command))
            elif command is None:
                result.update(self.operations.snapshot())
            else:
                result.update(self.operations.execute(command))
        except Exception:
            # Keep HTTP clients responsive even if a local subsystem goes offline.
            import logging
            logging.getLogger(__name__).exception("Vehicle mobile operations failed")
            result.update(ok=False, code="unconfirmed" if command is not None else "unavailable",
                          error="车机暂时无法确认结果，请刷新状态", **_request_identity(command))
        finally:
            done.set()

    def close(self):
        with self.lock:
            self.closed = True
        self.operations.close()

