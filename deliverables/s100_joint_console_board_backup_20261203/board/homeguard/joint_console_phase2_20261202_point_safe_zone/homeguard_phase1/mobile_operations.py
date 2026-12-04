"""Serialize native mobile control operations on the console's Qt thread."""

import json
import logging
import re
from threading import get_ident
from uuid import uuid4

from .inspection_points import EXPECTED_STATES, live_map_id
from .mobile_navigation import MobileNavigation
from .mobile_points import MobilePoints


_LOG = logging.getLogger(__name__)
_REQUEST_TOKEN = re.compile(r"[a-f0-9]{32}")
_RECEIPT_CODE = re.compile(r"[a-z][a-z0-9_]{0,30}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,64}")
_ACTION_FIELDS = {
    "record": {"checks"},
    "delete": {"point_id"},
    "plan": {"point_id"},
    "go": {"point_id", "plan_id"},
    "cancel_nav": {"navigation_id"},
    "start": {"point_ids", "confirmed"},
    "cancel_mission": {"instance_id"},
}
_CANCEL_ACTIONS = {"cancel_nav", "cancel_mission"}
_NAV_BUSY = {"planning", "running", "cancelling"}
_NAV_CANCELLABLE = {"planning", "ready", "running"}
_NAV_STATES = _NAV_BUSY | _NAV_CANCELLABLE | {"idle", "arrived", "cancelled", "failed"}
_MAX_RECEIPTS = 4096
_MAX_REPLY_BYTES = 16384


def _match(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _error(code, message):
    return {"ok": False, "code": code, "error": message}


def _navigation_busy(navigation):
    return navigation["state"] in _NAV_BUSY or navigation.get("busy") is True


def _validate(command):
    if not isinstance(command, dict):
        raise ValueError("请提供有效的操作请求")
    action = command.get("action")
    if not isinstance(action, str) or action not in _ACTION_FIELDS:
        raise ValueError("操作类型无效")
    fields = _ACTION_FIELDS[action]
    if set(command) != fields | {"action", "request_id", "ops_instance", "map_id"}:
        raise ValueError("请求缺少必要字段或含有无效字段")
    if any(not _match(command[key], _REQUEST_TOKEN) for key in ("request_id", "ops_instance")):
        raise ValueError("请求编号或车机操作实例无效")
    if not (action in _CANCEL_ACTIONS and command["map_id"] is None) and not _match(command["map_id"], _IDENTIFIER):
        raise ValueError("地图编号无效")

    for key in fields & {"point_id", "plan_id", "navigation_id", "instance_id"}:
        if not _match(command[key], _IDENTIFIER):
            raise ValueError("目标编号无效")
    if action == "start":
        points = command["point_ids"]
        if command["confirmed"] is not True:
            raise ValueError("请先确认巡检路线和现场安全")
        if (not isinstance(points, list) or not 1 <= len(points) <= 32
                or not all(_match(point, _IDENTIFIER) for point in points) or len(set(points)) != len(points)):
            raise ValueError("请选择 1–32 个不同的巡检点位")
    if action == "record":
        checks = command["checks"]
        if not isinstance(checks, list) or len(checks) > len(EXPECTED_STATES):
            raise ValueError("巡检对象列表无效")
        kinds = set()
        for check in checks:
            if not isinstance(check, dict) or set(check) != {"kind", "expected"}:
                raise ValueError("巡检对象格式无效")
            kind, expected = check["kind"], check["expected"]
            if (not isinstance(kind, str) or expected not in EXPECTED_STATES.get(kind, ()) or kind in kinds):
                raise ValueError("巡检对象、期望状态无效或重复")
            kinds.add(kind)


class MobileOperations:
    """Read and dispatch operations on the same Qt thread as the inspection panel."""

    def __init__(self, window, dashboard):
        self._window = window
        self._thread = get_ident()
        self._supported = dashboard.panel is not None
        self._points = MobilePoints(window, dashboard) if self._supported else None
        self._navigation = MobileNavigation(window, dashboard) if self._supported else None
        self._closed = False
        self._instance = uuid4().hex
        self._map_id = None
        self._receipts = {}
        self._last_request = None
        self._started_mission = None
        self._dispatching = False

    def _check_thread(self):
        if get_ident() != self._thread:
            raise RuntimeError("Mobile operations require the console thread")

    def _advance_instance(self):
        self._instance = uuid4().hex
        self._receipts = {}
        self._last_request = None

    def _live_map(self):
        telemetry = self._window.navigation.reader.snapshot()
        try:
            live_id = live_map_id(telemetry)
        except ValueError:
            return None
        if not _match(live_id, _IDENTIFIER):
            return None
        if live_id != self._map_id:
            self._map_id = live_id
            self._advance_instance()
        return live_id

    def _status(self, map_id):
        points = self._points.status()
        mission = dict(points["mission"])
        navigation = {"path": [], **self._navigation.status()}
        state = navigation["state"]
        if state not in _NAV_STATES or type(mission["active"]) is not bool:
            raise RuntimeError("invalid operations status")
        available = dict.fromkeys(_ACTION_FIELDS, False)
        if map_id is not None and not mission["active"] and not _navigation_busy(navigation):
            point_available = points["available"]
            nav_available = self._navigation.available()
            for action in ("record", "delete", "start"):
                available[action] = point_available.get(action) is True
            available["plan"] = nav_available.get("plan") is True
            available["go"] = state == "ready" and nav_available.get("go") is True
        mission["can_start"] = available["start"]
        mission["can_cancel"] = (mission["active"] and mission.get("can_cancel") is True
                                 and _match(mission.get("instance_id"), _IDENTIFIER))
        instance_id = mission.get("instance_id")
        if mission["active"] and self._started_mission is not None and self._started_mission[0] == instance_id:
            mission["start_request_id"] = self._started_mission[1]
        available["cancel_nav"] = state in _NAV_CANCELLABLE and _match(navigation.get("id"), _IDENTIFIER)
        available["cancel_mission"] = mission["can_cancel"]
        return {"checks": points["checks"], "available": available, "navigation": navigation, "mission": mission}

    def snapshot(self):
        self._check_thread()
        supported = self._supported and not self._closed
        status = {
            "supported": supported,
            "map_id": None,
            "ops_instance": None,
            "checks": [],
            "available": dict.fromkeys(_ACTION_FIELDS, False),
            "navigation": {"id": None, "point_id": None, "state": "idle", "message": "", "path": []},
            "mission": {"active": False, "instance_id": None, "can_cancel": False, "can_start": False, "message": ""},
            "last_request": None,
        }
        if supported:
            try:
                status["map_id"] = self._live_map()
                status["ops_instance"] = self._instance
                if self._last_request is not None:
                    status["last_request"] = dict(self._last_request)
                status.update(self._status(status["map_id"]))
            except Exception:
                _LOG.exception("Mobile operations status failed")
                status["error"] = "车机操作状态暂不可用"
        return status

    def _dispatch(self, command, map_id):
        action = command["action"]
        if action == "cancel_nav":
            nav = self._navigation.status()
            if nav["id"] != command["navigation_id"]:
                return _error("stale_target", "导航实例已变化，请刷新后再操作")
            if nav["state"] not in _NAV_CANCELLABLE:
                return _error("unavailable", "该导航当前不可取消")
            return self._navigation.cancel_nav(command)
        if action == "cancel_mission":
            mission = self._points.status()["mission"]
            if mission.get("instance_id") != command["instance_id"]:
                return _error("stale_target", "巡检实例已变化，请刷新后再操作")
            if mission["active"] is not True or mission["can_cancel"] is not True:
                return _error("unavailable", "该巡检任务当前不可取消")
            # The active worker's map can differ from the latest live grid.
            return self._points.cancel_mission({**command, "map_id": mission.get("map_id")})
        status = self._status(map_id)
        nav = status["navigation"]
        if status["mission"]["active"] or _navigation_busy(nav):
            return _error("busy", "车机正在执行导航或巡检，请等待结束")
        if action == "go" and (nav["id"] != command["plan_id"] or nav["point_id"] != command["point_id"]):
            return _error("stale_target", "当前预规划已变化，请重新规划")
        if not status["available"][action]:
            return _error("unavailable", "车机当前未满足操作条件，请查看状态")
        component = self._navigation if action in {"plan", "go"} else self._points
        return getattr(component, action)(command)

    def execute(self, command):
        self._check_thread()
        request_id = command.get("request_id") if isinstance(command, dict) else None
        reply_id = {"request_id": request_id} if _match(request_id, _REQUEST_TOKEN) else {}
        if self._closed or not self._supported:
            return {**_error("unsupported", "车机当前未开启小程序操作"), **reply_id}
        try:
            _validate(command)
        except ValueError as error:
            return {**_error("invalid_request", str(error)), **reply_id}
        try:
            map_id = self._live_map()
        except Exception:
            _LOG.exception("Mobile operations map status failed")
            return {**_error("unavailable", "车机地图状态暂不可用"), **reply_id}
        if command["ops_instance"] != self._instance:
            return {**_error("stale_instance", "车机操作实例已变化，请刷新后重新确认"), **reply_id}

        fingerprint = json.dumps(command, sort_keys=True, separators=(",", ":"))
        receipt = self._receipts.get(request_id)
        if receipt is not None:
            previous, result = receipt
            if fingerprint != previous:
                return {**_error("request_conflict", "同一请求编号对应不同操作或参数"), **reply_id}
            if result is None:
                return {**_error("request_in_progress", "车机正在处理这条请求"), **reply_id}
            return json.loads(result)
        if len(self._receipts) >= _MAX_RECEIPTS:
            self._advance_instance()
            return {**_error("receipt_limit", "车机操作实例已更新，请刷新后重新确认"), **reply_id}

        # Reserve before dispatch. An uncertain outcome must never cause a repeat execution.
        # Keep the same dictionary in case a nested Qt callback advances the map instance.
        receipts = self._receipts
        receipts[request_id] = (fingerprint, None)
        unknown = _error("unconfirmed", "车机未能返回操作结果，请查看当前状态")
        try:
            action = command["action"]
            without_map = map_id is None
            if without_map and action not in _CANCEL_ACTIONS:
                result = _error("map_unavailable", "实时地图暂不可用，请等待恢复")
            elif command["map_id"] != map_id and not (without_map and command["map_id"] == self._map_id):
                result = _error("stale_map", "当前地图已变化，请刷新后再操作")
            elif self._dispatching:
                result = _error("busy", "车机正在处理另一条操作请求")
            else:
                self._dispatching = True
                try:
                    details = self._dispatch(command, map_id)
                finally:
                    self._dispatching = False
                result = {"ok": True} if details is None else {"ok": True, **details}
                if action == "start" and result["ok"] is True and not _match(result.get("instance_id"), _IDENTIFIER):
                    result = unknown
                if result["ok"] is False:
                    result.setdefault("code", "rejected")
                if isinstance(result.get("navigation"), dict):
                    # Route vertices are published by snapshot, separate from cached command replies.
                    navigation = dict(result["navigation"])
                    navigation.pop("path", None)
                    result["navigation"] = navigation
                    result.pop("path", None)
        except ValueError as error:
            result = _error("rejected", str(error)[:600])
        except Exception:
            _LOG.exception("Mobile operation failed: %s", command["action"])
            result = unknown
        try:
            encoded = json.dumps({**result, **reply_id}, ensure_ascii=False, allow_nan=False)
            if len(encoded.encode("utf-8")) > _MAX_REPLY_BYTES:
                raise RuntimeError("mobile operation reply exceeds size limit")
        except (TypeError, ValueError, RuntimeError):
            _LOG.exception("Mobile operation reply could not be stored")
            encoded = json.dumps({**unknown, **reply_id}, ensure_ascii=False)
        receipts[request_id] = (fingerprint, encoded)
        reply = json.loads(encoded)
        if receipts is self._receipts and reply.get("code") != "unconfirmed":
            self._last_request = {**reply_id, "ok": reply["ok"]}
            if reply["ok"] is False and _match(reply.get("code"), _RECEIPT_CODE):
                self._last_request["code"] = reply["code"]
        instance_id = reply.get("instance_id")
        if command["action"] == "start" and reply["ok"] is True and _match(instance_id, _IDENTIFIER):
            self._started_mission = (instance_id, request_id)
        return reply

    def close(self):
        self._check_thread()
        if not self._closed:
            self._closed = True
            if self._navigation is not None:
                try:
                    self._navigation.close()
                except Exception:
                    _LOG.exception("Mobile navigation shutdown failed")

