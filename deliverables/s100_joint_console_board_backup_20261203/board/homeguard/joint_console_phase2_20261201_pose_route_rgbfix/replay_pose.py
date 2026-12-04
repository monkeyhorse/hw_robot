"""Replay deterministic pose evidence or recorded URFD clips."""
import argparse
from collections import Counter
import json
from pathlib import Path

import cv2
import numpy as np

from homeguard_phase1.inspection_vision import decide
from pose_observation import ObservationPoseTracker, ObservationView


def rectangle(x1, y1, x2, y2):
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


def person(mode, offset=0):
    points = [[0., 0., 0.] for _ in range(17)]
    upright = mode == "upright"
    positions = ([(260, 130), (300, 130), (260, 250), (300, 250), (280, 300)]
                 if upright else [(160, 360), (190, 358), (260, 363), (290, 365), (350, 365)])
    for index, (x, y) in zip((5, 6, 11, 12, 13), positions):
        points[index] = [x, y - offset, .1 if mode == "occluded" else .95]
    box = [245, 78, 328, 400] if upright else [120, 326-offset, 414, 408-offset]
    return {"label": "person", "box": box, "keypoints": points}


def synthetic():
    pose = (0, 0, 0)
    view = ObservationView({"map_id": "test", "pose": pose, "aspect": 4/3,
                            "bed": rectangle(.16, .28, .63, .54),
                            "floor": rectangle(.13, .66, .79, .96)})
    overlap = ObservationView({"map_id": "test", "pose": pose, "aspect": 4/3,
                              "bed": rectangle(.13, .66, .79, .96),
                              "floor": rectangle(.13, .66, .79, .96)})
    cases = [
        ("bed", "bed_rest", [("horizontal", 160)] * 5, view),
        ("floor", "floor_lying", [("horizontal", 0)] * 9, view),
        ("fall", "fall", [("upright", 0)] * 2 + [("horizontal", 0)] * 5, view),
        ("occlusion", "INDETERMINATE", [("occluded", 0)] * 8, view),
        ("bed_edge", "INDETERMINATE", [("horizontal", 101)] * 8, view),
        ("overlap", "INDETERMINATE", [("horizontal", 0)] * 8, overlap),
        ("position_changed", "INDETERMINATE", [("horizontal", 0)] * 8,
         view if view.matches("test", (.09, 0, 0), 4/3) else None),
        ("no_detection", "INDETERMINATE", [(None, 0)] * 8, view),
        ("no_calibration", "INDETERMINATE", [("horizontal", 0)] * 8, None),
        ("upright", "upright", [("upright", 0)] * 3, None),
    ]
    rows = []
    for name, expected, steps, calibration in cases:
        tracker = ObservationPoseTracker(.5)
        responses = []
        for i, (mode, offset) in enumerate(steps):
            detections = [person(mode, offset)] if mode else []
            alert = tracker.update(detections, 640, 480, i * .4, calibration)
            assert alert == any(p["fall"] in {"lying_candidate", "fall_candidate"} for p in detections)
            responses.append(dict(detections=detections, pose_view_calibrated=calibration is not None))
        verdict = decide("pose", responses)
        observed = verdict.status if verdict.status == "INDETERMINATE" else verdict.state
        rows.append(dict(case=name, expected=expected, observed=observed))
    metrics = {}
    classes = sorted({row[k] for row in rows for k in ("expected", "observed")})
    for label in classes:
        metrics[label] = dict(hits=sum(r["expected"] == r["observed"] == label for r in rows),
                              false_positives=sum(r["observed"] == label != r["expected"] for r in rows),
                              misses=sum(r["expected"] == label != r["observed"] for r in rows))
    print(json.dumps(dict(sequence_cases=rows, metrics=metrics), indent=2))
    return all(r["expected"] == r["observed"] for r in rows)


def replay(paths):
    from vision_modes import VisionModes

    for path in paths:
        detector = VisionModes(None, None)
        # Public clips have no surveyed support regions for the installed view.
        detector.pose_view = None
        detector.select("pose")
        capture = cv2.VideoCapture(str(path))
        fps = capture.get(cv2.CAP_PROP_FPS)
        if fps <= 0:
            raise RuntimeError(f"Cannot read {path}")
        responses = []
        latencies = []
        raw_states = Counter()
        try:
            index = 0
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                # Inject recorded frame time into the policy without camera or ROS.
                response = detector.infer(frame, observation_time=index / fps)
                index += 1
                if response.get('error'):
                    raise RuntimeError(response['error'])
                responses.append(response)
                latencies.append(response["total_ms"])
                raw_states.update(item["fall"] for item in response["detections"])
            if not responses:
                raise RuntimeError(f"No frames in {path}")
            verdict = decide("pose", responses)
            print(json.dumps(dict(clip=path.parent.name, frames=index, fps=fps,
                                  person_frames=sum(bool(r["detections"]) for r in responses),
                                  states=raw_states, result=verdict.state or verdict.status,
                                  ms_p50=float(np.median(latencies)),
                                  ms_p95=float(np.percentile(latencies, 95)),
                                  ms_max=float(max(latencies)))))
        finally:
            capture.release()
            detector.model.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", nargs="*", type=Path)
    args = parser.parse_args()
    if args.clips:
        replay(args.clips)
    else:
        raise SystemExit(0 if synthetic() else 1)
