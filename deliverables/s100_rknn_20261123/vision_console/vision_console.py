"""Single-camera console with one selectable vision model."""

import argparse
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import signal
from threading import Lock, Thread
import time

import cv2

from camera_capture import AstraCameraBackend, CaptureHandler
from ros_face_web import Preview
from rgb_control import request_resolution, select_resolution
from rgb_stream import RESOLUTIONS, RgbStream, format_rgb
from vision_modes import DOOR_MODELS, MODES, WINDOW_MODELS, VisionModes, resolve_model


class ModeSelector(VisionModes):
    def state(self, preview):
        with self.lock:
            backend = 'npu' if self.model is not None else None
            report = {'mode': self.mode, 'backend': backend, 'model_loaded': self.model is not None,
                      'fresh': False, 'detections': [], 'video_fresh': False,
                      'door_model': self.door_model if self.mode == 'door' else None, 'door_models': DOOR_MODELS,
                      'window_model': self.door_model if self.mode == 'window' else None, 'window_models': WINDOW_MODELS,
                      'confidence': self.confidence_controls()}
            if self.model is None:
                with preview.changed:
                    preview.want_faces_until = 0.0
                    report['video_fresh'] = preview.frame is not None and time.monotonic() - preview.frame[1] <= 1
                return report
            status = preview.face_status()
            report['video_fresh'] = status['video_fresh']
            result = status['faces']
            if result and result['generation'] == self.generation and status['fresh']:
                report.update({key: value for key, value in result.items() if key != 'generation'})
                report['fresh'] = True
            return report


class WebCamera(RgbStream):
    def __init__(self, launch, preview):
        super().__init__(launch)
        self.preview = preview
        self.on_frame = lambda frame: preview.submit(frame.pixels)
        self.on_reset = preview.reset_frames

    def wants_frames(self):
        with self.changed:
            return not self.stop.is_set() and (self.active_size is None or self.preview.wants_frames())


class SharedCamera:
    def __init__(self, preview, control):
        self.preview = preview
        self.control = control
        self.lock = Lock()
        self.checked_at = 0.
        self.state = {'profile': None, 'revision': None, 'ready': False, 'external': True, 'notice': ''}

    def wants_frames(self):
        return self.preview.wants_frames()

    def update_state(self, state):
        if (state['revision'], state['external']) != (self.state['revision'], self.state['external']):
            self.preview.reset_frames()
        self.state = state
        self.checked_at = time.monotonic()
        return state

    def resolution_state(self):
        if self.control is None:
            return self.state
        with self.lock:
            if time.monotonic() - self.checked_at >= .15:
                try:
                    self.update_state(request_resolution(self.control))
                except (OSError, ValueError):
                    self.update_state({'profile': None, 'revision': None, 'ready': False, 'external': False,
                                       'notice': '正在连接本地相机控制'})
            return self.state

    def set_resolution(self, profile):
        if self.control is None:
            raise RuntimeError('相机由其他程序管理')
        with self.lock:
            try:
                return self.update_state(request_resolution(self.control, profile))
            except (OSError, ValueError) as exc:
                raise RuntimeError('无法连接本地相机控制') from exc

    def submit(self, image):
        self.resolution_state()
        with self.lock:
            if self.state['external']:
                self.preview.submit(image)
            elif self.state['ready']:
                frame = format_rgb(image, RESOLUTIONS[self.state['profile']])
                if frame is not None:
                    self.preview.submit(frame)


class ConsoleHandler(CaptureHandler):
    def report(self):
        resolution = self.server.camera_resolution.resolution_state()
        report = self.server.selector.state(self.server.preview)
        report['resolution'] = resolution
        return report

    def do_GET(self):
        if self.path == '/api/state':
            self.respond(200, self.report())
        else:
            super().do_GET()

    def do_POST(self):
        selector = self.server.selector
        if self.path == '/api/capture':
            resolution = self.server.camera_resolution.resolution_state()
            with selector.lock:
                if selector.mode != 'photo':
                    self.respond(409, {'error': '请先选择拍照'})
                elif not resolution['ready'] and not resolution['external']:
                    self.respond(409, {'error': '等待当前分辨率的新画面'})
                else:
                    super().do_POST()
            return
        if self.path not in ('/api/mode', '/api/confidence', '/api/resolution'):
            self.send_error(404)
            return
        if self.headers.get_content_type() != 'application/json':
            self.respond(415, {'error': '请选择一个功能'})
            return
        try:
            count = int(self.headers.get('Content-Length', '0'))
            if not 1 <= count <= 1024:
                raise ValueError('请求长度无效')
            self.connection.settimeout(3)
            data = json.loads(self.rfile.read(count))
            if not isinstance(data, dict):
                raise ValueError('请求格式无效')
            if self.path == '/api/resolution':
                profile = data.get('profile')
                if not isinstance(profile, str) or profile not in RESOLUTIONS:
                    raise ValueError('请选择有效的分辨率')
                try:
                    self.server.set_resolution(profile)
                except RuntimeError as exc:
                    self.respond(409, {'error': str(exc)})
                else:
                    self.respond(200, self.report())
                return
            if data.get('mode') not in MODES:
                raise ValueError('请选择有效的功能')
            mode = data['mode']
            if (data.get('window_model') is not None and mode != 'window'
                    or data.get('door_model') is not None and mode != 'door'):
                raise ValueError('模型选项与当前检测模式不符')
            model = resolve_model(mode, data.get('window_model' if mode == 'window' else 'door_model'))
        except (ValueError, TimeoutError) as exc:
            self.respond(400, {'error': str(exc)})
            return
        if self.path == '/api/confidence':
            try:
                selector.set_confidence(data['mode'], model, data.get('key'), data.get('value'))
            except ValueError as exc:
                self.respond(400, {'error': str(exc)})
            except RuntimeError as exc:
                self.respond(409, {'error': str(exc)})
            else:
                self.respond(200, self.report())
            return
        try:
            selector.select(data['mode'], model)
        except (ValueError, KeyError, OSError, RuntimeError, ImportError, cv2.error) as exc:
            print(f"Cannot select {data['mode']}: {exc}", flush=True)
            self.respond(503, {'error': '模型启动失败，已返回实时画面'})
        else:
            self.respond(200, self.report())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--face-model', type=Path, required=True)
    parser.add_argument('--camera-launch', type=Path, required=True)
    parser.add_argument('--subscriber-only', action='store_true',
                        help='Use an existing RGB publisher without starting an Astra driver')
    parser.add_argument('--camera-control', type=Path, help='Local camera control socket')
    parser.add_argument('--gallery', type=Path, default=Path.home() / 'face-test-gallery.json')
    parser.add_argument('--output-root', type=Path, default=Path.home() / 'captures')
    parser.add_argument('--port', type=int, default=8085)
    parser.add_argument('--mode', choices=MODES, default='preview')
    parser.add_argument('--door-model', choices=DOOR_MODELS)
    parser.add_argument('--window-model', choices=WINDOW_MODELS)
    parser.add_argument('--video-fps', type=int, help='Optional preview cap, in frames per second')
    args = parser.parse_args()
    if args.camera_control is not None and not args.subscriber_only:
        parser.error('--camera-control requires --subscriber-only')
    if args.door_model is not None and args.mode != 'door':
        parser.error('--door-model requires --mode door')
    if args.window_model is not None and args.mode != 'window':
        parser.error('--window-model requires --mode window')
    if not 1 <= args.port <= 65535:
        parser.error('port must be between 1 and 65535')
    if args.video_fps is not None and args.video_fps < 1:
        parser.error('video-fps must be positive')

    cv2.setNumThreads(2)
    root = args.output_root.expanduser().resolve()
    selector = ModeSelector(args.face_model, args.gallery)
    page = Path(__file__).with_name('console.html').read_bytes()
    with ThreadingHTTPServer(('', args.port), ConsoleHandler) as server:
        try:
            selector.select(args.mode, args.window_model or args.door_model)
            preview = Preview(selector.infer, quality=70, width=1280, video_fps=args.video_fps, detect_fps=6)
            if args.subscriber_only:
                stream = SharedCamera(preview, args.camera_control)
                camera = AstraCameraBackend(stream, camera_launch=args.camera_launch, demand_only=True,
                                            reliable=True)
                server.set_resolution = stream.set_resolution
            else:
                stream = camera = WebCamera(args.camera_launch, preview)
                server.set_resolution = lambda profile: select_resolution(stream, profile)
            server.camera_resolution = stream
            server.page = page
            server.preview = preview
            server.selector = selector
            server.output_root = root
            server.capture_defaults = {'output': str(root), 'prefix': 'photo'}
            preview.start()
            if not args.subscriber_only:
                camera.start()
            http = Thread(target=server.serve_forever, daemon=True)
            http.start()
            print(f'Vision console ready on port {args.port}', flush=True)
            try:
                if args.subscriber_only:
                    camera.run(manage_camera=False)
                else:
                    while not camera.stop.wait(1):
                        pass
            finally:
                server.shutdown()
                http.join()
                camera.close()
                preview.close()
        finally:
            selector.select('preview')


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
