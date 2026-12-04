"""Motion evidence and operator-facing status for a finished patrol."""

import json

MISSION_STATUS = {"COMPLETED": "巡检已完成", "FAILED": "巡检未完成", "CANCELLED": "巡检已取消"}
STOP_WARNING = "停车未确认，请现场检查小车是否停稳"


def motion_outcome(events):
    goal = next((row for row in reversed(events) if row["event"] == "goal_sent"), None)
    if goal is None:
        return {"action_terminal": None, "stop": {"status": "NOT_REQUIRED"}}
    records = {row["event"]: row for row in events if row.get("goal_uuid") == goal["goal_uuid"]}
    action = {key: goal[key] for key in ("goal_uuid", "leg")}
    terminal = records.get("action_terminal")
    settled = records.get("stop_confirmed")
    if terminal is not None:
        action.update(state="TERMINAL", status=terminal["status"])
    else:
        action.update(state="REJECTED" if "goal_rejected" in records else "UNKNOWN", status=None)
    if terminal is not None and settled is not None and terminal["seq"] < settled["seq"]:
        stop = {"status": "CONFIRMED", "wheel_samples": settled["wheel_samples"]}
        if "stamp_ns" in settled:
            stop["stamp_ns"] = settled["stamp_ns"]
    else:
        stop = {"status": "NOT_REQUIRED" if action["state"] == "REJECTED" else "UNCONFIRMED"}
    return {"action_terminal": action, "stop": stop}


def read_mission_events(path):
    events = []
    try:
        with path.open("rb") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    events.append(row)
    except OSError:
        pass
    return events


def legacy_cancel_terminal(summary, events):
    if summary.get("status") != "CANCELLED":
        return None
    motion_events = []
    for row in events:
        if row.get("mission_id") != summary.get("mission_id"):
            continue
        if not isinstance(row.get("goal_uuid"), str) or type(row.get("seq")) is not int:
            continue
        name = row.get("event")
        if (name == "goal_sent" and isinstance(row.get("leg"), str)
                or name == "action_terminal" and row.get("status") in (4, 5, 6)
                or name == "stop_confirmed" and type(row.get("wheel_samples")) is int and row["wheel_samples"] >= 5):
            motion_events.append(row)
    outcome = motion_outcome(motion_events)
    return terminal_state(summary | outcome) if outcome["action_terminal"] is not None else None


def terminal_state(summary):
    return {key: summary[key] for key in ("mission_id", "status", "reason", "action_terminal", "stop")
            if key in summary}


def terminal_message(terminal):
    status = terminal.get("status", "FAILED")
    result = MISSION_STATUS.get(status, status)
    stop = terminal.get("stop", {}).get("status")
    if stop == "UNCONFIRMED":
        return f"{result} · {STOP_WARNING}"
    if status == "CANCELLED" and stop == "CONFIRMED":
        return f"{result} · 车轮停稳已确认"
    return " · ".join(filter(None, (result, terminal.get("reason"))))
