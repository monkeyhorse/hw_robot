from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable

from .risk_policy import halt_reason
from perception.base import DetectionResult
from perception.registry import build_detector
from robotclaw.backend import RobotBackend
from robotclaw.models import ImageFrame, InspectionPoint, SceneConfig
from reporting.event_log import InspectionEvent, JsonlEventLog, Observation, append_jsonl
from reporting.report import HtmlReportGenerator

LOGGER = logging.getLogger(__name__)


class MissionState(str, Enum):
    IDLE = "IDLE"
    NAVIGATING = "NAVIGATING"
    OBSERVING = "OBSERVING"
    REVIEWING = "REVIEWING"
    RECORDING = "RECORDING"
    REPORTING = "REPORTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    HALTED = "HALTED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class MissionResult:
    mission_id: str
    status: MissionState
    run_dir: Path
    report_path: Path
    event_count: int
    metrics_path: Path | None = None


class PatrolMission:
    """Run configurable patrol, real image inference and active review."""

    def __init__(
        self,
        backend: RobotBackend,
        scene: SceneConfig,
        runs_root: str | Path,
        mission_id: str | None = None,
        stop_on_risk: bool = False,
        cancel_requested: Callable[[], bool] | None = None,
        collect_review: bool = False,
    ) -> None:
        self.stop_on_risk = stop_on_risk
        self.cancel_requested = cancel_requested or (lambda: False)
        self.collect_review = collect_review
        self.backend = backend
        self.scene = scene
        self.runs_root = Path(runs_root)
        self.mission_id = mission_id or (
            datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        )
        self.state = MissionState.IDLE
        self.state_history: list[MissionState] = [MissionState.IDLE]

    def _transition(self, next_state: MissionState) -> None:
        self.state = next_state
        self.state_history.append(next_state)
        LOGGER.info("Mission %s: %s", self.mission_id, next_state.value)

    @staticmethod
    def _observation(
        view: str,
        frame: ImageFrame,
        pose,
        detection: DetectionResult | None,
    ) -> Observation:
        return Observation(
            view=view,
            image_path=str(frame.path),
            captured_at=frame.captured_at,
            image_source=frame.source,
            robot_pose=pose,
            detection=detection.to_dict() if detection else None,
        )

    def run(self, points: tuple[InspectionPoint, ...] | None = None) -> MissionResult:
        run_dir = self.runs_root / self.mission_id
        run_dir.mkdir(parents=True, exist_ok=False)
        event_log = JsonlEventLog(run_dir / "events.jsonl")
        reporter = HtmlReportGenerator(run_dir)
        report_metrics: list[dict] = []
        metrics_path = run_dir / "report_metrics.jsonl"
        selected_points = points or self.scene.points

        def update_report() -> Path:
            return reporter.generate(
                self.mission_id,
                self.scene.scene_id,
                self.state.value,
                event_log.events,
                self.backend.navigation_records(),
                report_metrics,
                self.scene.grid,
            )

        try:
            for index, point in enumerate(selected_points, start=1):
                if self.cancel_requested():
                    raise RuntimeError("Collection cancelled")
                self._transition(MissionState.NAVIGATING)
                navigation = self.backend.navigate_to(point.point_id)
                if not navigation.success:
                    raise RuntimeError(navigation.message)
                if self.cancel_requested():
                    raise RuntimeError("Collection cancelled")

                detector = build_detector(point)
                observations: list[Observation] = []
                self._transition(MissionState.OBSERVING)
                frame = self.backend.capture_image()
                first = detector.detect(frame.path) if detector else None
                observations.append(self._observation("primary", frame, self.backend.get_pose(), first))
                final = first
                note = "图像已采集，尚未执行异常检测"

                if detector is None and self.collect_review and point.has_review:
                    self._transition(MissionState.REVIEWING)
                    if self.cancel_requested():
                        raise RuntimeError("Collection cancelled")
                    review_navigation = self.backend.navigate_to_review(point.point_id)
                    if not review_navigation.success:
                        raise RuntimeError(review_navigation.message)
                    review_frame = self.backend.capture_review_image()
                    observations.append(self._observation("review", review_frame, self.backend.get_pose(), None))
                    note = "主备用位图像已采集，尚未执行异常检测；备用位为计划采集，不是视觉触发复核"

                if first:
                    note = first.reason
                    review_below = float(point.detector_config.get("review_below", 0.80))
                    needs_review = first.state == "UNCERTAIN" or (
                        first.state == "ABNORMAL" and first.confidence < review_below
                    )
                    if needs_review and point.has_review:
                        self._transition(MissionState.REVIEWING)
                        review_navigation = self.backend.navigate_to_review(point.point_id)
                        if not review_navigation.success:
                            raise RuntimeError(review_navigation.message)
                        review_frame = self.backend.capture_review_image()
                        second = detector.detect(review_frame.path)
                        observations.append(
                            self._observation("review", review_frame, self.backend.get_pose(), second)
                        )
                        final = second
                        note = f"初次结果需复核；已移动至备用观察位。{second.reason}"
                    elif needs_review:
                        note = f"需要复核但未配置备用观察位。{first.reason}"

                if self.cancel_requested():
                    raise RuntimeError("Collection cancelled")
                self._transition(MissionState.RECORDING)
                status = final.state if final else "COLLECTED"
                event = InspectionEvent(
                    mission_id=self.mission_id,
                    event_id=f"{self.mission_id}-{index:03d}",
                    point_id=point.point_id,
                    room=point.room,
                    target_type=point.target_type,
                    status=status,
                    captured_at=observations[-1].captured_at,
                    image_path=observations[-1].image_path,
                    image_source=observations[-1].image_source,
                    robot_pose=self.backend.get_pose(),
                    note=note,
                    predicted_label=final.predicted_label if final else "",
                    confidence=final.confidence if final else None,
                    method=final.method if final else "",
                    observations=observations,
                )
                event_log.append(event)
                report_started = time.perf_counter()
                update_report()
                metric = {
                    "event_id": event.event_id,
                    "point_id": point.point_id,
                    "latency_ms": round((time.perf_counter() - report_started) * 1000, 3),
                    "measured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                }
                report_metrics.append(metric)
                append_jsonl(metrics_path, metric)
                if status == "ABNORMAL":
                    LOGGER.warning("Abnormal event at %s: %s", point.point_id, note)

                reason = halt_reason(point.target_type, final) if self.stop_on_risk else None
                if reason:
                    response = dict(action='STOP_AND_WAIT', reason=reason, event_id=event.event_id,
                                    point_id=point.point_id, observation_status=status,
                                    source=event.method, requested_at=datetime.now().astimezone().isoformat(),
                                    stop_confirmed=False, pending_points=[p.point_id for p in selected_points[index:]])
                    response_path=run_dir/'risk_response.json'
                    response_path.write_text(json.dumps(response,ensure_ascii=False,indent=2),encoding='utf-8')
                    try:
                        self.backend.stop()
                    except Exception as exc:
                        response['stop_error']=str(exc)
                        response_path.write_text(json.dumps(response,ensure_ascii=False,indent=2),encoding='utf-8')
                        raise
                    response.update(stop_confirmed=True,confirmed_at=datetime.now().astimezone().isoformat())
                    response_path.write_text(json.dumps(response,ensure_ascii=False,indent=2),encoding='utf-8')
                    self._transition(MissionState.HALTED)
                    report_path=update_report()
                    return MissionResult(self.mission_id,self.state,run_dir,report_path,len(event_log.events),metrics_path)

            self._transition(MissionState.REPORTING)
            update_report()
            self._transition(MissionState.COMPLETED)
            report_path = update_report()
            return MissionResult(
                self.mission_id, self.state, run_dir, report_path, len(event_log.events), metrics_path
            )
        except Exception as exc:
            failed_during = self.state.value
            try:
                self.backend.stop()
            except Exception as stop_exc:
                self._transition(MissionState.FAILED)
                update_report()
                raise RuntimeError(f"Mission failed during {failed_during}: {exc}; stop failed: {stop_exc}") from exc
            self._transition(MissionState.CANCELLED if self.cancel_requested() else MissionState.FAILED)
            update_report()
            raise RuntimeError(f"Mission {self.state.value} during {failed_during}: {exc}") from exc
