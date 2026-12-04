"""Serve live door detections from the existing Astra ROS image topic."""

import argparse
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import signal
from threading import Thread

import cv2

from ros_face_web import Preview, PreviewHandler, TOPIC
from run_model import Model


class AstraImageSource:
    """Read frames from Astra without owning the driver or controlling the robot."""

    def __init__(self, preview):
        import rclpy
        from cv_bridge import CvBridge, CvBridgeError
        from rclpy.qos import QoSProfile, ReliabilityPolicy
        from rclpy.signals import SignalHandlerOptions
        from sensor_msgs.msg import Image

        self.ros = rclpy
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        self.node = rclpy.create_node('homeguard_door_preview')
        bridge = CvBridge()

        def receive(message):
            if preview.wants_frames():
                try:
                    preview.submit(bridge.imgmsg_to_cv2(message, 'bgr8'))
                except (CvBridgeError, ValueError, cv2.error) as exc:
                    self.node.get_logger().warning(str(exc), throttle_duration_sec=2.0)

        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.subscription = self.node.create_subscription(Image, TOPIC, receive, qos)

    def run(self):
        while self.ros.ok():
            self.ros.spin_once(self.node, timeout_sec=0.25)

    def close(self):
        self.node.destroy_node()
        self.ros.try_shutdown()


class DoorHandler(PreviewHandler):
    def do_GET(self):
        if self.path != '/api/doors':
            return super().do_GET()
        status = self.server.preview.face_status()
        result = status.pop('faces')
        status.update(result or {'detections': []})
        try:
            self.reply(json.dumps(status).encode(), 'application/json')
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass


def infer_doors(model, frame, threshold):
    height, width = frame.shape[:2]
    try:
        result = model.infer(frame, threshold)
    except (RuntimeError, ValueError, cv2.error) as exc:
        print(f'Door inference: {exc}', flush=True)
        return {'detections': [], 'error': 'inference_failed'}
    for detection in result['detections']:
        x1, y1, x2, y2 = detection['box']
        detection['box'] = [x1 / width, y1 / height, x2 / width, y2 / height]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8084)
    parser.add_argument('--threshold', type=float, default=0.35)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0 < args.threshold < 1:
        parser.error('Use a valid port and a threshold between 0 and 1.')

    cv2.setNumThreads(2)
    page = Path(__file__).with_name('door_preview.html').read_bytes()
    with ThreadingHTTPServer(('', args.port), DoorHandler) as server:
        model = Model('door')
        try:
            preview = Preview(lambda frame: infer_doors(model, frame, args.threshold),
                              quality=70, width=640, video_fps=20, detect_fps=6)
            source = AstraImageSource(preview)
            server.page = page
            server.preview = preview
            preview.start()
            http = Thread(target=server.serve_forever, daemon=True)
            http.start()
            print(f'Door preview ready on port {args.port}', flush=True)
            try:
                source.run()
            finally:
                preview.close()
                server.shutdown()
                http.join()
                source.close()
        finally:
            model.close()


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
