"""Keep ordered inspection poses bound to the live occupancy map."""

from datetime import datetime
import fcntl
import json
import math
from pathlib import Path
import re
import tempfile
from time import monotonic
import unicodedata
from uuid import uuid4

from pose_observation import PointSafetyZone
from rgb_stream import RESOLUTIONS
from vision_modes import CONFIDENCE_RANGE, MODEL_OPTIONS
import vision_modes

from .inspection_vision import register_fire_model
from .waypoint_guard import check_new_waypoint, check_patrol_routes

register_fire_model()

DEFAULT_DETECTION_CONFIDENCE = getattr(vision_modes, 'DEFAULT_DETECTION_CONFIDENCE', 35)


POINTS_FILE = Path.home() / "homeguard/inspection_points.json"
VOICE_ALIASES_FILE = Path.home() / ".config/wheeltec-single-model/voice_places.json"
TARGET_LABELS = {"door": "门", "window": "窗", "light": "灯", "fire_smoke": "烟火", "pose": "姿态", "face": "人脸"}
STATE_LABELS = {"closed": "关闭", "open": "打开", "off": "熄灯", "on": "亮灯",
                "clear": "未检出烟火", "fire": "疑似明火", "smoke": "疑似烟雾",
                "fire_and_smoke": "疑似烟火", "upright": "直立", "fall": "疑似跌倒",
                "bed_rest": "床区横躺", "safe_rest": "安全区内横躺", "floor_lying": "地板持续横躺",
                "lying": "横卧待复核", "registered": "匹配登记人员", "unmatched": "身份待核实"}
EXPECTED_STATES = {"door": ("closed", "open"), "window": ("closed", "open"), "light": ("off", "on"),
                   "fire_smoke": ("clear",), "pose": ("upright",), "face": ("registered",)}
FIXED_MODELS = {"light": {"light": "灯具检测"},
                "fire_smoke": {"fire_smoke": "YOLOv8n · 室内烟火候选模型"},
                "pose": {"person_pose": "YOLOv8n-pose · 17 点人体姿态"},
                "face": {"yunet_sface": "YuNet + SFace · 本地登记匹配"}}


def valid_observation(kind, expected):
    return isinstance(kind, str) and expected in EXPECTED_STATES.get(kind, ())


def available_models(kind):
    if kind in FIXED_MODELS:
        return FIXED_MODELS[kind]
    return {**MODEL_OPTIONS[kind], "window_door": "门窗联合检测"}


def new_check(kind, expected=None):
    return dict(kind=kind, expected=expected or EXPECTED_STATES[kind][0], model=next(iter(available_models(kind))),
                resolution="1280x960",
                confidence=90 if kind == "face" else DEFAULT_DETECTION_CONFIDENCE)


def validate_checks(checks, *, allow_empty=False):
    if not isinstance(checks, (list, tuple)) or (not checks and not allow_empty):
        raise ValueError("请至少添加一个巡检对象")
    validated = []
    kinds = set()
    for check in checks:
        if not isinstance(check, dict) or not valid_observation(check.get("kind"), check.get("expected")):
            raise ValueError("巡检对象或期望状态无效")
        kind = check["kind"]
        if kind in kinds:
            raise ValueError(f"同一点位已配置「{TARGET_LABELS[kind]}」")
        model, resolution, confidence = (check.get(key) for key in ("model", "resolution", "confidence"))
        if not isinstance(model, str) or model not in available_models(kind):
            raise ValueError(f"「{TARGET_LABELS[kind]}」的检测模型无效")
        if not isinstance(resolution, str) or resolution not in RESOLUTIONS:
            raise ValueError("巡检分辨率无效")
        if type(confidence) is not int or not CONFIDENCE_RANGE[0] <= confidence <= CONFIDENCE_RANGE[1]:
            raise ValueError("巡检置信度须为 1%–99% 的整数")
        item = dict(kind=kind, expected=check["expected"], model=model,
                    resolution=resolution, confidence=confidence)
        if kind == "pose" and check.get("pose_safe_zone") is not None:
            zone = PointSafetyZone(check["pose_safe_zone"])
            if zone.size != RESOLUTIONS[resolution][:2]:
                raise ValueError("姿态分辨率与安全区截图不匹配，请重新绘制")
            item["pose_safe_zone"] = zone.as_dict()
        validated.append(item)
        kinds.add(kind)
    return validated


def detector_selection(check):
    model = check["model"]
    if check["kind"] in FIXED_MODELS:
        return check["kind"], None
    if model == "window_door":
        return model, None
    return check["kind"], model


def live_map_id(snapshot):
    if monotonic() - snapshot.observed_at > 0.6 or not snapshot.grid or not snapshot.grid.map_id:
        raise ValueError("实时地图不可用，请等待地图恢复")
    return snapshot.grid.map_id


def validate_waypoints(waypoints, map_id):
    if not isinstance(waypoints, (list, tuple)):
        raise ValueError("路线航点格式无效")
    result = []
    for number, waypoint in enumerate(waypoints, 1):
        if not isinstance(waypoint, dict) or waypoint.get("map_id") != map_id:
            raise ValueError(f"路线航点 {number} 与当前巡检地图不同")
        values = tuple(waypoint.get(key) for key in ("x", "y", "yaw"))
        if not all(type(value) in (int, float) and math.isfinite(value) for value in values):
            raise ValueError(f"路线航点 {number} 位姿无效")
        result.append(dict(map_id=map_id, x=values[0], y=values[1], yaw=values[2]))
    return result


def recorded_pose(snapshot, label):
    map_id = live_map_id(snapshot)
    if snapshot.pose is None or not all(map(math.isfinite, snapshot.pose)):
        raise ValueError("定位不可用，暂不能录入")
    if not snapshot.stationary:
        raise ValueError(f"请停车并保持片刻，再录入{label}")
    x, y, yaw = snapshot.pose
    return dict(map_id=map_id, x=x, y=y, yaw=yaw)


def verify_point_safe_zone(checks, point):
    for check in checks:
        config = check.get("pose_safe_zone")
        if config is not None:
            zone = PointSafetyZone(config)
            pose = tuple(point[key] for key in ("x", "y", "yaw"))
            if not zone.matches(point["map_id"], pose, zone.size):
                raise ValueError("安全区截图的取景与巡检点不匹配，请在该点停稳后重新绘制")


def point_label(point):
    labels = [point["name"], point.get("display_alias"), point.get("voice_name")]
    return " · ".join(dict.fromkeys(label for label in labels if label))


class PointStore:
    def __init__(self, path=POINTS_FILE):
        self.path = Path(path)

    def revision(self):
        try:
            info = self.path.stat()
        except OSError:
            return None
        return info.st_ino, info.st_mtime_ns, info.st_size

    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        if not isinstance(data, dict) or data.get("schema_version") not in (1, 2):
            raise ValueError("巡检点文件版本无法读取")
        points = data.get("points")
        if not isinstance(points, list) or any(
            not isinstance(point, dict)
            or any(not isinstance(point.get(key), str) for key in ("id", "name", "map_id"))
            or any(type(point.get(key)) not in (int, float) or not math.isfinite(point[key])
                   for key in ("x", "y", "yaw"))
            for point in points
        ):
            raise ValueError("巡检点文件内容不完整")
        if data["schema_version"] == 1:
            for point in points:
                kind, expected = point.pop("kind", None), point.pop("expected", None)
                if not valid_observation(kind, expected):
                    raise ValueError("旧巡检点的观察对象或期望状态无效")
                point["checks"] = [dict(new_check(kind, expected),
                                        resolution="1280x960" if kind == "face" else "640x480")]
        for point in points:
            point["checks"] = validate_checks(point.get("checks"), allow_empty=point.get("navigation_only") is True)
            point["waypoints"] = validate_waypoints(point.get("waypoints", ()), point["map_id"])
        return points

    @staticmethod
    def _number_map(points, map_id):
        number = 0
        for point in points:
            if point["map_id"] == map_id:
                number += 1
                point["name"] = f"巡检点 {number}"

    def record(self, snapshot, checks, waypoints=(), *, voice_name=None, navigation_only=False):
        checks = validate_checks(checks, allow_empty=navigation_only)
        pose = recorded_pose(snapshot, "巡检点")
        verify_point_safe_zone(checks, pose)
        waypoints = validate_waypoints(waypoints, pose["map_id"])
        requested_number = None
        if voice_name is not None:
            voice_name = "".join(unicodedata.normalize("NFKC", voice_name).split())
            numbered = re.fullmatch(r"巡检点([1-9][0-9]{0,2})", voice_name)
            if numbered:
                requested_number = int(numbered[1])
                voice_name = None
            elif not re.fullmatch(r"\w{1,16}", voice_name) or voice_name.startswith(("巡检点", "点位")):
                raise ValueError("语音点名需为 1 至 16 个字或数字，并与巡检点编号区分")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            points = self.load()
            if navigation_only:
                pose = recorded_pose(snapshot, "巡检点")
            if requested_number is not None:
                next_number = 1 + sum(p["map_id"] == pose["map_id"] for p in points)
                if next_number != requested_number:
                    raise ValueError(f"当前下一个编号是巡检点 {next_number}，原有点位已保留")
            if voice_name:
                try:
                    aliases = json.loads(VOICE_ALIASES_FILE.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    aliases = {}
                if not isinstance(aliases, dict):
                    raise ValueError("语音地点别名文件格式无效")
                alias = aliases.get(voice_name)
                if ((isinstance(alias, dict) and alias.get("map_id") == pose["map_id"])
                        or any(p.get("map_id") == pose["map_id"] and voice_name in (p["name"], p.get("voice_name"))
                               for p in points)):
                    raise ValueError(f"当前地图已使用地点名「{voice_name}」")
            point = dict(id=uuid4().hex, frame="map",
                         **pose, checks=checks, waypoints=waypoints,
                         recorded_at=datetime.now().astimezone().isoformat())
            if voice_name:
                point["voice_name"] = voice_name
            if not checks:
                point["navigation_only"] = True
            points.append(point)
            self._number_map(points, point["map_id"])
            check_patrol_routes(None, (), (point,))
            self._save(points)
        return point

    def set_display_alias(self, map_id, point_id, alias, previous):
        alias = alias.strip()
        if len(alias) > 32 or (alias and not alias.isprintable()):
            raise ValueError("别名最多 32 个可显示字符")
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            points = self.load()
            point = next((p for p in points if p["id"] == point_id and p["map_id"] == map_id), None)
            if point is None or point.get("display_alias", "") != previous:
                raise ValueError("点位已变更，请重新选择后编辑")
            if alias:
                point["display_alias"] = alias
            else:
                point.pop("display_alias", None)
            self._save(points)
        return point

    def update_checks(self, point_id, checks):
        checks = validate_checks(checks)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            points = self.load()
            matches = [point for point in points if point["id"] == point_id]
            if len(matches) != 1:
                raise ValueError("无法唯一定位要更新的巡检点")
            point = matches[0]
            verify_point_safe_zone(checks, point)
            point["checks"] = checks
            point.pop("navigation_only", None)
            self._save(points)
        return point

    def update_waypoints(self, point_id, waypoints, expected):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            points = self.load()
            matches = [point for point in points if point["id"] == point_id]
            if len(matches) != 1:
                raise ValueError("无法唯一定位要更新的巡检点")
            point = matches[0]
            if point["waypoints"] != expected:
                raise ValueError("路线已更新，请重新选择巡检点后再编辑")
            updated = validate_waypoints(waypoints, point["map_id"])
            # Always allow a legacy route to be repaired one removal at a time.
            if len(updated) > len(expected) and updated[:len(expected)] == expected:
                for index in range(len(expected), len(updated)):
                    check_new_waypoint(point["name"], updated[:index], updated[index],
                                       point if index == len(updated) - 1 else None)
            point["waypoints"] = updated
            self._save(points)
        return point

    def delete(self, point_id):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            points = self.load()
            matches = [point for point in points if point["id"] == point_id]
            if not matches:
                raise ValueError("该巡检点已不存在")
            if len(matches) != 1:
                raise ValueError("巡检点编号重复，无法确定要删除的点")
            remaining = [point for point in points if point["id"] != point_id]
            self._number_map(remaining, matches[0]["map_id"])
            self._save(remaining)

    def _save(self, points):
        new = dict(schema_version=2, points=points)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                             dir=self.path.parent, prefix=".inspection_points.") as stream:
                tmp = Path(stream.name)
                json.dump(new, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
            tmp.replace(self.path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
