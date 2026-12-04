"""Expose the existing inspection panel through the browser dashboard."""

import json
import re
from collections import Counter
from datetime import datetime
from itertools import chain
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4

from PyQt5.QtCore import QObject, Qt, pyqtSlot
from PyQt5.QtWidgets import QApplication

from .patrol_plans import valid_name
from .inspection_points import TARGET_LABELS, live_map_id
from .site_mapping import in_progress


MISSION_ID = re.compile(r"\d{8}-\d{6}-[a-f0-9]{8}")
POINT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MISSION_INSTANCE_ID = re.compile(r"[a-f0-9]{32}")
PHOTO_ROOTS = ("evidence", "route_faces", "route_poses")
REPORT_ASSET = re.compile(rf"(?:{'|'.join(PHOTO_ROOTS)})/(?:[A-Za-z0-9_-]+/){{0,2}}(?:original|marked)\.jpg")
PHOTO_VARIANTS = ("original", "marked")
ROUTE_STATION = re.compile(r"observation_([1-9][0-9]?)")
INTERRUPTED_STATION_STATUSES = ("FAILED", "CANCELLED")
VISITED_STATION_STATUSES = ("RUNNING", "COMPLETED", *INTERRUPTED_STATION_STATUSES)


def _mission_file(directory, filename):
    try:
        path = (directory / filename).resolve(strict=True)
        if path.is_relative_to(directory) and path.is_file():
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _mission_document(directory, filename):
    if directory is None or (path := _mission_file(directory, filename)) is None:
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if isinstance(document, dict) and document.get("mission_id", directory.name) == directory.name:
        return document
    return None


def _mission_summary(directory):
    return _mission_document(directory, "summary.json")


def _summary_records(summary, field):
    rows = summary.get(field)
    if isinstance(rows, list):
        return [row for row in rows if isinstance(row, dict)]
    if field == "checks" and isinstance(summary.get("check"), dict):
        return [summary["check"]]
    return []


def _mission_events(directory):
    path = _mission_file(directory, "events.jsonl")
    if path is None:
        return
    try:
        with path.open("rb") as log:
            for line in log:
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, dict) and row.get("mission_id", directory.name) == directory.name:
                    yield row
    except OSError:
        return


def _station_number(station, leg=None):
    if type(station) is int:
        return station
    match = ROUTE_STATION.fullmatch(leg) if isinstance(leg, str) else None
    return int(match[1]) if match else None


def _mission_map_id(*documents):
    identifiers = {map_id for document in documents
                   if isinstance(map_id := document.get("map_id"), str) and map_id}
    return identifiers.pop() if len(identifiers) == 1 else None


def _saved_station_ids(*station_lists):
    candidates = {}
    for station in chain.from_iterable(station_lists):
        number, identifier = station.get("number"), station.get("id")
        if type(number) is int and number > 0 and isinstance(identifier, str) and POINT_ID.fullmatch(identifier):
            candidates.setdefault(number, set()).add(identifier)
    counts = Counter(identifier for identifiers in candidates.values() for identifier in identifiers)
    unique = {number: next(iter(identifiers)) for number, identifiers in candidates.items() if len(identifiers) == 1}
    return {number: identifier for number, identifier in unique.items() if counts[identifier] == 1}


def _event_station(row, station_ids):
    number, identifier = row.get("station"), row.get("station_id")
    if type(number) is int and number in station_ids and identifier in (None, station_ids[number]):
        return number
    return None


def _recorded_time(value):
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def _stations_with_history(directory, summary, manifest):
    finished = _summary_records(summary, "stations")
    planned = _summary_records(manifest, "stations")
    station_ids = _saved_station_ids(finished, planned)
    rows = [dict(row, id=station_ids.get(_station_number(row.get("number"))), last_at=None)
            for row in finished or planned]
    timed = {row["number"]: row for row in rows if row["id"] is not None}
    timestamps = {}

    def remember(number, when):
        if when is not None and (number not in timestamps or when > timestamps[number]):
            timestamps[number] = when

    for row in chain(finished, planned):
        number = _station_number(row.get("number"))
        if number in timed and row.get("id") in (None, station_ids[number]):
            for field in ("last_at", "started_at", "completed_at", "failed_at", "cancelled_at"):
                remember(number, _recorded_time(row.get(field)))

    current = None
    if timed:
        for event in _mission_events(directory):
            if event.get("mission_id") != directory.name:
                continue
            key = event.get("event")
            number = _event_station(event, station_ids)
            if number in timed and key in ("station_started", "inspection_recorded", "station_completed"):
                remember(number, _recorded_time(event.get("time")))
                if key == "station_started":
                    current = number
                elif key == "station_completed":
                    if not finished:
                        timed[number]["status"] = "COMPLETED"
                    if current == number:
                        current = None
            elif key == "task_interrupted" and current is not None:
                if not finished and summary.get("status") in INTERRUPTED_STATION_STATUSES:
                    timed[current]["status"] = summary["status"]
                if timed[current].get("status") in INTERRUPTED_STATION_STATUSES:
                    remember(current, _recorded_time(event.get("time")))
                current = None

    for number, row in timed.items():
        if row.get("status") in VISITED_STATION_STATUSES and number in timestamps:
            row["last_at"] = timestamps[number].isoformat()
    return rows


def _photo_url(directory, asset):
    if isinstance(asset, str) and REPORT_ASSET.fullmatch(asset) and _mission_file(directory, asset):
        return f"/reports/{directory.name}/{asset}"
    return None


def _photo_directories(directory):
    pending = [(directory / root, 0) for root in PHOTO_ROOTS]
    while pending:
        folder, depth = pending.pop()
        relative = folder.relative_to(directory).as_posix()
        try:
            if not folder.resolve(strict=True).is_relative_to(directory) or not folder.is_dir():
                continue
            yield relative
            if depth < 2:
                pending.extend((child, depth + 1) for child in folder.iterdir()
                               if REPORT_ASSET.fullmatch(f"{relative}/{child.name}/original.jpg"))
        except (OSError, RuntimeError):
            continue


def validate_command(data):
    if not isinstance(data, dict):
        return False
    if data.get("action") == "cancel":
        if "instance_id" not in data:
            return True
        identifier = data["instance_id"]
        return isinstance(identifier, str) and bool(MISSION_INSTANCE_ID.fullmatch(identifier))
    if data.get("action") == "set_point_alias":
        return (isinstance(data.get("map_id"), str) and bool(data["map_id"])
                and isinstance(data.get("point_id"), str) and bool(POINT_ID.fullmatch(data["point_id"]))
                and isinstance(data.get("alias"), str) and len(data["alias"]) <= 32
                and isinstance(data.get("previous"), str))
    if data.get("return_profile", "direct") not in ("direct", "waypoints"):
        return False
    if data.get("action") == "save_plan":
        previous = data.get("previous")
        if not (valid_name(data.get("name")) and isinstance(data.get("map_id"), str)
                and data["map_id"] and (previous is None or isinstance(previous, (list, dict)))):
            return False
    elif data.get("action") != "start" or data.get("confirmed") is not True:
        return False
    points = data.get("point_ids")
    return (isinstance(points, list) and 0 < len(points) <= 32
            and all(isinstance(point, str) and POINT_ID.fullmatch(point) for point in points)
            and len(set(points)) == len(points))


class Dashboard(QObject):
    def __init__(self, window, token, reports_root):
        super().__init__()
        self.window = window
        self.token = token
        self.panel = getattr(window, "phase2", None)
        self.reports_root = Path(reports_root)
        self._points_key = None
        self._points = []
        self._reports_lock = Lock()
        self._reports = []
        self._reports_due = 0.0
        self._instance_worker = None
        self._instance_id = None
        self._progress_worker = None
        self._progress = None
        self._progress_ids = {}
        self._progress_interrupted = False
        self._progress_summary_due = 0.0
        if self.panel is not None:
            self.panel.update_event.connect(self._observe_mission_event, Qt.QueuedConnection)
        self.state = {"token": token, "vision": "", "mission": {"active": False, "instance_id": None, "can_start": False,
                                                 "can_cancel": False, "message": "正在读取车机状态",
                                                 "events": [], "progress": None},
                      "map_id": None, "points": []}

    @pyqtSlot(object)
    def _observe_mission_event(self, event):
        worker = self.panel.worker
        if worker is None or not isinstance(event, dict):
            return
        key, identifier = event.get("event"), event.get("mission_id")
        if key == "task_started":
            self._progress_worker = worker
            self._progress = None
            self._progress_ids = {}
            self._progress_interrupted = False
            when = _recorded_time(event.get("time"))
            if when is None or not isinstance(identifier, str):
                return
            # The panel emits task_started after the worker writes its mission manifest.
            directory = self._mission_directory(identifier)
            manifest = _mission_document(directory, "mission.json")
            if not manifest or manifest.get("mission_id") != identifier or manifest.get("test"):
                return
            map_id = _mission_map_id(manifest)
            planned = _summary_records(manifest, "stations")
            station_ids = _saved_station_ids(planned)
            if not map_id or not station_ids or len(station_ids) != len(planned):
                return
            self._progress_ids = station_ids
            self._progress = {"mission_id": identifier, "map_id": map_id, "updated_at": when.isoformat(),
                              "stations": [{"id": station_id, "status": "NOT_VISITED"}
                                           for station_id in station_ids.values()]}
            return
        progress = self._progress
        if progress is None or worker is not self._progress_worker or identifier != progress["mission_id"]:
            return
        stations = progress["stations"]
        if key in ("station_started", "station_completed"):
            number = _event_station(event, self._progress_ids)
            if number is None:
                return
            station_id = self._progress_ids[number]
            status = "RUNNING" if key == "station_started" else "COMPLETED"
            stations = [dict(station, status=status) if station["id"] == station_id else station
                        for station in stations]
        elif key == "task_interrupted":
            self._progress_interrupted = True
            self._progress_summary_due = 0.0
        elif key != "parked":
            return
        when = _recorded_time(event.get("time"))
        self._progress = dict(progress, stations=stations,
                              updated_at=when.isoformat() if when is not None else progress["updated_at"])

    def _mission_progress(self, worker, map_id):
        progress = self._progress
        if worker is None or worker is not self._progress_worker or progress is None or progress["map_id"] != map_id:
            return None
        now = monotonic()
        if self._progress_interrupted and now >= self._progress_summary_due:
            # The final summary classifies the interruption after navigation cleanup.
            self._progress_summary_due = now + 0.5
            summary = _mission_summary(self._mission_directory(progress["mission_id"]))
            if summary is not None and summary.get("map_id", map_id) == map_id:
                self._progress_interrupted = False
                terminal = {station_id: row["status"] for row in _summary_records(summary, "stations")
                            if (station_id := self._progress_ids.get(_station_number(row.get("number"))))
                            == row.get("id") and station_id and row.get("status") in INTERRUPTED_STATION_STATUSES}
                self._progress = progress = dict(progress, stations=[
                    dict(station, status=terminal[station["id"]]) if station["id"] in terminal else station
                    for station in progress["stations"]])
        return progress

    def ready_map(self):
        panel = self.panel
        rviz = getattr(getattr(self.window, "rviz", None), "controls", None)
        if (panel is None or not panel.armed or panel.worker is not None
                or (rviz and rviz.claims_motion) or QApplication.activeModalWidget() is not None
                or not panel.tabs.isTabEnabled(panel.tabs.indexOf(panel)) or in_progress()
                or panel.speed_controls.updating):
            return None
        telemetry = self.window.navigation.reader.snapshot()
        if not (telemetry.stationary and telemetry.odom is not None and telemetry.nav2_visible):
            return None
        frame = self.window.pipeline.frame
        camera = self.window.pipeline.rgb_status()
        if not (camera[1] and camera[2] and frame is not None and monotonic() - frame.received_at <= 1.0):
            return None
        try:
            return live_map_id(telemetry)
        except ValueError:
            return None

    def _active_instance_id(self, worker):
        if worker is not self._instance_worker:
            self._instance_worker = worker
            self._instance_id = uuid4().hex if worker is not None else None
        return self._instance_id

    def refresh(self):
        panel = self.panel
        if panel is None:
            return
        worker = panel.worker
        active = worker is not None
        telemetry = self.window.navigation.reader.snapshot()
        map_id = telemetry.grid.map_id if telemetry.grid is not None else None
        points_key = map_id, panel.point_store.revision()
        if self._points_key != points_key:
            try:
                self._points = [
                    {"id": point["id"], "name": point["name"], "alias": point.get("display_alias", ""), "enabled": bool(point["checks"]),
                     "x": point["x"], "y": point["y"],
                     "actions": [TARGET_LABELS[check["kind"]] for check in point["checks"]]}
                    for point in panel.point_store.load() if map_id is not None and point["map_id"] == map_id
                ]
            except (OSError, ValueError):
                self._points = []
            self._points_key = points_key
        ready = self.ready_map() is not None
        message = panel.mission_notice() or panel.banner.text()
        if not active and message == "现场受监督巡检":
            message = "小车已停稳，可以巡检" if ready else "等待小车停稳、定位、导航和相机就绪"
        vision = ""
        task_preview = getattr(getattr(panel, "preview", None), "task_preview", (None, None))
        if active and (latest := task_preview[1]):
            frame, response = latest
            if monotonic() - frame.received_at <= .8:
                states = {item.get("fall") for item in response.get("detections", [])}
                labels = {"fall_candidate": "疑似跌倒", "lying_candidate": "地板持续横躺",
                          "horizontal_review": "横躺 · 区域待复核", "bed_rest": "床区横躺",
                          "safe_rest": "安全区内横躺",
                          "horizontal": "横躺 · 观察中", "upright": "直立", "unclear": "姿态待复核"}
                vision = next((labels[key] for key in labels if key in states), "")
        try:
            plans = panel.plans if panel.points_map_id == map_id else panel.plan_store.for_map(map_id)
        except (ValueError, OSError):
            plans = {}
        self.state = {"token": self.token, "plans": {n: p["point_ids"] for n, p in plans.items()},
                      "plan_returns": {n: p["return_profile"] for n, p in plans.items()}, "map_id": map_id, "vision": vision, "mission": {"active": active,
                      "instance_id": self._active_instance_id(worker),
                      "can_start": ready and any(point["enabled"] for point in self._points),
                      "can_cancel": active and panel.cancel_button.isEnabled(), "message": message,
                      "terminal": None if active else panel.last_terminal,
                      "events": panel.events.toPlainText().splitlines()[-20:],
                      "progress": self._mission_progress(worker, map_id)}, "points": self._points}

    def execute(self, command):
        panel = self.panel
        if command["action"] == "set_point_alias":
            if panel is None:
                raise ValueError("巡检面板尚未就绪")
            panel.set_point_alias(command["map_id"], command["point_id"], command["alias"], command["previous"])
            return
        if command["action"] == "save_plan":
            if panel is None:
                raise ValueError("巡检面板尚未就绪")
            previous = command.get("previous")
            if isinstance(previous, list):
                previous = {"point_ids": previous, "return_profile": "direct"}
            panel.save_plan(command["map_id"], command["name"], command["point_ids"], previous,
                            command.get("return_profile", "direct"))
            return
        if command["action"] == "cancel":
            worker = panel.worker if panel is not None else None
            if worker is not None:
                if "instance_id" in command and command["instance_id"] != self._active_instance_id(worker):
                    raise ValueError("巡检任务已变更，请核对当前任务后再取消")
                if panel.cancel_button.isEnabled():
                    panel.cancel()
            return
        map_id = self.ready_map()
        if map_id is None:
            raise ValueError("小车须停稳，定位、导航和相机须就绪，且没有其他控制操作")
        point_ids = command["point_ids"]
        points = {point["id"]: point for point in panel.point_store.load() if point["map_id"] == map_id}
        if any(point_id not in points or not points[point_id]["checks"] for point_id in point_ids):
            raise ValueError("请选择当前地图中已保存巡检对象的点位")
        if panel.saved_settings_changed() and panel.loaded_point["id"] in point_ids:
            raise ValueError("请先在车机保存当前巡检点的对象设置")
        if "map_id" in command and command["map_id"] != map_id:
            raise ValueError("当前地图已切换，请重新核对巡检队列")
        panel.start_worker(None, None, (), tuple(points[point_id] for point_id in point_ids),
                           return_profile=command.get("return_profile"))
        if panel.worker is None:
            raise ValueError(panel.banner.text())

    def reports(self):
        now = monotonic()
        with self._reports_lock:
            if now < self._reports_due:
                return self._reports
            reports = []
            try:
                directories = sorted(self.reports_root.iterdir(), reverse=True)
            except OSError:
                directories = ()
            for directory in directories:
                identifier = directory.name
                if not MISSION_ID.fullmatch(identifier) or not self.report_path(identifier, "report.html"):
                    continue
                try:
                    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
                    created = datetime.strptime(identifier[:15], "%Y%m%d-%H%M%S")
                except (OSError, ValueError):
                    continue
                if not isinstance(summary, dict) or summary.get("test"):
                    continue
                reports.append({"id": identifier, "title": "巡检报告",
                                "created_at": created.strftime("%Y-%m-%d %H:%M:%S"),
                                "url": f"/reports/{identifier}/report.html"})
                if len(reports) == 12:
                    break
            self._reports = reports
            self._reports_due = now + 5
            return reports

    def _mission_directory(self, identifier):
        if not MISSION_ID.fullmatch(identifier):
            return None
        try:
            directory = self.reports_root.resolve() / identifier
            if directory.resolve(strict=True) == directory and directory.is_dir():
                return directory
        except (OSError, ValueError, RuntimeError):
            pass
        return None

    def report_path(self, identifier, asset):
        if asset != "report.html" and not REPORT_ASSET.fullmatch(asset):
            return None
        directory = self._mission_directory(identifier)
        return _mission_file(directory, asset) if directory is not None else None

    def mission_detail(self, identifier):
        directory = self._mission_directory(identifier)
        summary = _mission_summary(directory)
        if summary is None:
            return None
        manifest = _mission_document(directory, "mission.json") or {}
        checks = _summary_records(summary, "checks")
        for index, check in enumerate(checks):
            evidence = check.get("evidence")
            if isinstance(evidence, dict):
                checks[index] = {**check, "evidence": {variant: _photo_url(directory, evidence.get(variant))
                                                       for variant in PHOTO_VARIANTS}}
        return {
            "mission_id": identifier,
            "map_id": _mission_map_id(summary, manifest),
            "status": summary["status"] if isinstance(summary.get("status"), str) else "UNKNOWN",
            "return": summary["return"] if isinstance(summary.get("return"), str) else "UNKNOWN",
            "reason": summary["reason"] if isinstance(summary.get("reason"), str) else "",
            "stations": _stations_with_history(directory, summary, manifest),
            "checks": checks,
        }

    def mission_photos(self, identifier):
        directory = self._mission_directory(identifier)
        summary = _mission_summary(directory)
        if summary is None:
            return None

        stations = {}
        for station in _summary_records(summary, "stations"):
            number, name = station.get("number"), station.get("name")
            if type(number) is int and isinstance(name, str):
                stations[number] = name

        photo_stations = {}
        for record in chain(_mission_events(directory), _summary_records(summary, "checks")):
            evidence = record.get("evidence")
            number = _station_number(record.get("station"), record.get("leg"))
            if number not in stations or not isinstance(evidence, dict):
                continue
            for variant in PHOTO_VARIANTS:
                asset = evidence.get(variant)
                if isinstance(asset, str) and REPORT_ASSET.fullmatch(asset):
                    photo_stations[asset.rsplit("/", 1)[0]] = stations[number]

        photos = []
        for folder in sorted(_photo_directories(directory)):
            original_url, marked_url = (_photo_url(directory, f"{folder}/{variant}.jpg") for variant in PHOTO_VARIANTS)
            if original_url is None and marked_url is None:
                continue
            root, _, route = folder.partition("/")
            number = _station_number(None, route.partition("/")[0]) if root != "evidence" else None
            photos.append({"id": folder, "station_name": photo_stations.get(folder, stations.get(number)),
                           "original_url": original_url, "marked_url": marked_url})
        return {"mission_id": identifier, "photos": photos}
