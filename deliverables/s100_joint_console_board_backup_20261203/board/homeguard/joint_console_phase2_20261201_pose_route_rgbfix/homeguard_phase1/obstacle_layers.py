"""Read the obstacle layers and inflation settings used by the navigation map."""

from collections import deque
from dataclasses import dataclass
from math import atan2, cos, isfinite, sin
from time import monotonic


MAP_FRAME = "map"
SCAN_TOPIC = "/scan"
CLOUD_TOPIC = "/s100_rgbd/obstacle_points"
FOOTPRINT_TOPIC = "/local_costmap/published_footprint"
INFLATION_FACTOR = "inflation_layer.cost_scaling_factor"
INFLATION_PARAMETERS = ("inflation_layer.inflation_radius", INFLATION_FACTOR)


def costmap_node(scope, namespace=""):
    return f"{namespace}/{scope}_costmap/{scope}_costmap"


def yaw(q):
    return atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def stamp_seconds(stamp):
    return stamp.sec + stamp.nanosec * 1e-9


@dataclass(frozen=True)
class Costmap:
    width: int
    height: int
    resolution: float
    x: float
    y: float
    yaw: float
    cells: bytes


@dataclass(frozen=True)
class ObstacleLayers:
    scan: tuple = ()
    cloud: tuple = ()
    footprint: tuple = ()
    global_costmap: Costmap | None = None
    local_costmap: Costmap | None = None
    global_inflation: tuple | None = None
    local_inflation: tuple | None = None


def project_xyz(x, y, z, transform):
    if transform is None:
        return x, y
    q, t = transform.rotation, transform.translation
    # Rotate the full 3D point before dropping height, including a tilted camera frame.
    ux, uy, uz = 2 * (q.y*z - q.z*y), 2 * (q.z*x - q.x*z), 2 * (q.x*y - q.y*x)
    return (x + q.w*ux + q.y*uz - q.z*uy + t.x,
            y + q.w*uy + q.z*ux - q.x*uz + t.y)


def scan_points(msg, transform):
    return tuple(project_xyz(distance * cos(angle), distance * sin(angle), 0, transform)
                 for index, distance in enumerate(msg.ranges)
                 if isfinite(distance) and 0 < distance and msg.range_min <= distance <= msg.range_max
                 for angle in (msg.angle_min + index * msg.angle_increment,)
                 if isfinite(angle))


def footprint_points(msg, transform):
    return tuple(project_xyz(p.x, p.y, p.z, transform) for p in msg.polygon.points
                 if all(map(isfinite, (p.x, p.y, p.z))))


def read_costmap(msg, transform):
    info = msg.metadata
    if (not info.size_x or not info.size_y or info.size_x * info.size_y != len(msg.data)
            or not isfinite(info.resolution) or info.resolution <= 0):
        return None
    origin = info.origin.position
    x, y = project_xyz(origin.x, origin.y, origin.z, transform)
    heading = yaw(info.origin.orientation) + (yaw(transform.rotation) if transform else 0)
    if not all(map(isfinite, (x, y, heading))):
        return None
    return Costmap(info.size_x, info.size_y, info.resolution, x, y, heading,
                   bytes(memoryview(msg.data)))


class StampedLayer:
    def __init__(self, converter, max_age):
        self.converter = converter
        self.max_age = max_age
        self.pending = deque(maxlen=12)
        self.value = None
        self.stamp = 0

    def receive(self, msg):
        stamp = stamp_seconds(msg.header.stamp)
        if msg.header.frame_id and stamp > self.stamp:
            self.pending.append((stamp, msg))

    def clear(self):
        self.pending.clear()
        self.value = None
        self.stamp = 0

    def snapshot(self, ros_now, transform_at):
        while self.pending and ros_now - self.pending[0][0] > self.max_age:
            self.pending.popleft()
        for index in range(len(self.pending) - 1, -1, -1):
            stamp, msg = self.pending[index]
            if stamp <= self.stamp or not -.25 <= ros_now - stamp <= self.max_age:
                continue
            ready, transform = transform_at(msg.header)
            if ready:
                self.stamp, self.value = stamp, self.converter(msg, transform)
                for _ in range(index + 1):
                    self.pending.popleft()
                break
        if ros_now - self.stamp > self.max_age or ros_now < self.stamp - .25:
            self.value = None
        return self.value


class InflationReader:
    def __init__(self, node, service):
        from rcl_interfaces.srv import GetParameters

        self.client = node.create_client(GetParameters, service)
        self.request = GetParameters.Request(names=list(INFLATION_PARAMETERS))
        self.future = None
        self.next_read = 0
        self.values = None

    def snapshot(self, now):
        from rcl_interfaces.msg import ParameterType

        if not self.client.service_is_ready():
            self.values = None
            if self.future is not None:
                self.client.remove_pending_request(self.future)
                self.future = None
            return None
        if self.future is not None and self.future.done():
            response = self.future.result() if self.future.exception() is None else None
            values = (tuple(p.double_value for p in response.values
                            if p.type == ParameterType.PARAMETER_DOUBLE) if response else ())
            self.values = (values if len(values) == len(INFLATION_PARAMETERS)
                           and all(isfinite(value) and value >= 0 for value in values) else None)
            self.future = None
        if now >= self.next_read:
            if self.future is not None:
                self.client.remove_pending_request(self.future)
                self.values = None
            self.future = self.client.call_async(self.request)
            self.next_read = now + 2.0
        return self.values


class ObstacleReader:
    def __init__(self, node, buffer, *, namespace="", sensors=True):
        from geometry_msgs.msg import PolygonStamped
        from nav2_msgs.msg import Costmap as CostmapMsg
        from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
        from rclpy.time import Time
        from sensor_msgs.msg import LaserScan, PointCloud2
        from sensor_msgs_py.point_cloud2 import read_points
        from tf2_ros import TransformException

        def transform_at(header):
            if header.frame_id == MAP_FRAME:
                return True, None
            try:
                found = buffer.lookup_transform(MAP_FRAME, header.frame_id, Time.from_msg(header.stamp))
                return True, found.transform
            except TransformException:
                return False, None

        def cloud_points(msg, transform):
            if not {field.name for field in msg.fields}.issuperset(("x", "y", "z")):
                return ()
            try:
                samples = read_points(msg, field_names=("x", "y", "z"), skip_nans=False)[["x", "y", "z"]]
                step = max(1, (msg.width * msg.height + 599) // 600)
                return tuple(project_xyz(x, y, z, transform) for x, y, z in samples[::step]
                             if all(map(isfinite, (x, y, z))))
            except (AssertionError, TypeError, ValueError):
                return ()

        self.transform_at = transform_at
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.layers = {}
        sources = [
            ("footprint", PolygonStamped, namespace + FOOTPRINT_TOPIC, QoSProfile(depth=1), footprint_points, 1.5),
            ("global_costmap", CostmapMsg, namespace + "/global_costmap/costmap_raw", latched, read_costmap, 3.0),
            ("local_costmap", CostmapMsg, namespace + "/local_costmap/costmap_raw", latched, read_costmap, 1.5),
        ]
        if sensors:
            sources.extend([("scan", LaserScan, SCAN_TOPIC, qos_profile_sensor_data, scan_points, .75),
                            ("cloud", PointCloud2, CLOUD_TOPIC, qos_profile_sensor_data, cloud_points, 1.5)])
        for name, kind, topic, qos, convert, age in sources:
            layer = self.layers[name] = StampedLayer(convert, age)
            node.create_subscription(kind, topic, layer.receive, qos)
        self.inflation = {f"{name}_inflation": InflationReader(
            node, f"{costmap_node(name, namespace)}/get_parameters") for name in ("global", "local")}

    def clear(self):
        for layer in self.layers.values():
            layer.clear()

    def snapshot(self, ros_now, has_map):
        now = monotonic()
        geometry = ({name: layer.snapshot(ros_now, self.transform_at) for name, layer in self.layers.items()}
                    if has_map else {})
        for name in ("scan", "cloud", "footprint"):
            geometry[name] = geometry.get(name) or ()
        return ObstacleLayers(**geometry, **{name: reader.snapshot(now) for name, reader in self.inflation.items()})
