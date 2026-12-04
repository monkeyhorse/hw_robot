"""ROS 2/Nav2 boundary. Import this module only in a sourced ROS environment."""
from __future__ import annotations

import math
import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .backend import RobotBackend
from .models import ImageFrame, InspectionPoint, NavigationResult, Pose2D


@dataclass(frozen=True)
class Ros2Nav2Config:
    action_name: str = "/navigate_to_pose"
    image_topic: str = "/camera/image_raw"
    cmd_vel_topic: str = "/cmd_vel"
    map_frame: str = "map"
    base_frame: str = "base_link"
    use_sim_time: bool = False
    image_qos: str = "sensor_data"
    cmd_vel_qos_depth: int = 10
    action_server_timeout: float = 10.0
    navigation_timeout: float = 120.0
    pose_timeout: float = 3.0
    image_timeout: float = 10.0
    cancel_timeout: float = 3.0
    max_image_age_seconds: float | None = None

    def __post_init__(self) -> None:
        if self.max_image_age_seconds is not None and (
            not math.isfinite(self.max_image_age_seconds) or self.max_image_age_seconds <= 0
        ):
            raise ValueError("max_image_age_seconds must be positive and finite")
        if self.image_qos not in ("sensor_data", "reliable"):
            raise ValueError("image_qos must be sensor_data or reliable")
        if self.cmd_vel_qos_depth < 1:
            raise ValueError("cmd_vel_qos_depth must be positive")
        for name in ("action_server_timeout", "navigation_timeout", "pose_timeout", "image_timeout", "cancel_timeout"):
            if not math.isfinite(getattr(self, name)) or getattr(self, name) <= 0:
                raise ValueError(f"{name} must be a positive finite number")


class Ros2Nav2Backend(RobotBackend):
    """Blocking RobotBackend backed by a background ROS executor.

    Owns its node and executor. The caller owns rclpy.init()/shutdown().
    Coordinates in InspectionPoint poses must be map-frame metres and radians.
    """

    def __init__(self, points: tuple[InspectionPoint, ...], evidence_dir: str | Path,
                 config: Ros2Nav2Config | None = None) -> None:
        from action_msgs.msg import GoalStatus
        from cv_bridge import CvBridge
        from geometry_msgs.msg import Twist
        from nav2_msgs.action import NavigateToPose
        from rclpy.action import ActionClient
        from rclpy.executors import MultiThreadedExecutor
        from rclpy.node import Node
        from rclpy.parameter import Parameter
        from rclpy.qos import QoSProfile, qos_profile_sensor_data
        from sensor_msgs.msg import Image
        from tf2_ros import Buffer, TransformListener

        self.config = config or Ros2Nav2Config()
        self._points = {p.point_id: p for p in points}
        self._evidence_dir = Path(evidence_dir)
        self._evidence_dir.mkdir(parents=True, exist_ok=True)
        self._node = Node("patrol_nav2_backend", parameter_overrides=[
            Parameter("use_sim_time", value=self.config.use_sim_time)])
        self._executor = MultiThreadedExecutor(num_threads=2)
        self._executor.add_node(self._node)
        self._thread = threading.Thread(target=self._executor.spin, daemon=True)
        self._thread.start()
        self._goal_type = NavigateToPose
        self._success_status = GoalStatus.STATUS_SUCCEEDED
        self._bridge = CvBridge()
        self._tf = Buffer()
        self._tf_listener = TransformListener(self._tf, self._node)
        self._action = ActionClient(self._node, NavigateToPose, self.config.action_name)
        self._stop_pub = self._node.create_publisher(Twist, self.config.cmd_vel_topic,
                                                     self.config.cmd_vel_qos_depth)
        self._twist_type = Twist
        self._image_condition = threading.Condition()
        self._latest_image = None
        self._image_sequence = 0
        self._received_at: float | None = None
        self._live_path: list[list[float]] = []
        image_qos = (qos_profile_sensor_data if self.config.image_qos == "sensor_data"
                     else QoSProfile(depth=10))
        self._subscription = self._node.create_subscription(
            Image, self.config.image_topic, self._on_image, image_qos)
        self._goal_handle = None
        self._goal_result_future = None
        self._stopped = False
        self._view = "primary"
        self._current_point = None
        self._records: list[dict] = []

    def _on_image(self, message) -> None:
        with self._image_condition:
            self._latest_image = message
            self._image_sequence += 1
            self._received_at = time.monotonic()
            self._image_condition.notify_all()

    @staticmethod
    def _await(future, timeout: float, on_tick=None):
        deadline = time.monotonic() + timeout
        while not future.done():
            if time.monotonic() >= deadline:
                raise TimeoutError("ROS operation timed out")
            if on_tick is not None:
                on_tick()
            time.sleep(0.02)
        return future.result()

    def _navigate(self, point_id: str, review: bool) -> NavigationResult:
        if self._stopped:
            raise RuntimeError("ROS backend has been stopped")
        point = self._points[point_id]
        target = point.review_pose if review else point.pose
        if target is None:
            raise ValueError(f"No review pose configured for {point_id}")
        if not self._action.wait_for_server(timeout_sec=self.config.action_server_timeout):
            raise TimeoutError(f"Nav2 action unavailable: {self.config.action_name}")
        goal = self._goal_type.Goal()
        goal.pose.header.frame_id = self.config.map_frame
        goal.pose.header.stamp = self._node.get_clock().now().to_msg()
        goal.pose.pose.position.x = float(target.x)
        goal.pose.pose.position.y = float(target.y)
        goal.pose.pose.orientation.z = math.sin(target.yaw / 2)
        goal.pose.pose.orientation.w = math.cos(target.yaw / 2)
        handle = self._await(self._action.send_goal_async(goal), self.config.action_server_timeout)
        if not handle.accepted:
            return NavigationResult(False, self.get_pose(), "Nav2 rejected navigation goal")
        self._goal_handle = handle
        result_future = handle.get_result_async()
        self._goal_result_future = result_future
        if self._stopped:
            self.stop()
            raise RuntimeError("Navigation cancelled during goal acceptance")
        samples: list[list[float]] = []
        self._live_path = samples
        last_sample = 0.0

        def sample_pose():
            nonlocal last_sample
            if time.monotonic() - last_sample < 0.25:
                return
            last_sample = time.monotonic()
            from rclpy.time import Time
            if self._tf.can_transform(self.config.map_frame, self.config.base_frame, Time()):
                measured = self.get_pose()
                samples.append([measured.x, measured.y])

        try:
            result = self._await(result_future, self.config.navigation_timeout, sample_pose)
        except TimeoutError:
            try:
                self._await(handle.cancel_goal_async(), self.config.cancel_timeout)
                self._await(result_future, self.config.cancel_timeout)
            finally:
                if self._node.context.ok():
                    self._stop_pub.publish(self._twist_type())
            raise
        finally:
            # Retain an unconfirmed goal so mission.stop()/close() can retry cancellation.
            if result_future.done():
                self._goal_handle = None
                self._goal_result_future = None
        success = result.status == self._success_status
        pose = self.get_pose()
        samples.append([pose.x, pose.y])
        view = "review" if review else "primary"
        self._records.append({"point_id": point_id, "view": view, "success": success,
                              "nav2_status": int(result.status), "pose": vars(pose),
                              "goal": [target.x, target.y], "path": samples,
                              "path_source": "sampled_map_to_base_tf",
                              "position_error_m": math.hypot(pose.x-target.x, pose.y-target.y)})
        if success:
            self._current_point = point_id
            self._view = view
        return NavigationResult(success, pose, f"Nav2 status: {result.status}")

    def navigate_to(self, point_id: str) -> NavigationResult:
        return self._navigate(point_id, False)

    def navigate_to_review(self, point_id: str) -> NavigationResult:
        return self._navigate(point_id, True)

    def get_pose(self) -> Pose2D:
        from rclpy.duration import Duration
        from rclpy.time import Time
        transform = self._tf.lookup_transform(
            self.config.map_frame, self.config.base_frame, Time(),
            timeout=Duration(seconds=self.config.pose_timeout)
        ).transform
        q = transform.rotation
        yaw = math.atan2(2 * (q.w * q.z + q.x * q.y),
                         1 - 2 * (q.y * q.y + q.z * q.z))
        return Pose2D(transform.translation.x, transform.translation.y, yaw)

    def _capture(self, view: str) -> ImageFrame:
        if self._stopped or self._current_point is None or self._view != view:
            raise RuntimeError(f"Navigate to the {view} observation pose before capture")
        with self._image_condition:
            sequence = self._image_sequence
            fresh = self._image_condition.wait_for(
                lambda: self._image_sequence > sequence or self._stopped,
                timeout=self.config.image_timeout)
            if not fresh or self._stopped:
                raise TimeoutError(f"No fresh camera image on {self.config.image_topic}")
            message = self._latest_image
        stamp_ns = message.header.stamp.sec * 1_000_000_000 + message.header.stamp.nanosec
        age = (self._node.get_clock().now().nanoseconds - stamp_ns) / 1e9
        if self.config.max_image_age_seconds is not None and (
            stamp_ns <= 0 or age < -0.5 or age > self.config.max_image_age_seconds
        ):
            raise TimeoutError(f"Invalid or stale image timestamp: age={age:.3f}s")
        import cv2
        frame = self._bridge.imgmsg_to_cv2(message, desired_encoding="bgr8")
        path = self._evidence_dir / f"{self._current_point}-{view}-{time.time_ns()}.jpg"
        if not cv2.imwrite(str(path), frame):
            raise OSError(f"Could not save camera image: {path}")
        path.with_suffix('.json').write_text(json.dumps({
            'topic': self.config.image_topic, 'frame_id': message.header.frame_id,
            'stamp_ns': stamp_ns, 'age_seconds': age, 'encoding': message.encoding,
            'view': view, 'point_id': self._current_point,
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        point=self._points[self._current_point]
        if point.detector=='gazebo_virtual_risk':
            from .gazebo_virtual_sensors import capture_virtual_evidence
            capture_virtual_evidence(path,point.detector_config['channel'])
        return ImageFrame(path, datetime.now().astimezone().isoformat(timespec="milliseconds"),
                          self.config.image_topic)

    def capture_image(self) -> ImageFrame:
        return self._capture("primary")

    def check_ready(self) -> dict:
        """Read-only readiness check; never initializes pose or sends a goal."""
        if not self._action.wait_for_server(timeout_sec=self.config.action_server_timeout):
            raise TimeoutError(f"Nav2 action unavailable: {self.config.action_name}")
        pose = self.get_pose()
        with self._image_condition:
            sequence = self._image_sequence
            if not self._image_condition.wait_for(
                lambda: self._image_sequence > sequence or self._stopped,
                timeout=self.config.image_timeout,
            ) or self._stopped:
                raise TimeoutError("No fresh camera message during readiness check")
        return {'action': self.config.action_name, 'pose': vars(pose), 'image_topic': self.config.image_topic}

    def capture_review_image(self) -> ImageFrame:
        return self._capture("review")

    def stop(self) -> None:
        self._stopped = True
        with self._image_condition:
            self._image_condition.notify_all()
        if self._node.context.ok():
            self._stop_pub.publish(self._twist_type())
        try:
            handle, result_future = self._goal_handle, self._goal_result_future
            if handle is not None and (result_future is None or not result_future.done()):
                self._await(handle.cancel_goal_async(), self.config.cancel_timeout)
                if result_future is not None:
                    self._await(result_future, self.config.cancel_timeout)
        finally:
            if self._node.context.ok():
                self._stop_pub.publish(self._twist_type())

    def close(self) -> None:
        try:
            self.stop()
        finally:
            self._executor.shutdown()
            self._thread.join(timeout=2)
            self._node.destroy_node()

    def navigation_records(self) -> list[dict]:
        return list(self._records)

    def initialize_pose(self, pose: Pose2D, timeout: float = 20.0) -> None:
        """Set a known simulation spawn pose; caller must ensure robot is there."""
        from geometry_msgs.msg import PoseWithCovarianceStamped
        publisher = self._node.create_publisher(PoseWithCovarianceStamped, '/initialpose', 10)
        deadline = time.monotonic() + timeout
        try:
            while publisher.get_subscription_count() == 0 or self._node.get_clock().now().nanoseconds == 0:
                if self._stopped or time.monotonic() >= deadline:
                    raise TimeoutError('AMCL or simulation clock unavailable')
                time.sleep(.1)
            for _ in range(5):
                if self._stopped:
                    raise RuntimeError('Initialization cancelled')
                message = PoseWithCovarianceStamped()
                message.header.frame_id = self.config.map_frame
                message.header.stamp = self._node.get_clock().now().to_msg()
                message.pose.pose.position.x = float(pose.x)
                message.pose.pose.position.y = float(pose.y)
                message.pose.pose.orientation.z = math.sin(pose.yaw / 2)
                message.pose.pose.orientation.w = math.cos(pose.yaw / 2)
                message.pose.covariance[0] = message.pose.covariance[7] = .01
                message.pose.covariance[35] = .01
                publisher.publish(message)
                time.sleep(.2)
        finally:
            self._node.destroy_publisher(publisher)

    def export_telemetry(self, preview_path: Path) -> dict:
        """Export measured data for UI; no ROS types escape the adapter."""
        from rclpy.time import Time
        data = {'pose': None, 'path': list(self._live_path),
                'navigation': self.navigation_records(), 'image_age_seconds': None}
        if self._tf.can_transform(self.config.map_frame, self.config.base_frame, Time()):
            data['pose'] = vars(self.get_pose())
        with self._image_condition:
            message, received = self._latest_image, self._received_at
        if message is not None and received is not None:
            import cv2
            frame = self._bridge.imgmsg_to_cv2(message, 'bgr8')
            temporary = preview_path.with_name('preview.tmp.jpg')
            if cv2.imwrite(str(temporary), frame):
                temporary.replace(preview_path)
            data['image_age_seconds'] = round(time.monotonic() - received, 3)
            data['preview'] = preview_path.name
        return data
