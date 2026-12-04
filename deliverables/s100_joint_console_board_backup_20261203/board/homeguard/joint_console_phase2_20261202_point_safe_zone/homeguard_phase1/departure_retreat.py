"""Evidence and collision checks for a single short departure retreat."""

from collections import deque
from dataclasses import dataclass
from math import atan2, ceil, copysign, cos, hypot, isfinite, pi, remainder, sin, tau
from types import SimpleNamespace

import numpy as np
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import LaserScan
from tf2_ros import TransformException

from .heading_correction import swept_turn_clear
from .obstacle_layers import SCAN_TOPIC, yaw
from .telemetry import BASE_FRAME


FRAME = "odom_combined"
HISTORY_NS = 15_000_000_000
SPEED = 0.05
MAX_DISTANCE = 0.30
STEP = 0.0125
# Physical S100 footprint, excluding the costmap padding.
BODY = (-.28, .12, -.16, .16)


def to_world(x, y, pose):
    px, py, h = pose
    c, s = cos(h), sin(h)
    return px + c*x - s*y, py + s*x + c*y


def to_local(x, y, pose):
    px, py, h = pose
    c, s = cos(h), sin(h)
    return c*(x-px) + s*(y-py), -s*(x-px) + c*(y-py)


def frame_pose(tf, frame, stamp):
    t = tf.lookup_transform(FRAME, frame, stamp).transform
    return t.translation.x, t.translation.y, yaw(t.rotation)


def compose(origin, pose):
    x, y = to_world(*pose[:2], origin)
    return x, y, origin[2]+pose[2]


@dataclass
class Sample:
    stamp: int
    base: tuple
    laser: tuple
    moving: bool
    angle: float
    increment: float
    minimum: float
    ranges: np.ndarray


class RecentTrail:
    def __init__(self, nav):
        self.nav = nav
        self.samples = deque(maxlen=100)
        self.pending = None
        self.sub = nav.node.create_subscription(LaserScan, SCAN_TOPIC, self.scan, qos_profile_sensor_data)

    def scan(self, message):
        # Process the preceding scan after its matching odometry TF has arrived.
        pending = self.pending
        self.pending = message, self.nav.odom
        if pending is None:
            return
        m, odom = pending
        time = Time.from_msg(m.header.stamp)
        stamp = time.nanoseconds
        if self.samples and stamp <= self.samples[-1].stamp:
            if stamp < self.samples[-1].stamp:
                self.samples.clear()
            return
        if self.samples and stamp-self.samples[-1].stamp < 180_000_000:
            return
        now = self.nav.node.get_clock().now().nanoseconds
        if not 0 <= now-stamp <= 400_000_000 or odom is None or abs(odom[0]-stamp)>180_000_000:
            return
        if not (isfinite(m.range_min) and isfinite(m.range_max) and 0 < m.range_min < m.range_max):
            return
        if not (0 < m.angle_increment < .05 and len(m.ranges)>2 and isfinite(m.angle_min)):
            return
        try:
            base = frame_pose(self.nav.tf, BASE_FRAME, time)
            laser = frame_pose(self.nav.tf, m.header.frame_id, time)
        except TransformException:
            return
        if not all(map(isfinite, (*base, *laser))):
            return
        if self.samples:
            prev = self.samples[-1]
            if stamp-prev.stamp > 700_000_000 or hypot(base[0]-prev.base[0],base[1]-prev.base[1]) > .30:
                self.samples.clear()
        ranges = np.array(m.ranges, dtype=float)
        ranges[~np.isfinite(ranges) | (ranges<m.range_min) | (ranges>m.range_max)] = np.nan
        self.samples.append(Sample(stamp, base, laser, odom[1]>.015, m.angle_min,
                                   m.angle_increment, m.range_min, ranges))


def bounds(outline):
    xs, ys = zip(*outline)
    return min(xs), max(xs), min(ys), max(ys)


def reverse_arc(distance, radius, side):
    # Reversing with negative yaw moves the rear to the left (positive y).
    length = np.linspace(0., distance, ceil(distance/.012)+1)
    return [(-radius*sin(d/radius), side*radius*(1-cos(d/radius)), -side*d/radius) for d in length]


def retrace(samples, origin, length, side, now):
    """Follow a recent forward approach in reverse, up to the candidate length."""
    path = [(0.,0.,0.)]
    travelled = 0.
    for sample in reversed(samples):
        if not 0 <= now-sample.stamp < HISTORY_NS:
            break
        if not sample.moving:
            continue
        x,y = to_local(*sample.base[:2],origin)
        h = remainder(sample.base[2]-origin[2],tau)
        px,py,ph = path[-1]
        dx,dy = x-px,y-py
        step = hypot(dx,dy)
        if step<.008:
            continue
        forward,lateral = to_local(x,y,(px,py,ph))
        dh = remainder(h-ph,tau)
        if step>.10 or forward>-.7*step or abs(lateral)>.018 or abs(dh)>3.2*step+.025:
            break
        take = min(step,length-travelled)
        n = max(1,ceil(take/.012))
        path.extend((px+dx*take*i/(n*step), py+dy*take*i/(n*step), ph+dh*take*i/(n*step))
                    for i in range(1,n+1))
        travelled += take
        if travelled >= length-1e-6:
            end = path[-1]
            if end[1]*side>.003 and end[2]*side<-.05:
                return path
            break
    return None


def newly_swept(path, outline, origin):
    # Evaluate the physical footprint; Nav2 publishes it with 1 cm padding.
    x0,x1,y0,y1 = BODY
    reach = max(hypot(x,y) for x,y in outline) + MAX_DISTANCE + .05
    axis = np.arange(-reach, reach+STEP, STEP)
    x,y = np.meshgrid(axis,axis)
    inside_start = (x0<=x)&(x<=x1)&(y0<=y)&(y<=y1)
    swept = np.zeros_like(inside_start)
    for pose in path:
        xx,yy = to_local(x,y,pose)
        swept |= (x0<=xx)&(xx<=x1)&(y0<=yy)&(yy<=y1)
    return to_world(x[swept & ~inside_start],y[swept & ~inside_start],origin)


def evidence_until(samples, points, outline, now):
    # Every newly entered patch needs independent free-ray and traversal evidence.
    x,y = points
    if not x.size:
        return 0
    seen = np.zeros(x.shape,dtype=np.int64)
    passed = np.zeros_like(seen)
    x0,x1,y0,y1 = BODY
    previous = None
    for sample in samples:
        if not 0 <= now-sample.stamp < HISTORY_NS:
            continue
        if sample.moving:
            poses = [sample.base]
            if previous is not None and previous.moving and 0 < sample.stamp-previous.stamp <= 350_000_000:
                dx,dy = sample.base[0]-previous.base[0],sample.base[1]-previous.base[1]
                dh = remainder(sample.base[2]-previous.base[2],tau)
                if hypot(dx,dy) <= .14 and abs(dh) <= .30:
                    steps = max(1,ceil(hypot(dx,dy)/.006),ceil(abs(dh)/.025))
                    poses.extend((previous.base[0]+dx*i/steps, previous.base[1]+dy*i/steps,
                                  previous.base[2]+dh*i/steps) for i in range(1,steps))
            for pose in poses:
                bx,by = to_local(x,y,pose)
                passed[(bx>=x0)&(bx<=x1)&(by>=y0)&(by<=y1)] = sample.stamp
        previous = sample
        sx,sy = to_local(x,y,sample.laser)
        distance = np.hypot(sx,sy)
        indices = np.floor(np.mod(np.arctan2(sy,sx)-sample.angle,tau)/sample.increment).astype(int)
        inside = indices < len(sample.ranges)-1
        idx = np.clip(indices,0,len(sample.ranges)-2)
        lo,hi = sample.ranges[idx],sample.ranges[idx+1]
        clear = inside & np.isfinite(lo) & np.isfinite(hi) & (distance>=sample.minimum) & (np.minimum(lo,hi)>distance+.025)
        seen[clear] = sample.stamp
        hit = inside & ((np.abs(lo-distance)<.025)|(np.abs(hi-distance)<.025))
        seen[hit] = 0
    oldest = int(np.minimum(seen,passed).min())
    return oldest+HISTORY_NS if oldest else 0


def open_side(scene):
    outline,scan,grid,center,heading = scene
    x0,x1,y0,y1 = bounds(outline)
    # Require multiple real returns on the obstructed side and distinct clear
    # sight lines across the opposite side. Masked or missing rays give no vote.
    for side in (1,-1):
        wall = [x for x,y in scan if x0-.12<x<x1+.12 and 0 < -side*y < max(-y0,y1)+.20]
        directions = {int(atan2(side*y,x)*180/pi/6) for x,y in scan
                      if side*y > max(-y0,y1)+.30 and abs(x)<.6*abs(y)}
        if len(wall)<3 or len(directions)<4:
            continue
        if any(x0-.10<x<x1+.10 and 0 < side*y < max(-y0,y1)+.24 for x,y in scan):
            continue
        # Unknown and lethal cells beside the body cannot establish an open side.
        for x in np.arange(x0,x1+.02,grid.resolution/2):
            for y in np.arange(max(-y0,y1),max(-y0,y1)+.26,grid.resolution/2):
                wx,wy = to_world(x,side*y,(center.x,center.y,heading))
                gx,gy = to_local(wx,wy,(grid.x,grid.y,grid.yaw))
                col,row = int(np.floor(gx/grid.resolution)),int(np.floor(gy/grid.resolution))
                if not (0<=col<grid.width and 0<=row<grid.height and grid.cells[row*grid.width+col]<254):
                    return 0
        return side
    return 0


def pose_clear(scene, pose, angle=0.):
    outline,scan,grid,center,heading = scene
    wx,wy = to_world(*pose[:2],(center.x,center.y,heading))
    local = [to_local(x,y,pose) for x,y in scan if hypot(x,y)<1.]
    return swept_turn_clear(outline,angle,local,grid,SimpleNamespace(x=wx,y=wy),heading+pose[2])[0] is True


@dataclass
class Retreat:
    path: list
    distance: float
    expires: int
    side: int


def choose_retreat(scene, origin, samples, now, requested):
    side = open_side(scene)
    if not side:
        return None
    if len(scene[0]) != 4 or any(abs(a-b)>.004 for a,b in
                                zip(bounds(scene[0]),(-.29,.13,-.17,.17))):
        return None
    full = requested if requested*side>0 else requested+side*tau
    if pose_clear(scene,(0.,0.,0.),requested) and pose_clear(scene,(0.,0.,0.),full):
        return None
    for distance in (.10,.20,MAX_DISTANCE):
        paths = [retrace(samples,origin,distance,side,now),
                 reverse_arc(distance,.48,side),reverse_arc(distance,.75,side)]
        for path in paths:
            if path is None:
                continue
            end = path[-1]
            remaining = remainder(requested-end[2],tau)
            if remaining*side<0:
                remaining += side*tau
            if not pose_clear(scene,end,remaining) or not all(pose_clear(scene,p) for p in path):
                continue
            expiry = evidence_until(samples,newly_swept(path,scene[0],origin),scene[0],now)
            if expiry > now + (distance/.035+.6)*1e9:
                return Retreat([compose(origin,p) for p in path],distance,expiry,side)
    return None


def try_retreat(nav, clearance, requested, leg):
    from builtin_interfaces.msg import Time as Stamp
    from nav2_msgs.action import FollowPath
    from nav_msgs.msg import Path
    from rclpy.action import ActionClient
    from .phase2_nav import ActionAborted, NavigationError, TurnWheelMotion

    class StopRetreat(NavigationError):
        pass

    scene, _ = clearance.scene()
    if scene is None or not nav.retreat_trail.samples or not open_side(scene):
        return False
    def current():
        transform = nav.tf.lookup_transform(FRAME,BASE_FRAME,Time())
        age = nav.node.get_clock().now().nanoseconds-Time.from_msg(transform.header.stamp).nanoseconds
        if not 0 <= age <= 350_000_000:
            raise NavigationError("短退的里程计变换过期")
        t = transform.transform
        pose = t.translation.x,t.translation.y,yaw(t.rotation)
        if not all(map(isfinite,pose)):
            raise NavigationError("短退位姿无效")
        return pose

    try:
        origin = current()
    except (TransformException, NavigationError):
        return False
    history = tuple(nav.retreat_trail.samples)
    now = nav.node.get_clock().now().nanoseconds
    plan = choose_retreat(scene,origin,history,now,requested)
    if plan is None:
        return False
    client = ActionClient(nav.node,FollowPath,"/follow_path")
    try:
        if not client.wait_for_server(timeout_sec=1.):
            return False
        route = Path()
        route.header.frame_id = FRAME
        for waypoint in plan.path:
            stamped = nav._goal_pose(waypoint)
            stamped.header.frame_id = FRAME
            stamped.header.stamp = Stamp()  # Track the short path in continuous local odometry.
            route.poses.append(stamped)
        goal = FollowPath.Goal(path=route,controller_id="DepartureRetreat",
                               goal_checker_id="departure_retreat_checker")
        wheels = TurnWheelMotion(nav.odom)
        last_check = 0
        def guard(_):
            nonlocal last_check
            clock = nav.node.get_clock().now().nanoseconds
            if clock >= plan.expires or not wheels.continuous:
                raise NavigationError("短退凭据过期或轮速不连续")
            if wheels.travel >= plan.distance-.012:
                raise StopRetreat("短退已达到预留制动距离")
            if nav.wheel_vx > .015 or wheels.speed > .08 or abs(nav.odom[2]) > .40:
                raise NavigationError("短退运动偏离低速范围")
            if any(nav.active_goals.values()):
                raise NavigationError("短退期间发现其他导航目标")
            if clock-last_check < 80_000_000:
                return
            last_check = clock
            live, reason = clearance.scene()
            if live is None:
                raise NavigationError(reason)
            actual = current()
            nearest = min(range(len(plan.path)),key=lambda i: hypot(
                actual[0]-plan.path[i][0],actual[1]-plan.path[i][1]))
            ref = plan.path[nearest]
            if hypot(ref[0]-actual[0],ref[1]-actual[1])>.025 or abs(remainder(ref[2]-actual[2],tau))>.10:
                raise StopRetreat("短退偏离已核实的通道")
            for wp in [actual]+plan.path[nearest:]:
                relative = (*to_local(*wp[:2],actual),wp[2]-actual[2])
                if not pose_clear(live,relative):
                    raise StopRetreat("短退通道出现障碍或未知区域")
            # Validate the actual footprint and a braking allowance against the
            # frozen pre-manoeuvre evidence; the retreat cannot authorize itself.
            length = .015
            segment = min(nearest,len(plan.path)-2)
            a,b = plan.path[segment:segment+2]
            curvature = remainder(b[2]-a[2],tau)/max(.001,hypot(b[0]-a[0],b[1]-a[1]))
            dh = curvature*length
            brake = compose(actual,(-length if abs(dh)<1e-6 else -sin(dh)/curvature,
                                    0. if abs(dh)<1e-6 else -(1-cos(dh))/curvature,dh))
            poses = [(*to_local(*wp[:2],origin),wp[2]-origin[2]) for wp in (actual,brake)]
            points = newly_swept(poses,live[0],origin)
            if points[0].size and evidence_until(history,points,live[0],clock)<=clock:
                raise StopRetreat("车尾进入近期记录之外的区域")
        nav.turn_wheels = wheels
        try:
            try:
                guard(None)
            except StopRetreat as exc:
                nav.event("departure_retreat_skipped",leg=leg,reason=str(exc))
                return False
            left = (plan.expires-nav.node.get_clock().now().nanoseconds)*1e-9
            if left < plan.distance/.035+.25:
                nav.event("departure_retreat_skipped",leg=leg,reason="短退凭据剩余时间不足")
                return False
            nav.event("departure_retreat_started",leg=leg,side="左" if plan.side==1 else "右",
                      distance_m=plan.distance,speed_mps=SPEED)
            try:
                nav._run_action(client,"/follow_path",goal,plan.path[-1],leg+"_retreat",
                                min(9.,plan.distance/.035+.8),"短退超时",
                                extra={"frame":FRAME,"distance_m":plan.distance},motion_guard=guard)
                result = "已到达短退终点"
            except (StopRetreat,ActionAborted) as exc:
                result = str(exc)  # Action terminal and stationary wheels confirmed by _run_action.
            if not wheels.continuous or wheels.travel>MAX_DISTANCE:
                raise NavigationError("短退停稳后测得行程超限或轮速不连续")
            nav.event("departure_retreat_stopped",leg=leg,distance_m=round(wheels.travel,3),reason=result)
            return True
        finally:
            nav.turn_wheels = None
    finally:
        client.destroy()
