import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

MISSION_ID = re.compile(r'\d{8}-\d{6}-[a-f0-9]{8}')
DOCUMENTS = {'mission.json', 'summary.json', 'events.jsonl', 'report.html'}
KINDS = {'door': '门', 'window': '窗', 'light': '灯', 'fire_smoke': '烟火', 'pose': '人体姿态', 'face': '人脸'}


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
    with urlopen(req, timeout=timeout) as response:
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

    def body(self):
        size = int(self.headers.get('Content-Length', '0'))
        if self.headers.get_content_type() != 'application/json' or not 0 < size <= 4096:
            raise ValueError('请求格式有误')
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise ValueError('请求格式有误')
        return value
