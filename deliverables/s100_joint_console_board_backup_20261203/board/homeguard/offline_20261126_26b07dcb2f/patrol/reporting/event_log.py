from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from robotclaw.models import Pose2D


@dataclass(frozen=True)
class Observation:
    view: str
    image_path: str
    captured_at: str
    image_source: str
    robot_pose: Pose2D
    detection: dict[str, Any] | None = None


@dataclass(frozen=True)
class InspectionEvent:
    mission_id: str
    point_id: str
    room: str
    target_type: str
    status: str
    captured_at: str
    image_path: str
    image_source: str
    robot_pose: Pose2D
    note: str
    event_id: str = ""
    predicted_label: str = ""
    confidence: float | None = None
    method: str = ""
    observations: list[Observation] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class JsonlEventLog:
    """Append-only event log; every observation is flushed to disk immediately."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.events: list[InspectionEvent] = []

    def append(self, event: InspectionEvent) -> None:
        self.events.append(event)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
            handle.flush()


def append_jsonl(path: str | Path, record: dict[str, Any]) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
