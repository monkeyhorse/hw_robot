import json
import re
from struct import Struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socket import IPPROTO_TCP, TCP_NODELAY
from urllib.parse import parse_qs, urlencode
from urllib.request import ProxyHandler, Request, build_opener

MISSION_ID = re.compile(r'\d{8}-\d{6}-[a-f0-9]{8}')
DOCUMENTS = {'mission.json', 'summary.json', 'events.jsonl', 'report.html'}
DIRECT = build_opener(ProxyHandler({}))
PREVIEW_PROFILES = {'low': (320, 55), 'hd': (960, 68)}
PREVIEW_HEADERS = ('X-Frame-Sequence', 'X-Frame-Width', 'X-Frame-Height')
PREVIEW_PACKET = Struct('!IHH')
PREVIEW_RATES = (3, 5, 8, 10, 12, 15)
FAMILY_KEYBOARD = '/homeguard_drive/family_keyboard_velocity'
FAMILY_SPEED_LIMIT = .30


def preview_options(query):
    params = parse_qs(query, max_num_fields=4)
    quality = params.get('quality', ['low'])[-1]
    after = params.get('after', [''])[-1]
    if quality not in PREVIEW_PROFILES or (after and not re.fullmatch(r'\d{1,20}', after)):
        raise ValueError('预览参数无效')
    return quality, after


def preview_path(quality, after):
    return '/frame?' + urlencode({'quality': quality, 'after': after})


def preview_stream(query):
    quality, _ = preview_options(query)
    fps = parse_qs(query).get('fps', ['5'])[-1]
    if fps not in tuple(map(str, PREVIEW_RATES)):
        raise ValueError('帧率无效')
    return quality, int(fps)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def report_file(name):
    path = Path(name)
    return name in DOCUMENTS or (len(path.parts) in (2, 3, 4) and path.parts[0] in ('evidence', 'route_faces')
                                 and all(re.fullmatch(r'[A-Za-z0-9_-]+', p) for p in path.parts[:-1])
                                 and path.name in ('original.jpg', 'marked.jpg'))


def request(base, path, payload=None, timeout=2):
    body = None if payload is None else json.dumps(payload).encode()
    req = Request(base + path, body, {'Content-Type': 'application/json'} if body is not None else {})
    with DIRECT.open(req, timeout=timeout) as response:
        return response.read()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def send(self, status, body=b'', media='application/json; charset=utf-8', headers=()):
        self.send_response(status)
        self.send_header('Content-Type', media)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            pass

    def json(self, value, status=200):
        self.send(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode())

    def send_preview_headers(self):
        self.connection.setsockopt(IPPROTO_TCP, TCP_NODELAY, 1)
        self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()

    def body(self):
        size = int(self.headers.get('Content-Length', '0'))
        if self.headers.get_content_type() != 'application/json' or not 0 < size <= 4096:
            raise ValueError('请求格式有误')
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise ValueError('请求格式有误')
        return value
