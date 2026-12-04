"""Expose the loopback family drive bridge through the existing web session."""

import json
import os
import re
import socket
import stat
import struct
from collections import OrderedDict
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address, IPv4Interface
from pathlib import Path
from secrets import compare_digest, token_hex
from threading import Lock
from time import monotonic

try:
    import fcntl
except ImportError:
    fcntl = None


PREVIEW_MAX_AGE = .65
AUTO_HANDOVER_SECONDS = 1.0
DRIVE_CONFIG = Path.home() / ".config/homeguard/mobile-drive.json"
DRIVE_INTERFACE = "wlan0"
DRIVE_ADDRESS = "192.168.0.9"
DRIVE_PREFIX_LENGTH = 23
DRIVE_NETWORK_CACHE_SECONDS = 2.0
SIOCGIFADDR = 0x8915
SIOCGIFNETMASK = 0x891B
LAN_NATIVE_REFERER = re.compile(r"https://servicewechat\.com/wxd18525aacb37ab67/(?:devtools|[0-9]{1,12})/page-frame\.html")
SOURCE_HEADERS = {"host", "origin", "referer", "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest", "sec-fetch-user"}
PROXY_HEADERS = {
    "forwarded", "via", "proxy-authorization", "proxy-connection", "x-forwarded", "x-real-ip", "x-client-ip", "client-ip",
    "x-original-host", "x-original-url", "x-rewrite-url", "cf-connecting-ip", "true-client-ip", "fastly-client-ip",
    "x-envoy-external-address",
}
_lan_lock = Lock()
_lan_cache = (float("-inf"), None)


def _read_drive_network():
    if fcntl is None:
        return None
    request = struct.pack("256s", DRIVE_INTERFACE.encode("ascii"))
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            address = IPv4Address(fcntl.ioctl(sock.fileno(), SIOCGIFADDR, request)[20:24])
            mask = IPv4Address(fcntl.ioctl(sock.fileno(), SIOCGIFNETMASK, request)[20:24])
        ip = IPv4Interface(f"{address}/{mask}")
        if str(ip.ip) != DRIVE_ADDRESS or ip.network.prefixlen != DRIVE_PREFIX_LENGTH:
            return None
        gateways = set()
        for line in Path("/proc/net/route").read_text(encoding="ascii").splitlines()[1:]:
            fields = line.split()
            if fields and fields[0] == DRIVE_INTERFACE:
                if len(fields) < 8:
                    return None
                _, destination, gateway, flags, _, _, _, route_mask, *_ = fields
                if destination == route_mask == "00000000" and (int(flags, 16) & 3) == 3:
                    gateways.add(IPv4Address(int(gateway, 16).to_bytes(4, "little")))
        return ip.network, frozenset(gateways)
    except (OSError, ValueError, OverflowError):
        return None


def _drive_network():
    global _lan_cache
    with _lan_lock:
        now = monotonic()
        if now >= _lan_cache[0]:
            _lan_cache = (now + DRIVE_NETWORK_CACHE_SECONDS, _read_drive_network())
        return _lan_cache[1]


def local_drive_source(headers, same_origin, peer_ip, bind_ip, interface):
    if (interface != DRIVE_INTERFACE or bind_ip != DRIVE_ADDRESS or not isinstance(peer_ip, str)
            or not hasattr(headers, "items")):
        return False
    try:
        peer = IPv4Address(peer_ip)
    except ValueError:
        return False
    if str(peer) == bind_ip or not (peer.is_private and not peer.is_loopback):
        return False

    source = {}
    for name, value in headers.items():
        if not isinstance(name, str):
            return False
        name = name.lower()
        if name.startswith(("x-forwarded-", "x-original-forwarded-", "x-proxy-")) or name in PROXY_HEADERS:
            return False
        if name in SOURCE_HEADERS or name.startswith("sec-fetch-"):
            if name in source or not isinstance(value, str):
                return False
            source[name] = value

    host, separator, port = source.get("host", "").partition(":")
    if host != bind_ip or (separator and (not re.fullmatch(r"[0-9]{1,5}", port) or not 0 < int(port) <= 65535)):
        return False
    origin = source.get("origin")
    referer = source.get("referer")
    fetch_site = source.get("sec-fetch-site")
    if (fetch_site not in (None, "same-origin") or source.get("sec-fetch-mode") not in (None, "cors", "same-origin")
            or source.get("sec-fetch-dest") not in (None, "empty") or "sec-fetch-user" in source):
        return False

    site = "http://" + source["host"]
    browser = (same_origin is True and origin in (None, site)
               and (referer is None or referer == site or referer.startswith(site + "/"))
               and (origin == site or referer is not None or fetch_site == "same-origin"))
    native = (referer is not None and len(referer) <= 256 and LAN_NATIVE_REFERER.fullmatch(referer) is not None
              and origin in (None, "https://servicewechat.com") and fetch_site is None)
    headerless = origin is None and referer is None and not any(name.startswith("sec-fetch-") for name in source)
    if not (browser or native or headerless):
        return False

    network = _drive_network()
    if network is None:
        return False
    subnet, gateways = network
    return peer in subnet and peer not in gateways and peer not in (subnet.network_address, subnet.broadcast_address)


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
    local_drive_source = staticmethod(local_drive_source)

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

    def status(self, peer, local_access=False):
        reply = self.transport("/mobile-drive/status")
        if (reply is None or reply[0] != 200 or reply[1].get("protocol") != 1
                or type(reply[1].get("available")) is not bool):
            return {"protocol": 1, "available": False, "claimed": False, "moving": False,
                    "directions": [], "speeds": {}, "lease_ms": 320, "renew_ms": 100,
                    "reason": "bridge_unavailable"}
        result = dict(reply[1])
        if self.key is None and local_access is not True:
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
