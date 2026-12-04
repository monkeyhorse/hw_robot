"""Expose the loopback family drive bridge through the existing web session."""

import json
import os
import re
import stat
from collections import OrderedDict
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from secrets import compare_digest, token_hex
from threading import Lock
from time import monotonic


PREVIEW_MAX_AGE = .65
AUTO_HANDOVER_SECONDS = 1.0
DRIVE_CONFIG = Path.home() / ".config/homeguard/mobile-drive.json"


def drive_config(path):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= 4096):
                return {}
            value = json.loads(source.read(4097))
            return value if isinstance(value, dict) else {}
    except (OSError, AttributeError, ValueError):
        return {}


def bridge_request(path, data=None):
    connection = HTTPConnection("127.0.0.1", 8766, timeout=.20)
    try:
        if data is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(data), {"Content-Type": "application/json"})
        reply = connection.getresponse()
        if reply.status not in (200, 400, 409):
            return None
        result = json.loads(reply.read(4096))
        return (reply.status, result) if isinstance(result, dict) else None
    except (OSError, HTTPException, ValueError):
        return None
    finally:
        connection.close()


class WebManual:
    def __init__(self, *, transport=bridge_request, clock=monotonic, config_path=DRIVE_CONFIG):
        self.transport = transport
        self.clock = clock
        self.lock = Lock()
        self.views = OrderedDict()
        self.auto_handover_until = 0.
        self.scope = token_hex(16)
        configured = drive_config(config_path)
        app_id = os.getenv("HOMEGUARD_WX_DRIVE_APPID", configured.get("appid"))
        self.native_referer = (re.compile(rf"https://servicewechat\.com/{app_id}/(?:devtools|[0-9]{{1,12}})/page-frame\.html")
                               if isinstance(app_id, str) and re.fullmatch(r"wx[a-fA-F0-9]{16}", app_id) else None)
        key = os.getenv("HOMEGUARD_DRIVE_KEY", os.getenv("HOMEGUARD_WX_DRIVE_KEY", configured.get("key")))
        self.key = key.encode() if isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{32,128}", key) else None

    def authorized(self, headers, same_origin):
        if self.key is None or not compare_digest(headers.get("X-Homeguard-Drive-Key", "").encode(), self.key):
            return False
        return same_origin or bool(self.native_referer and headers.get("Origin") in (None, "https://servicewechat.com")
                                   and self.native_referer.fullmatch(headers.get("Referer", "")))

    def record_preview(self, peer, frame, offered_at=None):
        with self.lock:
            stamp = self.clock() if offered_at is None else offered_at
            if self.clock() - stamp >= PREVIEW_MAX_AGE:
                return
            previous = self.views.get(peer)
            if previous is not None and frame <= previous[0]:
                return
            self.views[peer] = (frame, stamp)
            self.views.move_to_end(peer)
            if len(self.views) > 128:
                self.views.popitem(last=False)

    def preview_at(self, peer):
        with self.lock:
            frame = self.views.get(peer)
            if frame is not None and self.clock() - frame[1] < PREVIEW_MAX_AGE:
                return frame[1]
        return None

    def status(self, peer):
        reply = self.transport("/mobile-drive/status")
        if (reply is None or reply[0] != 200 or reply[1].get("protocol") != 1
                or type(reply[1].get("available")) is not bool):
            return {"protocol": 1, "available": False, "claimed": False, "moving": False,
                    "directions": [], "speeds": {}, "lease_ms": 320, "renew_ms": 100,
                    "reason": "bridge_unavailable"}
        result = dict(reply[1])
        if self.key is None:
            result.update(available=False, reason="credentials_unconfigured")
        elif result["available"] and self.preview_at(peer) is None:
            result.update(available=False, reason="preview_required")
        return result

    def command(self, peer, data):
        with self.lock:
            if data.get("phase") in ("claim", "hold") and self.clock() < self.auto_handover_until:
                return 409, {"ok": False, "reason": "navigation_busy"}
        reply = self.transport("/mobile-drive", {**data, "owner": f"{self.scope}:{peer}",
                                                  "preview_at": self.preview_at(peer)})
        if reply is None:
            return 503, {"ok": False, "reason": "bridge_unavailable"}
        return reply

    def yield_to_auto(self):
        with self.lock:
            self.auto_handover_until = self.clock() + AUTO_HANDOVER_SECONDS
        self.transport("/mobile-drive/yield", {})
