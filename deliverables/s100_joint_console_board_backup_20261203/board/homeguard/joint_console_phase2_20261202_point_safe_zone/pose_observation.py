"""Pose evidence for calibrated, stationary observation views."""

import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import cv2
import numpy as np

from perception.pose_tracking import FallTracker, iou, posture17


POSE_SETTINGS_FILE = Path.home() / ".config/homeguard/pose_settings.json"
DEFAULT_POSE_PERSISTENCE = 3.0
MIN_POSE_PERSISTENCE = 1.0
MAX_POSE_PERSISTENCE = 15.0


def validate_pose_persistence(seconds):
    if (type(seconds) not in (int, float)
            or not MIN_POSE_PERSISTENCE <= seconds <= MAX_POSE_PERSISTENCE):
        raise ValueError(f"持续横躺时长须在 {MIN_POSE_PERSISTENCE:g}–{MAX_POSE_PERSISTENCE:g} 秒之间")
    return float(seconds)


def load_pose_persistence():
    try:
        settings = json.loads(POSE_SETTINGS_FILE.read_text(encoding="utf-8"))
        return validate_pose_persistence(settings["persistence_seconds"])
    except FileNotFoundError:
        return DEFAULT_POSE_PERSISTENCE
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Pose persistence setting unavailable: {exc}", flush=True)
        return DEFAULT_POSE_PERSISTENCE


def save_pose_persistence(seconds):
    seconds = validate_pose_persistence(seconds)
    target = POSE_SETTINGS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, mode="w", encoding="utf-8", delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump({"persistence_seconds": seconds}, handle)
            handle.close()
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)


class ObservationView:
    def __init__(self, config):
        self.map_id = config["map_id"]
        self.pose = tuple(map(float, config["pose"]))
        self.aspect = float(config["aspect"])
        if (not self.map_id or len(self.pose) != 3 or not all(map(math.isfinite, self.pose))
                or not math.isfinite(self.aspect) or self.aspect <= 0):
            raise ValueError("Invalid observation view")
        self.regions = {}
        for name in ("bed", "floor"):
            polygon = np.asarray(config[name], dtype=np.float32)
            if (polygon.ndim != 2 or polygon.shape[1] != 2 or len(polygon) < 3
                    or not np.isfinite(polygon).all() or (polygon < 0).any()
                    or (polygon > 1).any() or cv2.contourArea(polygon) < .001):
                raise ValueError(f"Invalid {name} region")
            self.regions[name] = polygon

    def matches(self, map_id, pose, aspect):
        if map_id != self.map_id or pose is None or abs(aspect / self.aspect - 1) > .01:
            return False
        x, y, yaw = pose
        return (math.hypot(x - self.pose[0], y - self.pose[1]) <= .05
                and abs(math.remainder(yaw - self.pose[2], math.tau)) <= .06)

    def support(self, points, width, height, confidence, *, box=None):
        # Require torso and at least one visible knee or ankle. Mixed support
        # and points near a polygon edge remain unresolved.
        indices = [5, 6, 11, 12] + [i for i in (13, 14, 15, 16)
                                   if points[i][2] >= confidence]
        if len(indices) == 4:
            return None
        for name, polygon in self.regions.items():
            other = self.regions["floor" if name == "bed" else "bed"]
            locations = [(float(points[i][0] / width), float(points[i][1] / height))
                         for i in indices]
            if all(cv2.pointPolygonTest(polygon, pt, True) > .015
                   and cv2.pointPolygonTest(other, pt, True) < -.015 for pt in locations):
                return name
        return None


class PointSafetyZone:
    """An exemption drawn on an RGB frame at a specific stopped pose."""

    def __init__(self, data):
        if not isinstance(data, dict):
            raise ValueError("姿态安全区格式无效")
        self.map_id = data.get("map_id")
        pose = data.get("pose")
        size = data.get("size")
        if (not isinstance(self.map_id, str) or not self.map_id
                or not isinstance(pose, (list, tuple)) or len(pose) != 3
                or not all(type(v) in (int, float) and math.isfinite(v) for v in pose)
                or not isinstance(size, (list, tuple)) or len(size) != 2
                or not all(type(v) is int and v > 0 for v in size)):
            raise ValueError("姿态安全区缺少有效的拍摄位姿或画面尺寸")
        self.pose = tuple(pose)
        self.size = tuple(size)
        polygon = np.asarray(data.get("polygon"), dtype=np.float32)
        if (polygon.ndim != 2 or polygon.shape[1] != 2 or not 3 <= len(polygon) <= 24
                or not np.isfinite(polygon).all() or (polygon < 0).any() or (polygon > 1).any()
                or not cv2.isContourConvex(polygon) or cv2.contourArea(polygon) < .001):
            raise ValueError("请沿安全区边缘顺序点选至少三个角点，形成一个凸多边形")
        self.regions = {"safe": polygon}

    def as_dict(self):
        return dict(map_id=self.map_id, pose=list(self.pose), size=list(self.size),
                    polygon=self.regions["safe"].tolist())

    def matches(self, map_id, pose, size):
        if pose is None or map_id != self.map_id or tuple(size) != self.size:
            return False
        x, y, yaw = pose
        return (math.hypot(x - self.pose[0], y - self.pose[1]) <= .05
                and abs(math.remainder(yaw - self.pose[2], math.tau)) <= .06)

    def support(self, points, width, height, confidence, *, box=None):
        x1, y1, x2, y2 = box
        if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
            return None
        shape = np.float32([(x1/width, y1/height), (x2/width, y1/height),
                            (x2/width, y2/height), (x1/width, y2/height)])
        polygon = self.regions["safe"]
        visible = [i for i, (_, _, score) in enumerate(points) if score >= confidence]
        inside = all(cv2.pointPolygonTest(polygon, tuple(map(float, corner)), False) >= 0 for corner in shape)
        if inside:
            for i in visible:
                x, y, _ = points[i]
                if cv2.pointPolygonTest(polygon, (float(x/width), float(y/height)), False) < 0:
                    return "boundary"
            # A box cut by the image border or with no visible lower body
            # cannot confirm that the whole person is in the exempt area.
            if 0 < x1 and x2 < width and 0 < y1 and y2 < height and any(i >= 13 for i in visible):
                return "safe"
            return None
        overlap, _ = cv2.intersectConvexConvex(shape, polygon)
        return "boundary" if overlap > 0 else "outside"


def load_view():
    path = Path.home() / ".config/homeguard/pose_view.json"
    try:
        return ObservationView(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Pose calibration unavailable: {exc}", flush=True)
        return None


class ObservationPoseTracker:
    MIN_HORIZONTAL_FRAMES = 4
    MAX_OBSERVATION_GAP = .8

    def __init__(self, confidence, *, persistence_seconds=DEFAULT_POSE_PERSISTENCE):
        self.confidence = confidence
        self.persistence_seconds = validate_pose_persistence(persistence_seconds)
        self.reset()

    def reset(self):
        self.rapid_tracker = FallTracker(self.confidence)
        self.view = None
        self.bed_observation = None
        self.horizontal_observation = None

    def update(self, people, width, height, now, view, *, moving=False):
        if view is not self.view:
            self.bed_observation = None
            self.view = view
            self.rapid_tracker = FallTracker(self.confidence)

        if len(people) != 1:
            self.bed_observation = None
            self.horizontal_observation = None
            self.rapid_tracker = FallTracker(self.confidence)
            for person in people:
                posture = posture17(person.get("keypoints", ()), self.confidence)
                person["fall"] = "horizontal_review" if posture == "horizontal_candidate" else "unclear"
            return False

        person = people[0]
        points = person.get("keypoints", ())
        posture = posture17(points, self.confidence)
        support = (view.support(points, width, height, self.confidence, box=person["box"])
                   if view and posture == "horizontal_candidate" else None)
        person["pose_support"] = support or "unconfirmed"

        rapid_drop = False
        alertable_area = support in ("floor", "outside", "boundary")
        if not moving and view and (posture == "upright_candidate" or alertable_area):
            if posture == "upright_candidate" and any(track.alert for track in self.rapid_tracker.tracks):
                self.rapid_tracker = FallTracker(self.confidence)
            self.rapid_tracker.update(people, height, now)
            rapid_drop = alertable_area and person["fall"] == "fall_candidate"
        else:
            self.rapid_tracker = FallTracker(self.confidence)

        if support in ("bed", "safe"):
            self.horizontal_observation = None
            prior = self.bed_observation
            self.bed_observation = (now, person["box"])
            continuous = (prior and 0 < now - prior[0] <= self.MAX_OBSERVATION_GAP
                          and iou(prior[1], person["box"]) >= .3)
            confirmed = "safe_rest" if support == "safe" else "bed_rest"
            person["fall"] = confirmed if continuous else "horizontal_review"
            return False

        self.bed_observation = None
        if posture != "horizontal_candidate":
            self.horizontal_observation = None
            person["fall"] = "upright" if posture == "upright_candidate" else "unclear"
            return False

        box = person["box"]
        first, frames = now, 1
        if self.horizontal_observation is not None:
            previous_first, previous_time, previous_box, previous_frames = self.horizontal_observation
            if 0 < now - previous_time <= self.MAX_OBSERVATION_GAP and iou(previous_box, box) >= .3:
                first, frames = previous_first, previous_frames + 1
        self.horizontal_observation = (first, now, box, frames)
        sustained = frames >= self.MIN_HORIZONTAL_FRAMES and now - first >= self.persistence_seconds
        if rapid_drop or sustained:
            person["fall"] = "fall_candidate"
            person["fall_trigger"] = "rapid_drop" if rapid_drop else "persistent_horizontal"
            return True

        person["fall"] = "horizontal" if alertable_area else "horizontal_review"
        return False
