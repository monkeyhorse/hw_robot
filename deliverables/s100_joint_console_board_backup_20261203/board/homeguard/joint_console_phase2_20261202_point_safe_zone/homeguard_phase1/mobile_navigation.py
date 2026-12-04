"""Plan and execute a saved single goal through the HOMEGUARD phone API."""

from dataclasses import dataclass
import logging
from math import hypot, isfinite, radians, remainder, tau
from threading import Event, Lock, Thread, current_thread
from time import monotonic

from .inspection_points import live_map_id
from .mobile_navigation_ros import NavigationCheck, UnconfirmedNavigation, _compute_path, _execute_navigation
from .site_mapping import in_progress
from .web_patrol_map import _project


LOG = logging.getLogger(__name__)
PREVIEW_LIFETIME = 45.0
MAX_START_DISTANCE = 0.15
MAX_START_ANGLE = radians(10)
BRIDGE_STATUS_LIFETIME = 2.0
_RETAINED_CLAIMS = []


def _motion_available():
    try:
        from . import motion_interlock
    except ImportError:
        return None
    if not all(callable(getattr(motion_interlock, name, None))
               for name in ("try_claim_motion", "release_motion")):
        return None
    busy = getattr(motion_interlock, "motion_busy", None)
    return not busy() if callable(busy) else None


def _bridge_interlock_ready():
    from .web_manual import bridge_request

    reply = bridge_request("/mobile-drive/status")
    if reply is None or reply[0] != 200:
        return False
    version = reply[1].get("motion_interlock")
    return type(version) is int and version == 1


def _claim_motion():
    from .motion_interlock import try_claim_motion

    return try_claim_motion()


def _release_motion(handle):
    from .motion_interlock import release_motion

    release_motion(handle)


def _valid_pose(pose):
    return (pose is not None and len(pose) == 3 and
            all(type(value) in (int, float) and isfinite(value) for value in pose))


def _same_start(first, second):
    return (hypot(first[0] - second[0], first[1] - second[1]) <= MAX_START_DISTANCE and
            abs(remainder(first[2] - second[2], tau)) <= MAX_START_ANGLE)


@dataclass(frozen=True)
class Preview:
    id: str
    point_id: str
    map_id: str
    start: tuple
    target: tuple


class MobileNavigation:
    def __init__(self, window, dashboard):
        self.window = window
        self.dashboard = dashboard
        self._lock = Lock()
        self._worker = None
        self._lease = None
        self._cancel = None
        self._closed = False
        self._preview = None
        self._expires = 0.0
        self._path = ()
        self._state = "idle"
        self._message = "等待选择导航点"
        self._bridge_ready = False
        self._bridge_ready_until = 0.0

    def _snapshot(self, map_id=None):
        reader = getattr(getattr(self.window, "navigation", None), "reader", None)
        if reader is None or in_progress():
            raise ValueError("地图切换中或实时地图不可用")
        snapshot = reader.snapshot()
        current_map = live_map_id(snapshot)
        if map_id is not None and current_map != map_id:
            raise ValueError("当前地图已变化，请重新规划")
        if not _valid_pose(snapshot.pose) or _project(snapshot.grid, *snapshot.pose[:2]) is None:
            raise ValueError("等待当前地图上的有效定位")
        return snapshot

    def _target(self, grid, point_id):
        try:
            points = [point for point in self.dashboard.panel.point_store.load()
                      if point["id"] == point_id and point["map_id"] == grid.map_id]
        except (OSError, ValueError):
            raise ValueError("暂时无法读取已保存的点位") from None
        if len(points) != 1:
            raise ValueError("该点位已删除或不属于当前地图")
        point = points[0]
        pose = tuple(point[key] for key in ("x", "y", "yaw"))
        if not _valid_pose(pose) or _project(grid, *pose[:2]) is None:
            raise ValueError("已保存的目标位姿无效或位于地图外")
        return pose

    def _verify_preview(self, preview, *, check_expiry=True, pose=None):
        if check_expiry and monotonic() >= self._expires:
            raise ValueError("路线预览已过期，请重新规划")
        snapshot = self._snapshot(preview.map_id)
        if not _same_start(preview.start, snapshot.pose) or (pose is not None and
                (not _valid_pose(pose) or not _same_start(preview.start, pose))):
            raise ValueError("小车已离开预览起点，请重新规划")
        if self._target(snapshot.grid, preview.point_id) != preview.target:
            raise ValueError("导航点位姿已变化，请重新规划")
        return snapshot

    def _stationary_without_local_motion(self, snapshot):
        panel = self.dashboard.panel
        controls = getattr(getattr(self.window, "rviz", None), "controls", None)
        return (panel is not None and panel.worker is None and not getattr(controls, "claims_motion", False) and
                snapshot.stationary and snapshot.odom is not None)

    def _can_move(self, snapshot):
        return self._stationary_without_local_motion(snapshot) and self.dashboard.panel.armed and snapshot.nav2_visible

    def _plan_snapshot(self, map_id=None):
        snapshot = self._snapshot(map_id)
        if (not self._stationary_without_local_motion(snapshot) or
                (self.dashboard.panel.armed and _motion_available() is False)):
            # The live planner is shared with Nav2. Avoid computing while another owner moves.
            raise ValueError("等待小车停稳并结束当前运动操作，再计算路线")
        return snapshot

    def _cached_bridge_ready(self, *, refresh=False):
        if refresh or monotonic() >= self._bridge_ready_until:
            self._bridge_ready = _bridge_interlock_ready()
            self._bridge_ready_until = monotonic() + BRIDGE_STATUS_LIFETIME
        return self._bridge_ready

    def _set(self, state, message):
        self._state, self._message = state, message

    def _expire_locked(self):
        if self._state == "ready" and self._worker is None:
            try:
                self._verify_preview(self._preview)
            except ValueError as exc:
                self._path = ()
                self._set("failed", str(exc))

    def _status_locked(self, *, include_path=True):
        preview = self._preview
        result = dict(id=preview.id if preview else None, point_id=preview.point_id if preview else None,
                      map_id=preview.map_id if preview else None, state=self._state, message=self._message,
                      busy=self._worker is not None or self._lease is not None)
        if include_path and self._state == "ready":
            result["path"] = [dict(vertex) for vertex in self._path]
        return result

    def status(self):
        with self._lock:
            self._expire_locked()
            return self._status_locked()

    def available(self):
        with self._lock:
            self._expire_locked()
            if self._closed or self._worker is not None or self._lease is not None or self.dashboard.panel is None:
                return dict(plan=False, go=False)
            try:
                snapshot = self._plan_snapshot()
                may_go = (self._state == "ready" and self._can_move(snapshot) and _motion_available()
                          and self._cached_bridge_ready())
            except (ValueError, OSError):
                return dict(plan=False, go=False)
            return dict(plan=True, go=bool(may_go))

    @staticmethod
    def _error(message):
        return dict(ok=False, error=message)

    def _reply_locked(self):
        return dict(ok=True, navigation=self._status_locked(include_path=False))

    def _start_locked(self, target, *args):
        self._cancel = Event()
        worker = Thread(target=target, args=(*args, self._cancel), name="homeguard-mobile-navigation", daemon=True)
        self._worker = worker
        try:
            worker.start()
        except RuntimeError:
            self._worker = None
            self._cancel = None
            raise

    def plan(self, command):
        plan_id, point_id, map_id = (command.get(name) for name in ("request_id", "point_id", "map_id"))
        if not all(isinstance(value, str) and value for value in (plan_id, point_id, map_id)):
            return self._error("缺少规划编号、点位或地图")
        with self._lock:
            if self._closed or self.dashboard.panel is None:
                return self._error("车机导航未启用")
            if self._worker is not None or self._lease is not None:
                return self._error("车机已有导航操作或正在保留行驶保护")
            try:
                snapshot = self._plan_snapshot(map_id)
                target = self._target(snapshot.grid, point_id)
            except ValueError as exc:
                return self._error(str(exc))
            preview = Preview(plan_id, point_id, map_id, tuple(snapshot.pose), target)
            self._preview, self._path = preview, ()
            self._set("planning", "车机正在计算预览路径")
            try:
                self._start_locked(self._plan_worker, preview, snapshot.grid, self.dashboard.panel.armed)
            except RuntimeError:
                self._set("failed", "车机无法启动规划工作线程")
                return self._error(self._message)
            return self._reply_locked()

    def _plan_worker(self, preview, grid, armed, cancelled):
        guard = NavigationCheck(cancelled, lambda: self._plan_snapshot(preview.map_id))
        try:
            path = _compute_path(grid, preview.start, preview.target, armed=armed, cancelled=guard)
            if not path:
                raise ValueError("当前地图没有可预览的路径")
            self._plan_snapshot(preview.map_id)
            self._verify_preview(preview, check_expiry=False)
            state, message = "ready", "路线已生成，等待确认前往"
        except (RuntimeError, ValueError) as exc:
            state, message = "failed", guard.error or str(exc)
        except Exception:
            LOG.exception("HOMEGUARD mobile planning failed")
            state, message = "failed", "车机规划服务发生异常"
        with self._lock:
            if cancelled.is_set():
                state, message = "cancelled", "已取消路线预览"
            if state == "ready":
                self._path = tuple(path)
                self._expires = monotonic() + PREVIEW_LIFETIME
            self._set(state, message)
            self._worker = self._cancel = None

    def go(self, command):
        with self._lock:
            self._expire_locked()
            preview = self._preview
            if self._closed or self._worker is not None or self._lease is not None:
                return self._error("车机已有导航操作或正在保留行驶保护")
            if self._state != "ready" or (command.get("plan_id"), command.get("point_id"), command.get("map_id")) != (
                    preview.id, preview.point_id, preview.map_id):
                return self._error("请确认当前点位及地图对应的有效路线预览")
            try:
                snapshot = self._verify_preview(preview)
                if not self._can_move(snapshot) or not _motion_available():
                    return self._error("实车执行入口、停稳状态或独占行驶权限尚未就绪")
                if not self._cached_bridge_ready(refresh=True):
                    return self._error("车机遥控桥的独占行驶保护尚未就绪")
                self._lease = _claim_motion()
            except (ValueError, RuntimeError, OSError) as exc:
                LOG.info("HOMEGUARD mobile admission failed: %s", exc)
                return self._error("车机未取得独占行驶权限，请检查当前控制状态")
            if self._lease is None:
                return self._error("车机运动控制正被其他入口占用")
            self._set("ready", "车机已保留执行权，正在等待 Nav2 接纳目标")
            try:
                self._start_locked(self._go_worker, preview)
            except RuntimeError:
                self._release_locked()
                self._set("failed", "车机无法启动导航工作线程")
                return self._error(self._message)
            return self._reply_locked()

    def _release_locked(self):
        try:
            _release_motion(self._lease)
        except Exception:
            LOG.exception("HOMEGUARD mobile motion lease release failed")
            _RETAINED_CLAIMS.append(self._lease)
            return False
        self._lease = None
        return True

    def _go_worker(self, preview, cancelled):
        def verify(pose=None):
            if pose is None:
                self._snapshot(preview.map_id)
            else:
                snapshot = self._verify_preview(preview, pose=pose)
                if not self._can_move(snapshot):
                    raise ValueError("车机已离开待执行状态，请重新规划")

        was_accepted = False

        def accepted():
            nonlocal was_accepted
            was_accepted = True
            with self._lock:
                self._path = ()
                if not cancelled.is_set():
                    self._set("running", "Nav2 已接纳目标，正在导航")

        may_release = True
        try:
            state = _execute_navigation(preview.target, cancelled=cancelled, verify=verify, accepted=accepted)
            message = {"arrived": "已到达目标并确认停稳", "cancelled": "导航已取消并确认停稳"}[state]
            if state == "cancelled" and not was_accepted:
                message = "已取消前往，车机未执行运动目标"
        except UnconfirmedNavigation as exc:
            may_release = False
            state, message = "failed", str(exc)
        except (RuntimeError, ValueError) as exc:
            state, message = "failed", str(exc)
        except Exception:
            LOG.exception("HOMEGUARD mobile navigation failed")
            may_release = False
            state, message = "failed", "车机执行异常，停稳待现场确认，已保留行驶保护"
        with self._lock:
            if not may_release:
                # Keep the file descriptor alive across shutdown or replacement of the web bridge.
                _RETAINED_CLAIMS.append(self._lease)
            elif not self._release_locked():
                state, message = "failed", "车机无法释放独占行驶权，需现场检查"
            self._set(state, message)
            self._path = ()
            self._worker = self._cancel = None

    def cancel_nav(self, command):
        with self._lock:
            preview = self._preview
            if preview is None or command.get("navigation_id") != preview.id:
                return self._error("当前没有匹配的导航操作")
            if self._closed or self._state not in ("planning", "ready", "running", "cancelling"):
                return self._error("该导航操作已经结束")
            if self._worker is None:
                self._path = ()
                self._set("cancelled", "已取消路线预览")
            else:
                self._cancel.set()
                self._set("cancelling", "已接收取消请求，等待车机确认")
            return self._reply_locked()

    def close(self):
        with self._lock:
            self._closed = True
            worker = self._worker
            if worker is not None:
                self._cancel.set()
            elif self._state == "ready":
                self._path = ()
                self._set("cancelled", "车机已关闭路线预览")
        if worker is not None and worker is not current_thread():
            worker.join(timeout=28)
