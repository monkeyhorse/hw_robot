"""Named inspection queues, scoped to the map containing their points."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path


from .inspection_points import point_label


def next_name(plans):
    number = 1
    while str(number) in plans:
        number += 1
    return str(number)


def valid_name(name):
    return (isinstance(name, str) and 0 < len(name) <= 60 and name == name.strip()
            and name.isprintable())


def resolve_queue(point_ids, points, map_id):
    available = {p["id"]: p for p in points if p["map_id"] == map_id}
    if not point_ids or len(set(point_ids)) != len(point_ids):
        raise ValueError("请选择巡检点，每个点只能加入一次")
    queue = []
    missing = []
    for number, identifier in enumerate(point_ids, 1):
        point = available.get(identifier)
        if point is None or not point["checks"]:
            missing.append(str(number))
        else:
            queue.append((identifier, point_label(point)))
    return queue, missing


class PlanStore:
    def __init__(self, points_path):
        self.path = Path(points_path).with_suffix(".plans.sqlite3")

    def for_map(self, map_id):
        if not map_id or not self.path.exists():
            return {}
        try:
            with closing(sqlite3.connect(self.path, timeout=0.5)) as db:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plan_returns'").fetchone()
                profiles = dict(db.execute("SELECT name, profile FROM plan_returns WHERE map_id=?", (map_id,))) if exists else {}
                rows = db.execute("SELECT name, points FROM plans WHERE map_id = ? ORDER BY name", (map_id,))
                return {name: {"point_ids": json.loads(points), "return_profile": profiles.get(name, "direct")}
                        for name, points in rows}
        except sqlite3.Error as exc:
            raise ValueError(f"无法读取巡检方案：{exc}") from exc

    def save(self, map_id, name, point_ids, previous, profile):
        if not map_id or not valid_name(name):
            raise ValueError("请输入 1 至 60 个可显示字符作为方案名称")
        if profile not in ("direct", "waypoints"):
            raise ValueError("请选择返航方式")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with closing(sqlite3.connect(self.path, timeout=0.5)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS plans "
                           "(map_id TEXT, name TEXT, points TEXT NOT NULL, PRIMARY KEY(map_id, name))")
                row = db.execute("SELECT points FROM plans WHERE map_id = ? AND name = ?", (map_id, name)).fetchone()
                db.execute("CREATE TABLE IF NOT EXISTS plan_returns "
                           "(map_id TEXT, name TEXT, profile TEXT NOT NULL, PRIMARY KEY(map_id, name))")
                saved = db.execute("SELECT profile FROM plan_returns WHERE map_id=? AND name=?", (map_id, name)).fetchone()
                current = {"point_ids": json.loads(row[0]), "return_profile": saved[0] if saved else "direct"} if row else None
                if current != previous:
                    raise ValueError("同名方案已变更，请重新选择后保存")
                db.execute("INSERT OR REPLACE INTO plans VALUES (?, ?, ?)",
                           (map_id, name, json.dumps(point_ids)))
                db.execute("INSERT OR REPLACE INTO plan_returns VALUES (?, ?, ?)", (map_id, name, profile))
        except sqlite3.Error as exc:
            raise ValueError(f"无法保存巡检方案：{exc}") from exc
