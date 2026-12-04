"""Single-camera console with one selectable vision model."""

import argparse
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import signal
from threading import Thread
import time

import cv2

from camera_capture import AstraCameraBackend, CaptureHandler
from ros_face_web import Preview
from vision_modes import MODES, VisionModes


class ModeSelector(VisionModes):
    def state(self, preview):
        with self.lock:
            backend = 'npu' if self.model is not None else None
            report = {'mode': self.mode, 'backend': backend, 'model_loaded': self.model is not None,
                      'fresh': False, 'detections': [], 'video_fresh': False}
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


class ConsoleHandler(CaptureHandler):
    def do_GET(self):
        if self.path == '/api/state':
            self.respond(200, self.server.selector.state(self.server.preview))
        else:
            super().do_GET()

    def do_POST(self):
        selector = self.server.selector
        if self.path == '/api/capture':
            with selector.lock:
                if selector.mode != 'photo':
                    self.respond(409, {'error': '请先选择拍照'})
                else:
                    super().do_POST()
            return
        if self.path != '/api/mode':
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
            if not isinstance(data, dict) or data.get('mode') not in MODES:
                raise ValueError('请选择有效的功能')
        except (ValueError, TimeoutError) as exc:
            self.respond(400, {'error': str(exc)})
            return
        try:
            selector.select(data['mode'])
        except (ValueError, OSError, RuntimeError, ImportError, cv2.error) as exc:
            print(f"Cannot select {data['mode']}: {exc}", flush=True)
            self.respond(503, {'error': '模型启动失败，已返回实时画面'})
        else:
            self.respond(200, selector.state(self.server.preview))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--face-model', type=Path, required=True)
    parser.add_argument('--camera-launch', type=Path, required=True)
    parser.add_argument('--gallery', type=Path, default=Path.home() / 'face-test-gallery.json')
    parser.add_argument('--output-root', type=Path, default=Path.home() / 'captures')
    parser.add_argument('--port', type=int, default=8085)
    parser.add_argument('--mode', choices=MODES, default='preview')
    parser.add_argument('--video-fps', type=int, help='Optional preview cap, in frames per second')
    args = parser.parse_args()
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
            selector.select(args.mode)
            preview = Preview(selector.infer, quality=70, width=640, video_fps=args.video_fps, detect_fps=6)
            camera = AstraCameraBackend(
                preview, camera_launch=args.camera_launch, demand_only=True, reliable=True,
            )
            server.page = page
            server.preview = preview
            server.selector = selector
            server.output_root = root
            server.capture_defaults = {'output': str(root), 'prefix': 'photo'}
            preview.start()
            http = Thread(target=server.serve_forever, daemon=True)
            http.start()
            print(f'Vision console ready on port {args.port}', flush=True)
            try:
                camera.run()
            finally:
                server.shutdown()
                http.join()
                preview.close()
                camera.close()
        finally:
            selector.select('preview')


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
