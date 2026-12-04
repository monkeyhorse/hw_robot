"""Astra RGB preview and numbered full-resolution snapshots."""
import argparse
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import signal
import subprocess
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
import time

import cv2

from ros_face_web import Preview, PreviewHandler, stop_camera

ROOT = Path(__file__).resolve().parent
TOPIC = '/camera/color/image_raw'


def photo_directory(value, output_root):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = output_root / path
    path = path.resolve()
    if not path.is_relative_to(output_root):
        raise ValueError(f'保存目录须位于 {output_root} 下')
    return path


class PhotoStore:
    def __init__(self, directory, prefix):
        if not 1 <= len(prefix) <= 64 or any(not (c.isalnum() or c in '-_') for c in prefix):
            raise ValueError('前缀限 1–64 个字符，可用字母、数字、中文、连字符和下划线')
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.prefix = prefix
        self.pattern = re.compile(re.escape(prefix) + r'_([0-9]+)\.jpg', re.IGNORECASE)
        self.lock = Lock()

    def save(self, frame):
        ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise ValueError('相机帧无法编码为 JPEG')
        with self.lock:
            number = 1 + max((int(match[1]) for path in self.directory.iterdir()
                              if (match := self.pattern.fullmatch(path.name))), default=0)
            with NamedTemporaryFile(dir=self.directory, suffix='.part', delete=False) as temp:
                temporary = Path(temp.name)
                try:
                    temp.write(jpeg.tobytes())
                except BaseException:
                    temp.close()
                    temporary.unlink(missing_ok=True)
                    raise
            try:
                while True:
                    target = self.directory / f'{self.prefix}_{number:04d}.jpg'
                    try:
                        os.link(temporary, target)  # Publish complete bytes without replacing any photo.
                    except FileExistsError:
                        number += 1
                    else:
                        return target
            finally:
                temporary.unlink(missing_ok=True)


class CaptureHandler(PreviewHandler):
    def do_GET(self):
        if self.path == '/api/capture-settings':
            self.respond(200, self.server.capture_defaults)
        elif self.path == '/api/faces':
            self.send_error(404)
        else:
            super().do_GET()

    def do_POST(self):
        if self.path != '/api/capture':
            self.send_error(404)
            return
        if self.headers.get_content_type() != 'application/json':
            self.send_error(415)
            return

        try:
            count = int(self.headers.get('Content-Length', '0'))
            if not 1 <= count <= 8192:
                raise ValueError('请提交保存目录和文件前缀')
            data = json.loads(self.rfile.read(count))
            if not isinstance(data, dict):
                raise ValueError('拍照设置格式无效')
            directory = data.get('output')
            prefix = data.get('prefix')
            if not isinstance(directory, str) or not directory.strip() or not isinstance(prefix, str):
                raise ValueError('请填写保存目录和文件前缀')
            destination = photo_directory(directory.strip(), self.server.output_root)
        except (ValueError, OSError, RuntimeError) as exc:
            self.respond(400, {'error': str(exc)})
            return

        with self.server.preview.changed:
            latest = self.server.preview.frame
        if latest is None or time.monotonic() - latest[1] > 2:
            self.respond(503, {'error': '当前没有新画面，请等相机恢复出图再拍照。'})
            return

        try:
            photos = PhotoStore(destination, prefix.strip())
        except ValueError as exc:
            self.respond(400, {'error': str(exc)})
            return
        except OSError as exc:
            self.respond(500, {'error': f'无法创建目录：{exc}'})
            return

        try:
            path = photos.save(latest[2])
        except (OSError, ValueError, cv2.error) as exc:
            self.respond(500, {'error': f'保存失败：{exc}'})
        else:
            self.respond(201, {'name': path.name, 'path': str(path)})

    def respond(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass


class AstraCameraBackend:
    """Standalone read-only ROS image adapter for the capture page."""
    def __init__(self, preview, *, camera_launch=None, demand_only=False, reliable=False, launch_arguments=()):
        from cv_bridge import CvBridge, CvBridgeError
        import rclpy
        from rclpy.qos import QoSProfile, ReliabilityPolicy
        from rclpy.signals import SignalHandlerOptions
        from sensor_msgs.msg import Image

        self.ros = rclpy
        self.camera = None
        self.camera_launch = camera_launch or ROOT / 'astra_rgb_only.launch.py'
        self.launch_arguments = tuple(launch_arguments)
        self.ros.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        self.node = self.ros.create_node('astra_photo_capture')
        bridge = CvBridge()

        def receive(message):
            if demand_only and not preview.wants_frames():
                return
            try:
                preview.submit(bridge.imgmsg_to_cv2(message, 'bgr8'))
            except (CvBridgeError, ValueError, cv2.error) as exc:
                self.node.get_logger().warning(str(exc), throttle_duration_sec=2.0)

        reliability = ReliabilityPolicy.RELIABLE if reliable else ReliabilityPolicy.BEST_EFFORT
        qos = QoSProfile(depth=1, reliability=reliability)
        self.subscription = self.node.create_subscription(Image, TOPIC, receive, qos)

    def start_camera(self):
        self.camera = subprocess.Popen(
            ['ros2', 'launch', str(self.camera_launch), *self.launch_arguments],
            cwd=ROOT, start_new_session=True,
        )

    def run(self, should_stop=lambda: False, *, driver_started=None, reconnect=False, manage_camera=True):
        if manage_camera:
            deadline = time.monotonic() + 3
            while (not should_stop() and self.node.count_publishers(TOPIC) == 0
                   and time.monotonic() < deadline):
                self.ros.spin_once(self.node, timeout_sec=0.2)
        if should_stop():
            return
        if manage_camera and self.node.count_publishers(TOPIC) == 0:
            self.start_camera()
        if driver_started is not None:
            driver_started(self.camera is not None)
        missing_since = None
        while self.ros.ok() and not should_stop():
            if self.camera is not None and self.camera.poll() is not None:
                raise RuntimeError(f'Astra launch exited with status {self.camera.returncode}')
            if manage_camera and reconnect and self.camera is None:
                if self.node.count_publishers(TOPIC):
                    missing_since = None
                elif missing_since is None:
                    missing_since = time.monotonic()
                elif time.monotonic() - missing_since >= 1:
                    self.start_camera()
                    if driver_started is not None:
                        driver_started(True)
            self.ros.spin_once(self.node, timeout_sec=0.25)

    def close(self):
        stop_camera(self.camera)
        self.node.destroy_node()
        self.ros.try_shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', help='Initial directory shown on the page')
    parser.add_argument('--prefix', default='photo', help='Initial filename prefix shown on the page')
    parser.add_argument('--output-root', type=Path, default=Path.home(), help='Allowed root for browser-selected directories')
    parser.add_argument('--port', type=int, default=8082)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('port must be between 1 and 65535')
    output_root = args.output_root.expanduser().resolve()
    output = args.output if args.output is not None else str(output_root / 'captures')
    try:
        output = str(photo_directory(output, output_root))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))

    cv2.setNumThreads(2)
    preview = Preview(infer=None, quality=70, width=640, video_fps=30, detect_fps=1)
    with ThreadingHTTPServer(('', args.port), CaptureHandler) as server:
        server.page = (ROOT / 'camera_capture.html').read_bytes()
        server.preview = preview
        server.output_root = output_root
        server.capture_defaults = {'output': output, 'prefix': args.prefix}
        camera = AstraCameraBackend(preview)
        preview.start()
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        print(f'Open the robot IP in a browser on port {args.port}', flush=True)
        try:
            camera.run()
        finally:
            preview.close()
            server.shutdown()
            worker.join()
            camera.close()


if __name__ == '__main__':
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
