"""Share the latest JPEG across viewers and run face inference independently."""
import argparse
import json
import os
import signal
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from select import select
from threading import Condition, Thread

import cv2

ROOT = Path(__file__).resolve().parent
TOPIC = '/camera/color/image_raw'
OVERLAY_MAX_AGE = 0.6
FACE_REQUEST_LEASE = 2.0


class Preview:
    def __init__(self, infer, quality, width, video_fps, detect_fps):
        self.changed = Condition()
        self.frame = self.jpeg = None
        self.result = (0.0, [])
        self.viewers = 0
        self.want_faces_until = 0.0
        self.sequence = 0
        self.revision = 0
        self.closed = False
        self.workers = [Thread(target=self.process, args=(self.encode, 'jpeg', video_fps))]
        if infer is not None:
            self.workers.append(Thread(target=self.process, args=(infer, 'result', detect_fps)))
        self.quality = quality
        self.width = width

    def start(self):
        for worker in self.workers:
            worker.start()

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify_all()
        for worker in self.workers:
            worker.join()

    def wants_frames(self):
        with self.changed:
            return self.viewers > 0 or self.want_faces_until > time.monotonic()

    def submit(self, image):
        with self.changed:
            self.sequence += 1
            self.frame = (self.sequence, time.monotonic(), image)
            self.changed.notify_all()

    def reset_frames(self):
        with self.changed:
            self.revision += 1
            self.frame = self.jpeg = None
            self.result = (0.0, [])
            self.changed.notify_all()

    def process(self, transform, output, fps):
        seen = 0
        next_at = 0.0
        interval = 0 if fps is None else 1 / fps
        while True:
            with self.changed:
                while not self.closed:
                    now = time.monotonic()
                    demand = self.viewers > 0 if output == 'jpeg' else self.want_faces_until > now
                    if demand and self.frame is not None and self.frame[0] != seen:
                        if now >= next_at:
                            seen, captured, frame = self.frame
                            revision = self.revision
                            next_at = now + interval
                            break
                        self.changed.wait(next_at - now)
                    else:
                        self.changed.wait()
                if self.closed:
                    return
            try:
                value = transform(frame)
            except (ValueError, OSError, cv2.error) as exc:
                print(f'Preview {output}: {exc}', flush=True)
                continue
            with self.changed:
                if revision != self.revision:
                    continue
                if output == 'jpeg':
                    self.jpeg = (seen, value)
                else:
                    self.result = (captured, value)
                self.changed.notify_all()

    def encode(self, frame):
        height, width = frame.shape[:2]
        if width > self.width:
            frame = cv2.resize(frame, (self.width, max(1, round(height*self.width/width))),
                               interpolation=cv2.INTER_AREA)
        ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if not ok:
            raise ValueError('Could not encode camera frame')
        return jpeg.tobytes()

    def face_status(self):
        with self.changed:
            now = time.monotonic()
            self.want_faces_until = now + FACE_REQUEST_LEASE
            captured, faces = self.result
            fresh = now - captured <= OVERLAY_MAX_AGE
            video_fresh = self.frame is not None and now - self.frame[1] <= 1.0
            self.changed.notify_all()
            return {'fresh': fresh, 'faces': faces if fresh else [], 'video_fresh': video_fresh}

    def begin_stream(self):
        with self.changed:
            self.viewers += 1
            self.changed.notify_all()
            return self.jpeg[0] if self.jpeg is not None else 0

    def end_stream(self):
        with self.changed:
            self.viewers -= 1
            self.changed.notify_all()

    def wait_jpeg(self, seen):
        with self.changed:
            self.changed.wait_for(
                lambda: self.closed or (self.jpeg is not None and self.jpeg[0] != seen),
                timeout=1,
            )
            if self.closed or self.jpeg is None or self.jpeg[0] == seen:
                return None
            return self.jpeg


class PreviewHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            if self.path == '/':
                self.reply(self.server.page, 'text/html; charset=utf-8')
            elif self.path == '/api/faces':
                body = json.dumps(self.server.preview.face_status()).encode()
                self.reply(body, 'application/json')
            elif self.path == '/video.mjpg':
                self.stream()
            else:
                self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def reply(self, body, content_type):
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def stream(self):
        preview = self.server.preview
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.connection.settimeout(4)
        seen = preview.begin_stream()
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=frame')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            while not preview.closed:
                jpeg = preview.wait_jpeg(seen)
                if jpeg is None:
                    if select([self.connection], [], [], 0)[0] and not self.connection.recv(1, socket.MSG_PEEK):
                        break
                    continue
                seen, body = jpeg
                header = f'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(body)}\r\n\r\n'.encode()
                self.wfile.write(header + body + b'\r\n')
        finally:
            preview.end_stream()

    def log_message(self, format, *args):
        pass


def face_metadata(engine, frame):
    height, width = frame.shape[:2]
    faces = []
    for face in engine.infer(frame)['faces']:
        x1, y1, x2, y2 = face['box']
        matched = face['identity'] == 'member_candidate'
        faces.append({'box': [x1/width, y1/height, x2/width, y2/height],
                      'matched': matched, 'label': face['name'] if matched else '人脸'})
    return faces


def stop_camera(process):
    if process is None:
        return
    for signum, timeout in ((signal.SIGINT, 5), (signal.SIGTERM, 3), (signal.SIGKILL, 1)):
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=timeout)
            os.killpg(process.pid, 0)
        except subprocess.TimeoutExpired:
            continue
        except ProcessLookupError:
            return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gallery', type=Path, default=Path.home() / 'face-test-gallery.json')
    parser.add_argument('--quality', type=int, choices=range(1, 101), metavar='1-100', default=70)
    parser.add_argument('--width', type=int, default=640, help='Maximum preview width; inference uses the source image')
    parser.add_argument('--video-fps', type=int, default=30, help='Preview frame rate limit')
    parser.add_argument('--detect-fps', type=int, default=6, help='Recognition frame rate limit')
    parser.add_argument('--port', type=int, default=8081)
    args = parser.parse_args()
    if min(args.width, args.video_fps, args.detect_fps) < 1 or not 1 <= args.port <= 65535:
        parser.error('Width and frame rates must be positive and port must be between 1 and 65535.')

    from cv_bridge import CvBridge, CvBridgeError
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy.signals import SignalHandlerOptions
    from sensor_msgs.msg import Image
    from perception.face_identity import FaceEngine

    cv2.setNumThreads(2)
    engine = FaceEngine(args.gallery)
    bridge = CvBridge()
    preview = Preview(lambda frame: face_metadata(engine, frame), args.quality,
                      args.width, args.video_fps, args.detect_fps)
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node('face_web_preview')
    camera = None

    def receive(message):
        if preview.wants_frames():
            try:
                preview.submit(bridge.imgmsg_to_cv2(message, desired_encoding='bgr8'))
            except (CvBridgeError, ValueError, cv2.error) as exc:
                node.get_logger().warning(f'Cannot convert camera frame: {exc}')

    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
    subscription = node.create_subscription(Image, TOPIC, receive, qos)
    try:
        with ThreadingHTTPServer(('', args.port), PreviewHandler) as server:
            server.preview = preview
            server.page = (ROOT / 'face_preview.html').read_bytes()
            deadline = time.monotonic() + 3
            while node.count_publishers(TOPIC) == 0 and time.monotonic() < deadline:
                rclpy.spin_once(node, timeout_sec=0.2)
            if node.count_publishers(TOPIC) == 0:
                camera = subprocess.Popen(['ros2', 'launch', str(ROOT / 'astra_rgb_only.launch.py')],
                                          cwd=ROOT, start_new_session=True)
            preview.start()
            http = Thread(target=server.serve_forever, daemon=True)
            http.start()
            print(f'Open the robot IP in a browser on port {args.port}', flush=True)
            try:
                while rclpy.ok():
                    if camera is not None and camera.poll() is not None:
                        raise RuntimeError(f'Astra launch exited with status {camera.returncode}')
                    rclpy.spin_once(node, timeout_sec=0.25)
            finally:
                preview.close()
                server.shutdown()
                http.join()
    finally:
        stop_camera(camera)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
