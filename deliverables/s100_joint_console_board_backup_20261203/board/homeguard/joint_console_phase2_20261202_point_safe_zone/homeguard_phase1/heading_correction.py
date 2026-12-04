"""Check fresh sensor coverage and the space needed by an in-place turn."""

from collections import deque
from math import ceil, cos, floor, hypot, isfinite, radians, sin, sqrt

from geometry_msgs.msg import PolygonStamped
from nav2_msgs.msg import Costmap
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import LaserScan
from tf2_ros import TransformException

from .follow_velocity import fresh_scan
from .obstacle_layers import FOOTPRINT_TOPIC, SCAN_TOPIC, footprint_points, read_costmap, scan_points
from .telemetry import BASE_FRAME, yaw


SPIN_ACTION = "/homeguard_heading_spin"
CLEARANCE_MARGIN = 0.025


def costmap_clear(costmap, x, y, radius):
    # Include cells that only touch the swept circle, even if their centers lie outside it.
    c, s = cos(costmap.yaw), sin(costmap.yaw)
    dx, dy = x - costmap.x, y - costmap.y
    x, y = (c * dx + s * dy) / costmap.resolution, (-s * dx + c * dy) / costmap.resolution
    radius = radius / costmap.resolution + sqrt(0.5)
    first_col, last_col = ceil(x - radius - 0.5), floor(x + radius - 0.5)
    first_row, last_row = ceil(y - radius - 0.5), floor(y + radius - 0.5)
    if first_col < 0 or first_row < 0 or last_col >= costmap.width or last_row >= costmap.height:
        return False
    for row in range(first_row, last_row + 1):
        for col in range(first_col, last_col + 1):
            if (costmap.cells[row * costmap.width + col] >= 254
                    and hypot(col + 0.5 - x, row + 0.5 - y) <= radius):
                return False
    return True


def swept_turn_clear(outline, angle, scan, grid, center, base_yaw):
    """Check the requested arc in the robot frame, including gaps between sampled angles."""
    if not isfinite(base_yaw) or not isfinite(angle):
        return None, "旋转坐标无效"
    xs, ys = zip(*outline)
    bounds = min(xs), max(xs), min(ys), max(ys)
    radius = max(hypot(x, y) for x, y in outline)
    steps = max(1, ceil(abs(angle) / radians(5)))
    # Every intermediate footprint lies within this distance of its nearest sample.
    margin = CLEARANCE_MARGIN + radius * abs(angle) / (2 * steps)
    rotations = [(cos(angle*i/steps), sin(angle*i/steps)) for i in range(steps+1)]

    def hit(x, y, padding):
        if hypot(x, y) > radius + padding:
            return False
        left, right, bottom, top = bounds
        for c, s in rotations:
            xx, yy = c*x + s*y, -s*x + c*y
            if left-padding <= xx <= right+padding and bottom-padding <= yy <= top+padding:
                return True
        return False

    if any(hit(x, y, margin) for x, y in scan):
        return False, "雷达检测到转向轨迹内的障碍"
    # Grid cell centers are expressed in the grid's rotated axes.
    gcos, gsin = cos(grid.yaw), sin(grid.yaw)
    dx, dy = center.x-grid.x, center.y-grid.y
    gx, gy = gcos*dx+gsin*dy, -gsin*dx+gcos*dy
    padding = margin + grid.resolution * sqrt(0.5)
    extent = radius + padding
    c, s = cos(grid.yaw-base_yaw), sin(grid.yaw-base_yaw)
    for row in range(floor((gy-extent)/grid.resolution), floor((gy+extent)/grid.resolution)+1):
        for col in range(floor((gx-extent)/grid.resolution), floor((gx+extent)/grid.resolution)+1):
            if 0 <= col < grid.width and 0 <= row < grid.height and grid.cells[row*grid.width + col] < 254:
                continue
            x, y = (col+0.5)*grid.resolution-gx, (row+0.5)*grid.resolution-gy
            if hit(c*x-s*y, s*x+c*y, padding):
                return False, "局部代价地图显示转向轨迹受阻或未知"
    return True, ""


class HeadingClearance:
    def __init__(self, node, tf):
        self.node, self.tf = node, tf
        self.scan = self.costmap = None
        self.footprints = deque(maxlen=4)
        self.subscriptions = [
            node.create_subscription(LaserScan, SCAN_TOPIC, self.receive_scan, qos_profile_sensor_data),
            node.create_subscription(PolygonStamped, FOOTPRINT_TOPIC, self.receive_footprint, 1),
            node.create_subscription(Costmap, "/local_costmap/costmap_raw", self.receive_costmap,
                                     QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)),
        ]

    def receive_scan(self, message):
        self.scan = message

    def receive_footprint(self, message):
        self.footprints.append(message)

    def receive_costmap(self, message):
        self.costmap = message, read_costmap(message, None)

    @staticmethod
    def fresh(message, now, max_age):
        return (message is not None and bool(message.header.frame_id)
                and 0 <= now - Time.from_msg(message.header.stamp).nanoseconds <= max_age)

    def scene(self):
        """Return synchronized obstacle and footprint data in the robot and costmap frames."""
        now = self.node.get_clock().now().nanoseconds
        if not self.fresh(self.scan, now, 350_000_000) or not fresh_scan(self.scan):
            return None, "激光雷达数据不新鲜或无效"
        if (not all(isfinite(value) for value in (self.scan.angle_min, self.scan.angle_increment))
                or self.scan.angle_increment <= 0):
            return None, "激光雷达扫描角度无效"
        if not self.footprints or not self.fresh(self.footprints[-1], now, 800_000_000):
            return None, "车身轮廓数据不新鲜"
        if self.costmap is None or not self.fresh(self.costmap[0], now, 800_000_000):
            return None, "局部代价地图数据不新鲜"
        message, grid = self.costmap
        if grid is None:
            return None, "局部代价地图无效"
        try:
            source_tf = self.tf.lookup_transform(
                BASE_FRAME, self.scan.header.frame_id, Time.from_msg(self.scan.header.stamp))
            center_tf = self.tf.lookup_transform(message.header.frame_id, BASE_FRAME, Time())
        except TransformException:
            return None, "缺少雷达或局部代价地图的坐标变换"
        if not self.fresh(center_tf, now, 350_000_000):
            return None, "局部里程计变换已过期"
        # A published footprint can precede TF at the same stamp by one odometry tick.
        # Use the newest synchronized footprint and always check the current scan and grid.
        for footprint in reversed(self.footprints):
            if not self.fresh(footprint, now, 800_000_000):
                continue
            try:
                footprint_tf = self.tf.lookup_transform(
                    BASE_FRAME, footprint.header.frame_id, Time.from_msg(footprint.header.stamp))
            except TransformException:
                continue
            outline = footprint_points(footprint, footprint_tf.transform)
            break
        else:
            return None, "缺少与车身轮廓同步的坐标变换"
        if len(outline) < 3 or not all(isfinite(value) for point in outline for value in point):
            return None, "车身轮廓无效"
        radius = max(hypot(x, y) for x, y in outline) + CLEARANCE_MARGIN
        center = center_tf.transform.translation
        if not all(map(isfinite, (center.x, center.y, radius))):
            return None, "旋转中心无效"
        scan = scan_points(self.scan, source_tf.transform)
        return (outline, scan, grid, center, yaw(center_tf.transform.rotation)), ""

    def clearance(self, angle=None):
        scene, reason = self.scene()
        if scene is None:
            return None, reason
        outline, scan, grid, center, heading = scene
        radius = max(hypot(x, y) for x, y in outline) + CLEARANCE_MARGIN
        if angle is not None:
            return swept_turn_clear(outline, angle, scan, grid, center, heading)
        if any(hypot(x, y) <= radius for x, y in scan):
            return False, "雷达检测到原地旋转范围内的障碍"
        if not costmap_clear(grid, center.x, center.y, radius):
            return False, "局部代价地图显示旋转范围受阻或未知"
        return True, ""

    def close(self):
        for subscription in self.subscriptions:
            self.node.destroy_subscription(subscription)
