"""Read WHEELTEC ROS telemetry and expose a loopback-only link to the RK3588."""
import io
import json
import math
import os
import re
import subprocess
import tarfile
from dataclasses import dataclass
from fcntl import LOCK_NB, LOCK_SH, flock
from pathlib import Path
from threading import Condition, Lock, Thread
from time import monotonic, monotonic_ns, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from action_msgs.msg import GoalStatus, GoalStatusArray
import cv2
import numpy as np
import rclpy
from geometry_msgs.msg import Twist
from rclpy.duration import Duration
from rclpy.executors import ExternalShutdownException
from rclpy.qos import (DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy,
                       qos_profile_action_status_default, qos_profile_sensor_data)
from sensor_msgs.msg import Image, LaserScan

from common import (FAMILY_KEYBOARD, FAMILY_SPEED_LIMIT, Handler, MISSION_ID, PREVIEW_HEADERS, PREVIEW_PACKET, PREVIEW_PROFILES,
                    PREVIEW_RATES, Server, preview_options, preview_stream, read_json, report_file, request)
from mobile_drive import (DIRECTIONS, FORWARD_SPEEDS, LEASE_SECONDS, RENEW_MS, SPEED_PROFILE,
                          SPEED_IDS_BY_DIRECTION, SPEEDS, MobileDrive)

from motion_interlock import motion_busy, release_motion, try_claim_motion

HOMEGUARD = Path.home() / 'homeguard'
CONSOLE = HOMEGUARD / 'joint_console_phase2_20261201_small_face'
MISSIONS = HOMEGUARD / 'missions'
MAPPING = Path.home() / 'hec_extension_20261123/Intermediate_file/homeguard_site_mapping/session.json'
QT = 'http://127.0.0.1:8767'
KEYBOARD = '/homeguard_drive/keyboard_velocity'
MOBILE_FORWARD = '/homeguard_drive/mobile_forward_velocity'
BASE = '/homeguard_drive/base_velocity'
NAVIGATION = '/map1124_parking/disabled/cmd_vel'
NAVIGATION_RAW = '/wheeltec_multi_demo/cmd_vel_raw'
NAV_ACTIONS = ('navigate_to_pose', 'navigate_through_poses', 'follow_path', 'follow_waypoints',
               'spin', 'homeguard_heading_spin', 'backup', 'drive_on_heading', 'wait', 'homeguard_rviz/navigate_to_pose',
               'homeguard_rviz/follow_waypoints')
ACTIVE_GOAL = {GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING}
BODY_LEASE = Path(f'/run/user/{os.getuid()}') / 'homeguard-astra-body.lock'
VOICE_CAMERA_UNITS = ('s100-voice-pose.service', 's100-voice-body.service')
DRIVE_SPEEDS = {'slow': (.04, .16), 'medium': (.06, .24), 'fast': (.08, .32),
                'forward12': (.12, .32), 'forward20': (.20, .32), 'forward30': (FAMILY_SPEED_LIMIT, .32)}
NORMAL_CLEARANCE = .38
COLOR_TOPIC = '/camera/color/image_raw'
FRAME_MAX_AGE = .65
CAMERA_HOLD = 1.2
VELOCITY_DRAIN_SECONDS = .35
COLOR_LAYOUTS = {'rgb8': (3, cv2.COLOR_RGB2BGR), 'bgr8': (3, None), 'mono8': (1, None)}


def body_camera_busy():
    try:
        with BODY_LEASE.open('rb') as handle:
            flock(handle, LOCK_SH | LOCK_NB)
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def voice_camera_idle():
    try:
        result = subprocess.run(['systemctl', '--user', 'show', '-p', 'ActiveState', '--value', *VOICE_CAMERA_UNITS],
                                capture_output=True, text=True, timeout=.18, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    states = result.stdout.split()
    return result.returncode == 0 and len(states) == len(VOICE_CAMERA_UNITS) and all(
        state in ('inactive', 'failed') for state in states)


def drive_clearance(linear_speed):
    return NORMAL_CLEARANCE + max(0., linear_speed - .08)


@dataclass(frozen=True)
class DriveLease:
    ident: str
    direction: str
    speed: str
    deadline: float

    def clearance(self):
        speed = DRIVE_SPEEDS[self.speed][0] if self.direction == 'forward' else .08
        return drive_clearance(speed)


@dataclass(frozen=True)
class CameraFrame:
    sequence: str
    received_at: float
    image: Image


@dataclass(frozen=True)
class EncodedPreview:
    sequence: str
    received_at: float
    encoded_at: float
    jpeg: bytes
    width: int
    height: int


class FamilyCamera:
    def __init__(self, node):
        self.node = node
        self.changed = Condition()
        self.demand_until = 0.
        self.subscription = None
        self.opened_at = 0.
        self.latest = None
        self.previews = {}
        self.pending = []
        self.encoding = None
        self.closed = False
        self.update_timer = node.create_timer(.10, self.update_subscription)
        self.worker = Thread(target=self.encode_previews, name='family-jpeg', daemon=True)
        self.worker.start()

    def update_subscription(self):
        # Create and destroy the reader on the ROS executor, alongside its callback.
        with self.changed:
            now = monotonic()
            if not self.closed and now < self.demand_until:
                if self.subscription is None:
                    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
                    self.subscription = self.node.create_subscription(Image, COLOR_TOPIC, self.receive, qos)
                    self.opened_at = now
            elif self.subscription is not None:
                self.node.destroy_subscription(self.subscription)
                self.subscription = None
                self.latest = None
                self.previews.clear()
                self.pending.clear()

    def receive(self, msg):
        layout = COLOR_LAYOUTS.get(msg.encoding)
        if (layout is None or msg.width <= 0 or msg.height <= 0
                or msg.step < msg.width * layout[0] or len(msg.data) < msg.step * msg.height):
            return
        with self.changed:
            now = monotonic()
            if not self.closed and now < self.demand_until:
                self.latest = CameraFrame(str(monotonic_ns()), now, msg)
                self.changed.notify_all()

    def recent(self, now, age=FRAME_MAX_AGE):
        with self.changed:
            return self.latest is not None and now - self.latest.received_at < age

    def available(self, now):
        # While idle, the graph indicates whether a source is available for a viewer to open.
        # Drive and patrol start still require a received, recent image.
        with self.changed:
            if self.latest is not None:
                return now - self.latest.received_at < 1.
            if self.subscription is not None and now - self.opened_at >= 1.:
                return False
        return self.node.count_publishers(COLOR_TOPIC) > 0

    def wait_for_frame(self):
        with self.changed:
            now = monotonic()
            self.demand_until = now + CAMERA_HOLD
            return self.changed.wait_for(
                lambda: self.closed or self.recent(monotonic()), timeout=1.) and not self.closed

    def keep_live(self):
        with self.changed:
            if not self.closed:
                self.demand_until = monotonic() + CAMERA_HOLD

    def frame(self, quality, after, timeout):
        with self.changed:
            now = monotonic()
            deadline = now + timeout
            self.demand_until = now + CAMERA_HOLD
            while not self.closed:
                source = self.latest
                cached = self.previews.get(quality)
                if source is not None and now - source.received_at < FRAME_MAX_AGE:
                    needs_encode = cached is None or (cached.sequence != source.sequence
                                                      and now - cached.encoded_at >= 1 / PREVIEW_RATES[-1])
                    if (needs_encode and source.sequence != after and
                            quality != self.encoding and quality not in self.pending):
                        self.pending.append(quality)
                        self.changed.notify_all()
                    if (cached is not None and now - cached.received_at < FRAME_MAX_AGE
                            and cached.sequence != after):
                        values = cached.sequence, str(cached.width), str(cached.height)
                        return cached.jpeg, tuple(zip(PREVIEW_HEADERS, values))
                if now >= deadline:
                    break
                self.changed.wait(min(deadline - now, 1 / PREVIEW_RATES[-1]))
                now = monotonic()
        return b'', ()

    def encode_previews(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.closed or self.pending)
                if self.closed:
                    return
                quality = self.pending.pop(0)
                source = self.latest
                now = monotonic()
                if source is None or now >= self.demand_until or now - source.received_at >= FRAME_MAX_AGE:
                    continue
                self.encoding = quality
            try:
                preview = self.encode_image(source.image, quality)
            except (ValueError, cv2.error) as error:
                self.node.get_logger().warning(f'Family camera JPEG failed: {error}', throttle_duration_sec=10)
                preview = None
            with self.changed:
                now = monotonic()
                if (preview is not None and not self.closed and self.subscription is not None
                        and self.opened_at <= source.received_at and now < self.demand_until
                        and now - source.received_at < FRAME_MAX_AGE):
                    self.previews[quality] = EncodedPreview(source.sequence, source.received_at, now, *preview)
                self.encoding = None
                self.changed.notify_all()

    @staticmethod
    def encode_image(msg, quality):
        channels, convert = COLOR_LAYOUTS[msg.encoding]
        image = np.ndarray((msg.height, msg.width, channels), dtype=np.uint8, buffer=msg.data,
                           strides=(msg.step, channels, 1))
        width_limit, jpeg_quality = PREVIEW_PROFILES[quality]
        width = min(width_limit, msg.width)
        height = max(1, round(width * msg.height / msg.width))
        if width != msg.width:
            image = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
        if convert is not None:
            image = cv2.cvtColor(image, convert)
        success, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
        return (data.tobytes(), width, height) if success else None

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify_all()
        self.worker.join()


class Vehicle:
    def __init__(self, node):
        self.node = node
        self.lock = Lock()
        self.scan_at = self.console_at = 0.
        self.clear = False
        self.clearance = 0.
        self.mobile_scan_clear = False
        self.voice_idle = False
        self.voice_at = 0.
        self.console = {}
        self.last_request = None
        self.lease = None
        self.released = {}
        self.mobile = MobileDrive()
        self.mobile_path = False
        self.mobile_forward_path = False
        self.mobile_path_at = 0.
        self.mobile_output = False
        self.nav_goals = {}
        self.nav_motion_at = float('-inf')
        self.moving = False
        self.motion_publisher = None
        self.motion_claim = None
        self.motion_claim_until = 0.
        self.transition_until = 0.
        self.launch = None
        self.launch_error = ''
        self.publisher = node.create_publisher(Twist, KEYBOARD, 1)
        self.family_publisher = node.create_publisher(Twist, FAMILY_KEYBOARD, 1)
        forward_qos = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=1, durability=DurabilityPolicy.VOLATILE,
                                 lifespan=Duration(nanoseconds=250_000_000))
        self.mobile_forward_publisher = node.create_publisher(Twist, MOBILE_FORWARD, forward_qos)
        self.camera = FamilyCamera(node)
        node.create_subscription(LaserScan, '/scan', self.scan, qos_profile_sensor_data)
        node.create_subscription(Twist, NAVIGATION, self.observe_nav_velocity, 1)
        for action in NAV_ACTIONS:
            node.create_subscription(GoalStatusArray, f'/{action}/_action/status',
                                     lambda msg, name=action: self.observe_goal(name, msg),
                                     qos_profile_action_status_default)
        node.create_timer(.05, self.tick)
        node.create_timer(.20, self.refresh_console)
        node.create_timer(.20, self.refresh_mobile_path)

    def observe_goal(self, action, message):
        with self.lock:
            self.nav_goals[action] = any(goal.status in ACTIVE_GOAL for goal in message.status_list)

    def observe_nav_velocity(self, message):
        if message.linear.x or message.angular.z:
            with self.lock:
                self.nav_motion_at = monotonic()

    def refresh_mobile_path(self):
        def names(endpoints):
            return {(item.node_namespace, item.node_name) for item in endpoints}

        selector = ('/', 'homeguard_velocity_selector')
        base_pubs = self.node.get_publishers_info_by_topic(BASE)
        base_subs = self.node.get_subscriptions_info_by_topic(BASE)
        key_pubs = self.node.get_publishers_info_by_topic(KEYBOARD)
        key_subs = self.node.get_subscriptions_info_by_topic(KEYBOARD)
        forward_pubs = self.node.get_publishers_info_by_topic(MOBILE_FORWARD)
        forward_subs = self.node.get_subscriptions_info_by_topic(MOBILE_FORWARD)
        nav_sources = names(self.node.get_publishers_info_by_topic(NAVIGATION))
        required_nav = {('/', 'velocity_smoother'), ('/', 'behavior_server')}
        allowed_nav = required_nav | {('/', 'homeguard_heading_behavior')}
        raw_pubs = self.node.get_publishers_info_by_topic(NAVIGATION_RAW)
        valid = (len(base_pubs) == 1 and names(base_pubs) == {selector}
                 and ('/', 'wheeltec_robot') in names(base_subs)
                 and len(key_pubs) == 1 and names(key_pubs) == {('/', self.node.get_name())}
                 and selector in names(key_subs)
                 and required_nav <= nav_sources <= allowed_nav
                 and len(raw_pubs) == 1 and names(raw_pubs) == {('/', 'controller_server')})
        with self.lock:
            self.mobile_path, self.mobile_path_at = valid, monotonic()
            self.mobile_forward_path = (
                valid and len(forward_pubs) == 1 and names(forward_pubs) == {('/', self.node.get_name())}
                and len(forward_subs) == 1 and names(forward_subs) == {selector})

    def scan(self, msg):
        ranges = [r for r in msg.ranges if math.isfinite(r) and msg.range_min <= r <= msg.range_max]
        available = sum((math.isinf(r) and r > 0) or (math.isfinite(r) and msg.range_min <= r <= msg.range_max)
                        for r in msg.ranges)
        below_minimum = any(math.isfinite(value) and 0 < value < msg.range_min for value in msg.ranges)
        with self.lock:
            self.scan_at = monotonic()
            # Conservative clearance for both forward motion and turns, independent of scanner yaw.
            self.clearance = min(ranges, default=math.inf) if msg.ranges and available / len(msg.ranges) >= .65 else 0.
            self.clear = self.clearance > NORMAL_CLEARANCE
            self.mobile_scan_clear = self.clear and bool(ranges) and not below_minimum

    def refresh_console(self):
        if self.last_request is not None and self.last_request.is_alive():
            return
        def poll():
            try:
                state = json.loads(request(QT, '/state', timeout=.18))
            except (OSError, ValueError):
                state = None
            if isinstance(state, dict):
                with self.lock:
                    self.console, self.console_at = state, monotonic()
            idle = voice_camera_idle()
            with self.lock:
                self.voice_idle, self.voice_at = idle, monotonic()
        self.last_request = Thread(target=poll, daemon=True)
        self.last_request.start()

    def ready(self, now):
        return (now >= self.transition_until and now - self.console_at < .55
                and self.console.get('manual') and self.camera.recent(now)
                and now - self.scan_at < .45 and self.clear and self.publisher.get_subscription_count() > 0
                and not MAPPING.is_file())

    def drive_publisher(self, lease):
        if DRIVE_SPEEDS[lease.speed][0] > .08:
            return self.family_publisher if self.family_publisher.get_subscription_count() > 0 else None
        return self.publisher

    def claim_manual_motion(self, now):
        if self.motion_claim is None:
            try:
                self.motion_claim = try_claim_motion()
            except OSError:
                return False
        if self.motion_claim is None:
            return False
        self.motion_claim_until = now + VELOCITY_DRAIN_SECONDS
        return True

    def release_manual_motion(self, now):
        if self.lease is not None or self.mobile.press is not None or self.moving:
            self.motion_claim_until = now + VELOCITY_DRAIN_SECONDS
        elif now >= self.motion_claim_until:
            release_motion(self.motion_claim)
            self.motion_claim = None

    def mobile_blocker(self, now):
        if self.motion_claim is None and motion_busy():
            return 'navigation_busy'
        if not self.mobile_path or now - self.mobile_path_at >= .45:
            return 'velocity_path_unavailable'
        if now < self.transition_until or any(self.nav_goals.values()) or now - self.nav_motion_at < .30:
            return 'navigation_busy'
        if not self.voice_idle or now - self.voice_at >= .55 or body_camera_busy():
            return 'body_follow_busy'
        if not self.mobile_scan_clear:
            return 'lidar_blocked'
        if not self.ready(now):
            return 'interlock'
        return None

    def mobile_forward_ready(self, now):
        return (self.mobile_forward_path and now - self.mobile_path_at < .45
                and self.mobile_forward_publisher.get_subscription_count() == 1)

    def mobile_direction_blocker(self, now, direction, speed):
        if direction != 'forward' or not isinstance(speed, str) or speed not in FORWARD_SPEEDS:
            return None
        linear_speed, _ = FORWARD_SPEEDS[speed]
        if not self.mobile_forward_ready(now):
            return 'high_speed_path_unavailable'
        if linear_speed > FAMILY_SPEED_LIMIT:
            return 'speed_limit'
        if self.clearance <= drive_clearance(linear_speed):
            return 'lidar_blocked'
        return None

    def zero_mobile_output(self):
        if self.mobile_output:
            self.motion_publisher.publish(Twist())
            self.motion_publisher = None
            self.moving = self.mobile_output = False

    def mobile_status(self):
        self.camera.keep_live()
        with self.lock:
            now = monotonic()
            reason = self.mobile_blocker(now)
            press = self.mobile.press
            if press is not None:
                reason = reason or self.mobile_direction_blocker(now, press.direction, press.speed) or 'controller_busy'
            elif self.lease is not None or self.moving:
                reason = reason or 'controller_busy'
            elif not self.console.get('canStart'):
                reason = reason or 'not_stationary'
            speed_ids = dict(SPEED_IDS_BY_DIRECTION)
            forward_ready = self.mobile_forward_ready(now)
            speed_ids['forward'] = tuple(name for name, (linear, _) in FORWARD_SPEEDS.items()
                                         if forward_ready and linear <= FAMILY_SPEED_LIMIT)
            supported_speeds = {speed for choices in speed_ids.values() for speed in choices}
            return {'protocol': 1, 'available': reason is None, 'reason': reason,
                    'motion_interlock': 1, 'speed_profile': SPEED_PROFILE, 'speed_ids_by_direction': speed_ids,
                    'forward_reason': None if speed_ids['forward'] else (
                        'speed_limit' if forward_ready else 'high_speed_path_unavailable'),
                    'claimed': press is not None,
                    'moving': self.moving, 'directions': [direction for direction, choices in speed_ids.items() if choices],
                    'speeds': {name: {'linear_mps': linear, 'angular_radps': angular}
                               for name, (linear, angular) in SPEEDS.items() if name in supported_speeds},
                    'lease_ms': round(LEASE_SECONDS * 1000), 'renew_ms': RENEW_MS}

    def mobile_command(self, data):
        if data.get('phase') in ('claim', 'hold'):
            self.camera.keep_live()
        with self.lock:
            now = monotonic()
            blocker = self.mobile_blocker(now)
            press = self.mobile.press
            if press is not None:
                active_blocker = blocker or self.mobile_direction_blocker(now, press.direction, press.speed)
                self.mobile.check(now, active_blocker is None)
            if self.mobile.press is None:
                self.zero_mobile_output()
            fresh_claim = data.get('phase') == 'claim' and self.mobile.press is None
            if fresh_claim:
                if not self.console.get('canStart'):
                    blocker = blocker or 'not_stationary'
                blocker = blocker or self.mobile_direction_blocker(now, data.get('direction'), data.get('speed'))
                if blocker is None and not self.claim_manual_motion(now):
                    blocker = 'navigation_busy'
            status, result = self.mobile.command(data, now, blocker is None,
                                                 self.lease is not None or (self.moving and not self.mobile_output))
            if result.get('reason') == 'interlock' and blocker is not None:
                result['reason'] = blocker
            if status == 200 and fresh_claim and self.mobile.press.direction == 'forward':
                # The forward selector opens a new press only after seeing an explicit zero.
                self.mobile_forward_publisher.publish(Twist())
            if self.mobile.press is None:
                self.zero_mobile_output()
            return status, result

    def yield_mobile(self):
        self.stop(pause=1.)

    def tick(self):
        with self.lock:
            now = monotonic()
            command = Twist()
            lease = self.lease
            publisher = None
            mobile = self.mobile.press
            if mobile is not None:
                blocker = self.mobile_blocker(now) or self.mobile_direction_blocker(now, mobile.direction, mobile.speed)
                self.mobile.check(now, blocker is None)
            mobile = self.mobile.press
            if mobile is not None and mobile.seq > 0:
                lease = mobile
                publisher = self.mobile_forward_publisher if mobile.direction == 'forward' else self.publisher
            elif lease and lease.deadline > now and self.ready(now) and self.clearance > lease.clearance():
                publisher = self.drive_publisher(lease)
            if publisher is not None:
                linear, angular = DIRECTIONS[lease.direction]
                speeds = SPEEDS if lease is mobile else DRIVE_SPEEDS
                linear_speed, angular_speed = speeds[lease.speed]
                command.linear.x, command.angular.z = linear * linear_speed, angular * angular_speed
            else:
                self.lease = None
            previous = self.motion_publisher
            if previous is not None and previous is not publisher:
                previous.publish(Twist())
            if publisher is not None:
                publisher.publish(command)
            if (publisher is not self.mobile_forward_publisher and previous is not self.mobile_forward_publisher
                    and self.mobile_forward_ready(now)):
                self.mobile_forward_publisher.publish(Twist())
            self.motion_publisher = publisher
            self.moving = publisher is not None
            self.mobile_output = lease is mobile and self.moving
            self.release_manual_motion(now)

    def stop(self, pause=0):
        with self.lock:
            now = monotonic()
            if self.lease is not None:
                self.released[self.lease.ident] = now
                self.lease = None
            self.mobile.retire(now)
            self.transition_until = max(self.transition_until, now + pause)
            (self.motion_publisher or self.publisher).publish(Twist())
            self.motion_publisher = None
            self.moving = self.mobile_output = False

    def drive(self, data):
        phase, ident, direction = data.get('phase'), data.get('id'), data.get('direction')
        speed = data.get('speed', 'fast')
        now = monotonic()
        if not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident):
            raise ValueError('遥控会话无效')
        with self.lock:
            self.released = {key: when for key, when in self.released.items() if now - when < 8}
            if phase == 'release':
                self.released[ident] = now
                if self.lease and self.lease.ident == ident:
                    self.lease = None
                return
            if self.mobile.press is not None:
                raise ValueError('遥控正在由另一设备使用，请重新按住')
            if phase not in ('press', 'hold') or not isinstance(direction, str) or direction not in DIRECTIONS:
                raise ValueError('遥控指令无效')
            if not isinstance(speed, str) or speed not in DRIVE_SPEEDS:
                raise ValueError('遥控速度档位无效')
            if self.lease and self.lease.deadline <= now:
                self.lease = None
            lease = self.lease
            if ident in self.released or (lease and lease.ident != ident) or (phase == 'hold' and not lease):
                raise ValueError('遥控已释放或正在由其他设备使用，请重新按住')
            if lease and (lease.direction != direction or lease.speed != speed):
                raise ValueError('请松开方向键，再按住以应用新档位')
            if not self.ready(now):
                self.lease = None
                raise ValueError('遥控需要实时画面、可用雷达、足够净空及已就绪的实车控制台')
            candidate = DriveLease(ident, direction, speed, now + .32)
            if self.drive_publisher(candidate) is None:
                raise ValueError('高速遥控通道未就绪')
            if self.clearance <= candidate.clearance():
                self.lease = None
                raise ValueError(f'此档位需要超过 {candidate.clearance():.2f} m 的雷达净空，请降低速度')
            if not self.claim_manual_motion(now):
                raise ValueError('另一控制端占用运动权限，请等待停稳')
            self.lease = candidate

    def state(self):
        now = monotonic()
        with self.lock:
            console = self.console if now - self.console_at < .8 else {}
            terminal = console.get('terminal')
            message = console.get('message', self.launch_error)
            if not console and (last_terminal := self.console.get('terminal')):
                if last_terminal.get('stop', {}).get('status') == 'UNCONFIRMED':
                    terminal = last_terminal
                    message = self.console['message'] + ' · 联合控制台状态暂不可用'
            mapping = MAPPING.is_file()
            return {'camera': self.camera.available(now), 'lidar': now - self.scan_at < .45,
                    'clear': self.clear, 'manual': bool(self.ready(now)) and (self.motion_claim is not None or not motion_busy()), 'console': bool(console),
                    'active': bool(console.get('active')), 'canStart': not mapping and bool(console.get('canStart')),
                    'mapping': mapping,
                    'keyboardAttached': self.publisher.get_subscription_count() > 0,
                    'highSpeedReady': self.family_publisher.get_subscription_count() > 0,
                    'driving': self.moving,
                    'message': message, 'terminal': terminal,
                    'starting': self.launch is not None and self.launch.is_alive()}

    def activate(self):
        with self.lock:
            if MAPPING.is_file():
                raise ValueError('请先在联合控制台结束现场建图')
            if self.launch and self.launch.is_alive():
                return
            if monotonic() - self.console_at < .8:
                raise ValueError('联合控制台已运行。请在板端确认当前实车会话。')
            self.launch_error = ''
            self.launch = Thread(target=self.start_console, daemon=True)
            self.launch.start()

    def start_console(self):
        # Hand the only physical camera from the optional face-demo session to the standard console.
        demo = 'homeguard-face-crop-demo.service'
        demo_active = subprocess.run(['systemctl', '--user', 'is-active', '--quiet', demo]).returncode == 0
        try:
            if demo_active:
                subprocess.run(['systemctl', '--user', 'stop', demo], check=True, timeout=15)
            result = subprocess.run([CONSOLE / 'start_live_inspection.sh'], env={**os.environ, 'HOMEGUARD_FAMILY_DRIVE': '1'},
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=160)
            if result.returncode:
                raise RuntimeError(result.stdout.strip().splitlines()[-1] if result.stdout.strip() else '请查看车端日志')
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            self.launch_error = f'实车会话启动失败。{error}'[:240]
            if demo_active:
                subprocess.run(['systemctl', '--user', 'start', demo], timeout=15, check=False)


def mission_dirs():
    return sorted((p for p in MISSIONS.iterdir() if MISSION_ID.fullmatch(p.name) and p.is_dir() and not p.is_symlink()
                   and (p / 'report.html').is_file() and (p / 'summary.json').is_file()), reverse=True)


class API(Handler):
    def do_GET(self):
        car = self.server.vehicle
        parts = urlsplit(self.path)
        if parts.path == '/state':
            self.json(car.state())
        elif self.path == '/mobile-drive/status':
            self.json(car.mobile_status())
        elif parts.path == '/frame':
            try:
                quality, after = preview_options(parts.query)
            except ValueError as error:
                self.json({'error': str(error)}, 400)
                return
            frame, headers = car.camera.frame(quality, after, timeout=.40)
            self.send(200 if frame else 204, frame, 'image/jpeg', headers)
        elif parts.path == '/preview':
            try:
                quality, fps = preview_stream(parts.query)
            except ValueError as error:
                self.json({'error': str(error)}, 400)
                return
            self.send_preview_headers()
            after, last_sent, next_frame = '', 0., 0.
            try:
                self.connection.settimeout(1.5)
                while True:
                    sleep(max(0, next_frame - monotonic()))
                    frame, info = car.camera.frame(quality, after, timeout=.10)
                    started = monotonic()
                    if frame:
                        after, width, height = (value for _, value in info)
                        self.wfile.write(PREVIEW_PACKET.pack(len(frame), int(width), int(height)) + frame)
                        last_sent = started
                        next_frame = started + 1 / fps
                    else:
                        if started - last_sent >= .45:
                            self.wfile.write(PREVIEW_PACKET.pack(0, 0, 0))
                            last_sent = started
                        next_frame = started + .01
            except (ConnectionError, TimeoutError):
                return
        elif self.path == '/points':
            points = read_json(HOMEGUARD / 'inspection_points.json', {}).get('points', [])
            self.json([{'id': p['id'], 'name': p['name'], 'checks': [c.get('kind') for c in p.get('checks', [])]}
                       for p in points if isinstance(p, dict) and 'id' in p and 'name' in p])
        elif self.path == '/reports':
            self.json([p.name for p in mission_dirs()])
        elif self.path.startswith('/archive/'):
            ident = self.path.removeprefix('/archive/')
            directory = MISSIONS / ident
            if not MISSION_ID.fullmatch(ident) or directory.is_symlink() or not (directory / 'report.html').is_file():
                self.send(404)
                return
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode='w:gz') as tar:
                for path in sorted(directory.rglob('*')):
                    relative = path.relative_to(directory).as_posix()
                    if report_file(relative) and path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(directory):
                        tar.add(path, arcname=relative, recursive=False)
            self.send(200, archive.getvalue(), 'application/gzip')
        else:
            self.send(404)

    def do_POST(self):
        car = self.server.vehicle
        try:
            data = self.body()
            if self.path == '/drive':
                car.drive(data)
            elif self.path == '/mobile-drive':
                status, result = car.mobile_command(data)
                self.json(result, status)
                return
            elif self.path == '/mobile-drive/yield':
                car.yield_mobile()
            elif self.path == '/activate':
                car.activate()
            elif self.path in ('/start', '/cancel'):
                car.stop(pause=2.5)
                if self.path == '/start':
                    if MAPPING.is_file():
                        raise ValueError('现场建图期间暂停巡检')
                    if not car.camera.wait_for_frame():
                        raise ValueError('车端相机暂不可用')
                result = json.loads(request(QT, self.path, data, timeout=3))
                if result.get('error'):
                    raise ValueError(result['error'])
            else:
                self.send(404)
                return
        except ValueError as exc:
            self.json({'error': str(exc)}, 409)
            return
        except (URLError, HTTPError, TimeoutError):
            self.json({'error': '车端联合控制台未就绪，请先启动实车会话'}, 503)
            return
        self.json({'ok': True})


def main():
    cv2.setNumThreads(1)
    rclpy.init()
    node = rclpy.create_node('homeguard_family_console', enable_rosout=False)
    car = Vehicle(node)
    server = Server(('127.0.0.1', 8766), API)
    server.vehicle = car
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        server.shutdown()
        if rclpy.ok():
            car.stop()
        car.camera.close()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
