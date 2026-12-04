"""Exercise task ordering against recorded-style events without a ROS motion backend."""

from dataclasses import dataclass, field
from uuid import uuid4


@dataclass
class Attempt:
    attempt_id: str = field(default_factory=lambda: uuid4().hex)
    state: str = "IDLE"
    cancel_reason: str = ""
    stop_at: float = 0.0
    records: list = field(default_factory=list)

    def record(self, event, **data):
        self.records.append({"schema_version": 1, "seq": len(self.records) + 1,
                             "attempt_id": self.attempt_id, "event": event,
                             "state": self.state, "replay": True, **data})

    def dispatch(self):
        if self.state != "IDLE":
            self.record("duplicate_dispatch_ignored")
            return
        self.state = "NAVIGATING"
        self.record("dispatch")

    def cancel(self, reason):
        if self.state != "NAVIGATING":
            return
        self.cancel_reason = reason
        self.state = "CANCEL_PENDING"
        self.record("cancel_requested", reason=reason)

    def result(self, attempt_id, status):
        if attempt_id != self.attempt_id or self.state not in ("NAVIGATING", "CANCEL_PENDING"):
            self.record("stale_result_ignored", received_attempt_id=attempt_id, status=status)
            return
        if self.state == "CANCEL_PENDING":
            self.state = "WAIT_CANCEL_STOP"
        elif status == "SUCCEEDED":
            self.state = "WAIT_STOP"
        else:
            self.state = "FAILED"
        self.record("action_terminal", status=status)

    def stopped(self, at):
        if self.state == "WAIT_CANCEL_STOP":
            self.state = self.cancel_reason
        elif self.state == "WAIT_STOP":
            self.stop_at = at
            self.state = "WAIT_RGB"
        else:
            return
        self.record("stop_confirmed", sample_time=at)

    def frame(self, at):
        if self.state == "WAIT_RGB" and at > self.stop_at:
            self.state = "COMPLETED"
            self.record("fresh_frame", sample_time=at)
        else:
            self.record("frame_ignored", sample_time=at)


SCENARIOS = {
    "success": "成功并等待新帧",
    "timeout": "导航超时",
    "late": "迟到结果及重复派发",
    "cancel": "取消及停稳",
}


def run_replay(scenario):
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown replay: {scenario}")
    attempt = Attempt()
    attempt.dispatch()
    if scenario in {"timeout", "cancel"}:
        attempt.cancel("TIMED_OUT" if scenario == "timeout" else "CANCELLED")
        attempt.cancel(attempt.cancel_reason)
        attempt.result(attempt.attempt_id, "SUCCEEDED" if scenario == "timeout" else "CANCELED")
        attempt.frame(3)
        attempt.stopped(4)
        attempt.result(attempt.attempt_id, "SUCCEEDED")
    else:
        if scenario == "late":
            attempt.dispatch()
            attempt.result("previous-attempt", "SUCCEEDED")
        attempt.result(attempt.attempt_id, "SUCCEEDED")
        attempt.frame(1)
        attempt.stopped(2)
        attempt.frame(2)
        attempt.frame(3)
        if scenario == "late":
            attempt.result(attempt.attempt_id, "SUCCEEDED")
    return attempt
