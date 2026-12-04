from __future__ import annotations

from robotclaw.models import InspectionPoint

from .base import Detector
from .reference import ReferenceStateDetector


def build_detector(point: InspectionPoint) -> Detector | None:
    if point.detector == 'gazebo_virtual_risk':
        from .virtual_risk import VirtualRiskDetector
        return VirtualRiskDetector(point.detector_config['channel'])
    if point.detector == 'human_pose_external':
        from .external_human_pose import ExternalHumanPoseDetector
        return ExternalHumanPoseDetector(**point.detector_config)
    if point.detector == 'yolov8':
        from .yolov8 import YoloProfileDetector
        return YoloProfileDetector(**point.detector_config)
    if point.detector == 'human_pose':
        from .human_pose import HumanPoseDetector
        return HumanPoseDetector(**point.detector_config)
    if not point.detector:
        return None
    if point.detector == "gazebo_window_geometry":
        from .gazebo_window import GazeboWindowDetector
        return GazeboWindowDetector(point.expected_state or 'closed')
    if point.detector == "gazebo_lamp_geometry":
        from .gazebo_lamp import GazeboLampDetector
        return GazeboLampDetector(point.expected_state or 'off')
    if point.detector == "reference_state":
        config = dict(point.detector_config)
        return ReferenceStateDetector(
            expected_state=point.expected_state,
            references=config["references"],
            min_similarity=config.get("min_similarity", 0.55),
            min_margin=config.get("min_margin", 0.025),
        )
    raise ValueError(f"Unsupported detector {point.detector!r} for {point.point_id}")
