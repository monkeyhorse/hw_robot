"""Identify an authenticated gateway session on the vehicle's dedicated Wi-Fi listener."""

import re
from pathlib import Path
from secrets import compare_digest

from .web_manual import DRIVE_ADDRESS, DRIVE_INTERFACE, drive_config


CONFIG = Path.home() / ".config/homeguard/remote-gateway.json"
GATEWAY_PORT = 18086
GATEWAY = "X-Homeguard-Remote-Gateway"
CLIENT = "X-Homeguard-Remote-Client"
DRIVE_KEY = "X-Homeguard-Drive-Key"
OPERATIONS_KEY = "X-Homeguard-Operations"
DRIVE_ROUTES = {("GET", "/api/camera"), ("GET", "/api/drive/status"), ("POST", "/api/drive")}
MANAGEMENT_ROUTES = {(method, path) for method in ("GET", "POST")
                     for path in ("/api/mobile/operations", "/api/mobile/faces")}


def gateway_peer(handler, manual, config_path=CONFIG):
    """Return a session identity, None for native traffic, or raise ValueError to deny."""
    headers = handler.headers
    if GATEWAY not in headers and CLIENT not in headers:
        return None
    route = (handler.command, handler.path.partition("?")[0])
    pair_header = DRIVE_KEY if route in DRIVE_ROUTES else OPERATIONS_KEY
    if route not in DRIVE_ROUTES and route not in MANAGEMENT_ROUTES:
        raise ValueError("Unsupported gateway route")
    def single(name, pattern):
        values = headers.get_all(name, [])
        if len(values) != 1 or not re.fullmatch(pattern, values[0]):
            raise ValueError("Invalid gateway header")
        return values[0]

    secret = single(GATEWAY, r"[a-zA-Z0-9_-]{43}")
    client = single(CLIENT, r"[a-zA-Z0-9_-]{32,43}")
    pair = single(pair_header, r"[a-zA-Z0-9_-]{32,128}")
    config = drive_config(config_path)
    address, port = handler.connection.getsockname()[:2]
    if getattr(handler.server, "gateway_link", False):
        trusted_peer = (address, port) == ("127.0.0.1", GATEWAY_PORT) and handler.client_address[0] == "127.0.0.1"
    else:
        trusted_peer = (handler.server.interface == DRIVE_INTERFACE and (address, port) == (DRIVE_ADDRESS, 8086)
                        and handler.client_address[0] == config.get("address"))
    if (not trusted_peer or not handler.trusted_host()
            or len(headers.get_all("Host", [])) != 1
            or any(name in headers for name in ("Origin", "Referer", "Forwarded", "Via"))
            or any(name.lower().startswith(("x-forwarded-", "sec-fetch-", "x-proxy-")) for name in headers)
            or not isinstance(config.get("gateway_key"), str)
            or not compare_digest(secret.encode(), config["gateway_key"].encode())
            or not manual.key or not compare_digest(pair.encode(), manual.key)):
        raise ValueError("Unauthorized gateway")
    return "gateway-" + client
