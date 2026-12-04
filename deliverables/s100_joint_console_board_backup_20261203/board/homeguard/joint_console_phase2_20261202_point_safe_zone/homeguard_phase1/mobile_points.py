"""Adapt saved points and the Qt inspection task to mobile operations."""

import logging
from math import isfinite
import re
from uuid import uuid4

from PyQt5.QtWidgets import QApplication

from .inspection_points import (EXPECTED_STATES, STATE_LABELS, TARGET_LABELS,
                                live_map_id, new_check, valid_observation)
from .site_mapping import in_progress


UUID_HEX = re.compile(r"[0-9a-f]{32}")
MAX_STATIONS = 32
LOGGER = logging.getLogger(__name__)


def _uuid(value):
    return isinstance(value, str) and UUID_HEX.fullmatch(value) is not None


class MobilePoints:
    """Read and mutate the live console only on its Qt GUI thread."""

    def __init__(self, window, dashboard):
        self.window = window
        self.dashboard = dashboard
        self.panel = dashboard.panel
        self._worker = None
        self._instance_id = None
        self._mission_map_id = None

    def _snapshot(self):
        return self.window.navigation.reader.snapshot()

    def _ready(self, snapshot):
        panel = self.panel
        if panel is None:
            raise ValueError("车机未启用巡检点管理")
        if panel.worker is not None:
            raise ValueError("巡检任务正在进行")
        rviz = getattr(getattr(self.window, "rviz", None), "controls", None)
        if rviz is not None and rviz.claims_motion:
            raise ValueError("RViz 正在占用导航控制")
        if in_progress() or not panel.tabs.isTabEnabled(panel.tabs.indexOf(panel)):
            raise ValueError("当前地图操作期间不能管理点位或启动巡检")
        if QApplication.activeModalWidget() is not None or panel.speed_controls.updating:
            raise ValueError("车机正在处理其他操作")
        map_id = live_map_id(snapshot)
        if snapshot.pose is None or not all(map(isfinite, snapshot.pose)):
            raise ValueError("等待新鲜定位数据")
        if not snapshot.stationary or snapshot.odom is None:
            raise ValueError("请等待小车停稳并确认里程计可用")
        return map_id

    def _command_map(self, command, snapshot):
        map_id = self._ready(snapshot)
        if command.get("map_id") != map_id:
            raise ValueError("巡检地图已变化，请刷新后重试")
        return map_id

    def _instance(self, worker, map_id):
        native_instance = getattr(self.dashboard, "_active_instance_id", None)
        if worker is not self._worker:
            self._worker = worker
            self._instance_id = uuid4().hex if worker is not None and native_instance is None else None
            self._mission_map_id = None
        if worker is not None and self._mission_map_id is None:
            self._mission_map_id = map_id
        return native_instance(worker) if native_instance is not None else self._instance_id

    def status(self):
        checks = [{"kind": kind, "label": label,
                   "states": [{"value": value, "label": STATE_LABELS[value]}
                              for value in EXPECTED_STATES[kind]]}
                  for kind, label in TARGET_LABELS.items()]
        panel = self.panel
        snapshot = self._snapshot()
        try:
            map_id = live_map_id(snapshot)
        except ValueError:
            map_id = None
        worker = panel.worker if panel is not None else None
        identifier = self._instance(worker, map_id)
        notice = getattr(panel, "mission_notice", None)
        message = (notice() if notice is not None else None) or (
            panel.banner.text() if panel is not None else "车机未启用巡检")
        mission = {"active": worker is not None, "instance_id": identifier,
                   "map_id": self._mission_map_id,
                   "can_cancel": self._mission_map_id is not None and panel.cancel_button.isEnabled(),
                   "message": message}
        available = dict(record=False, delete=False, start=False)
        try:
            self._ready(snapshot)
            points = [point for point in panel.point_store.load() if point["map_id"] == map_id]
            available.update(record=True, delete=any(_uuid(point["id"]) for point in points),
                             start=any(_uuid(point["id"]) and point["checks"] for point in points)
                             and self.dashboard.ready_map() == map_id)
        except (OSError, ValueError):
            pass
        return {"map_id": map_id, "checks": checks, "available": available, "mission": mission}

    def _refresh_points(self, *, preferred=None, deleted_id=None):
        panel = self.panel
        try:
            if panel.loaded_point is not None and panel.loaded_point["id"] == deleted_id:
                panel.show_pending()
            panel.reload_points(queue_preferred=preferred)
            if deleted_id is not None and panel.loaded_point is not None:
                selected = panel.point_picker.currentData()
                if selected is not None and selected["id"] == panel.loaded_point["id"]:
                    panel.loaded_point = dict(panel.loaded_point, name=selected["name"])
        except (OSError, RuntimeError, ValueError):
            LOGGER.exception("Could not refresh the Qt point list after saving the point store")
        try:
            self.dashboard.refresh()
        except (OSError, RuntimeError, ValueError):
            LOGGER.exception("Could not refresh the dashboard after saving the point store")

    def record(self, command):
        requested = command.get("checks")
        if not isinstance(requested, list) or len(requested) > len(EXPECTED_STATES):
            return {"ok": False, "error": "请选择有效的巡检对象及期望状态"}
        checks = []
        for check in requested:
            if not isinstance(check, dict) or not valid_observation(check.get("kind"), check.get("expected")):
                return {"ok": False, "error": "巡检对象或期望状态无效"}
            checks.append(new_check(check["kind"], check["expected"]))
        try:
            snapshot = self._snapshot()
            map_id = self._command_map(command, snapshot)
            point = self.panel.point_store.record(snapshot, checks, navigation_only=not checks)
        except OSError:
            return {"ok": False, "error": "车机无法写入巡检点库"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        self._refresh_points(preferred=point["id"])
        return {"ok": True, "map_id": map_id, "point_id": point["id"], "name": point["name"],
                "navigation_only": not checks}

    def _point(self, points, point_id, map_id):
        matches = [point for point in points if point["id"] == point_id]
        if len(matches) != 1 or matches[0]["map_id"] != map_id:
            raise ValueError("请选择当前地图中仍存在且编号唯一的点位")
        return matches[0]

    def delete(self, command):
        point_id = command.get("point_id")
        if not _uuid(point_id):
            return {"ok": False, "error": "巡检点编号无效"}
        panel = self.panel
        try:
            map_id = self._command_map(command, self._snapshot())
            self._point(panel.point_store.load(), point_id, map_id)
            selected = panel.loaded_point
            deleting_selected = selected is not None and selected["id"] == point_id
            if deleting_selected and panel.saved_settings_changed():
                raise ValueError("请先在车机处理该点未保存的对象设置")
            self._command_map(command, self._snapshot())
            panel.point_store.delete(point_id)
        except OSError:
            return {"ok": False, "error": "车机无法读取或写入巡检点库"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        self._refresh_points(deleted_id=point_id)
        return {"ok": True, "map_id": map_id, "point_id": point_id}

    def start(self, command):
        point_ids = command.get("point_ids")
        if command.get("confirmed") is not True:
            return {"ok": False, "error": "请先确认巡检现场"}
        if (not isinstance(point_ids, list) or not 0 < len(point_ids) <= MAX_STATIONS
                or not all(map(_uuid, point_ids)) or len(set(point_ids)) != len(point_ids)):
            return {"ok": False, "error": "请选择 1 至 32 个编号有效且互不重复的巡检点"}
        try:
            map_id = self._command_map(command, self._snapshot())
            points = self.panel.point_store.load()
            if any(not self._point(points, point_id, map_id)["checks"] for point_id in point_ids):
                raise ValueError("仅导航点没有巡检对象，不能用于启动巡检")
            if self.dashboard.ready_map() != map_id:
                raise ValueError("等待小车停稳，定位、导航及相机就绪")
            self._command_map(command, self._snapshot())
            self.dashboard.execute({"action": "start", "map_id": map_id,
                                    "point_ids": point_ids, "confirmed": True})
            worker = self.panel.worker
            if worker is None:
                raise ValueError("车机未接受启动请求")
        except OSError:
            return {"ok": False, "error": "车机无法读取巡检点库"}
        except RuntimeError:
            return {"ok": False, "error": "车机无法启动巡检任务"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        identifier = self._instance(worker, map_id)
        return {"ok": True, "map_id": map_id, "instance_id": identifier}

    def cancel_mission(self, command):
        instance_id = command.get("instance_id")
        if not _uuid(instance_id):
            return {"ok": False, "error": "巡检任务编号无效"}
        panel = self.panel
        worker = panel.worker if panel is not None else None
        if worker is None or not panel.cancel_button.isEnabled():
            return {"ok": False, "error": "当前没有可取消的巡检任务"}
        snapshot = self._snapshot()
        map_id = snapshot.grid.map_id if snapshot.grid is not None else None
        if instance_id != self._instance(worker, map_id):
            return {"ok": False, "error": "巡检任务已变更，请核对当前任务后再取消"}
        if not self._mission_map_id or command.get("map_id") != self._mission_map_id:
            return {"ok": False, "error": "巡检地图已变化，请核对当前任务后再取消"}
        try:
            self.dashboard.execute({"action": "cancel", "instance_id": instance_id})
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except (OSError, RuntimeError):
            return {"ok": False, "error": "车机无法取消巡检任务"}
        if panel.worker is not worker or not panel.cancelled.is_set() or panel.cancel_button.isEnabled():
            return {"ok": False, "error": "车机未接受取消请求"}
        return {"ok": True, "map_id": self._mission_map_id, "instance_id": instance_id}
