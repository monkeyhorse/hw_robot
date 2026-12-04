"""Private IPC for the web console to control the Qt console's Astra stream."""

import json
from pathlib import Path
import socket
from socketserver import StreamRequestHandler, ThreadingUnixStreamServer
from tempfile import TemporaryDirectory
from threading import Thread

from rgb_stream import RESOLUTIONS


def select_resolution(camera, profile):
    if not isinstance(profile, str) or profile not in RESOLUTIONS:
        raise ValueError('请选择有效的分辨率')
    if not camera.select_rgb_profile(RESOLUTIONS[profile]):
        raise RuntimeError('相机正在切换或由其他程序管理，请稍后重试')
    return camera.resolution_state()


class ResolutionHandler(StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(1)
        try:
            request = self.rfile.readline(257)
            if len(request) > 256 or not request.endswith(b'\n'):
                return
            profile = json.loads(request)
            camera = self.server.camera
            state = camera.resolution_state() if profile is None else select_resolution(camera, profile)
            self.wfile.write(json.dumps({'state': state}).encode() + b'\n')
        except (ValueError, RuntimeError) as exc:
            self.wfile.write(json.dumps({'error': str(exc)}).encode() + b'\n')
        except OSError:
            return


class ResolutionBridge:
    def __init__(self, camera):
        self.directory = TemporaryDirectory(prefix='homeguard-rgb-')
        self.path = Path(self.directory.name) / 'control.sock'
        try:
            self.server = ThreadingUnixStreamServer(str(self.path), ResolutionHandler)
        except OSError:
            self.directory.cleanup()
            raise
        self.server.camera = camera
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': .1},
                             name='rgb-control')
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.directory.cleanup()


def request_resolution(path, profile=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(.8)
        connection.connect(str(path))
        connection.sendall(json.dumps(profile).encode() + b'\n')
        with connection.makefile('rb') as response:
            reply = json.loads(response.readline(4096))
    if 'error' in reply:
        raise RuntimeError(reply['error'])
    return reply['state']
