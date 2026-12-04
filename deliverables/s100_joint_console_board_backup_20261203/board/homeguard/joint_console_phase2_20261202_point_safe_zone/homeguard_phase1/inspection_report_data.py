"""Read the board's existing mission, event, and evidence files."""

from dataclasses import dataclass
from math import isfinite
from pathlib import Path
import json
import re


STATUS = {"NORMAL": "正常", "ABNORMAL": "异常", "INDETERMINATE": "待复核",
          "NOT_CHECKED": "未检查", "COMPLETED": "已完成", "FAILED": "失败",
          "CANCELLED": "已取消", "RUNNING": "进行中", "INCOMPLETE": "报告未完成",
          "SUCCEEDED": "已返位", "NOT_STARTED": "未返位", "RETURNING": "返位中"}
RISK_ORDER = {"ABNORMAL": 0, "INDETERMINATE": 1, "NOT_CHECKED": 2, "NORMAL": 3}
TIMELINE = {
    "task_started": "开始巡检", "ready": "就绪", "station_started": "前往巡检点",
    "goal_sent": "发送导航目标", "stop_confirmed": "到点停稳",
    "heading_correction_started": "低速补转", "heading_correction_completed": "补转后停稳",
    "heading_correction_failed": "补转未完成",
    "position_correction_started": "开始重新靠点", "position_correction_completed": "重新靠点后停稳",
    "position_correction_failed": "重新靠点未完成",
    "inspection_started": "开始检查", "inspection_recorded": "已保存检查结果",
    "station_completed": "完成点位", "route_face_observed": "途中人脸观察",
    "route_face_unavailable": "途中人脸观察不可用",
    "route_pose_observed": "途中姿态观察", "route_pose_unavailable": "途中姿态观察不可用", "parked": "已返位",
    "task_interrupted": "任务中断",
}


def read_document(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def read_events(path):
    events = []
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    events.append(event)
    except (OSError, UnicodeError):
        pass
    return events


def history(root):
    try:
        return sorted((path for path in root.iterdir()
                       if re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{8}", path.name)
                       and path.is_dir() and not path.is_symlink()), reverse=True)
    except OSError:
        return []


def revision(directory):
    result = []
    for name in ("mission.json", "summary.json", "events.jsonl", "report.html"):
        try:
            stat = (directory / name).stat()
            result.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            result.append(None)
    return tuple(result)


def evidence_file(directory, relative):
    if not isinstance(relative, str) or not relative:
        return None
    try:
        path = (directory / relative).resolve()
        return path if path.is_relative_to(directory.resolve()) and path.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def xy(value):
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        x, y = value[:2]
        if all(type(v) in (int, float) and isfinite(v) for v in (x, y)):
            return x, y
    return None


@dataclass
class Report:
    directory: Path
    mission: dict
    summary: dict
    events: list
    checks: list
    stations: list
    encounters: list
    status: str
    return_status: str


def load_report(directory, running=False):
    mission = read_document(directory / "mission.json")
    summary = read_document(directory / "summary.json")
    events = read_events(directory / "events.jsonl")
    checks = {}
    saved_checks = summary.get("checks") or ([summary["check"]] if summary.get("check") else [])
    for index, record in enumerate((*mission.get("checks", []), *saved_checks), 1):
        if isinstance(record, dict):
            number = record.get("number", 1 if len(saved_checks) == 1 else index)
            checks.setdefault(number, {"status": "NOT_CHECKED", "number": number}).update(record)
    encounters = []
    for event in events:
        kind = event.get("event")
        if kind == "inspection_recorded" and "number" in event:
            checks.setdefault(event["number"], {}).update(event)
        elif kind in ("route_face_observed", "route_pose_observed"):
            encounters.append(event)
    stations = list(summary.get("stations") or mission.get("stations") or [])
    target = mission.get("target")
    if not stations and (target is not None or checks):
        stations = [{"number": 1, "name": "巡检点", "target": target}]
    status = summary.get("status") or ("RUNNING" if running else "INCOMPLETE")
    return_status = summary.get("return", "NOT_STARTED")
    if not summary:
        if any(event.get("event") == "parked" for event in events):
            return_status = "SUCCEEDED"
        elif running and any(event.get("event") == "goal_sent" and event.get("leg") == "parking"
                             for event in events):
            return_status = "RETURNING"
    return Report(directory, mission, summary, events, list(checks.values()), stations,
                  encounters, status, return_status)
