"""Pose evidence for calibrated, stationary observation views."""

import json
import math
from pathlib import Path

import cv2
import numpy as np

from perception.pose_tracking import FallTracker, iou, posture17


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

    def support(self, points, width, height, confidence):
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
    def __init__(self, confidence):
        self.confidence = confidence
        self.tracker = FallTracker(confidence)
        self.view = None
        self.bed_observation = None

    def update(self, people, width, height, now, view, *, moving=False):
        if view is not self.view:
            self.bed_observation = None
            self.view = view
            self.tracker = FallTracker(self.confidence)
        # Do not associate transitions through multiple people, occlusion,
        # or unresolved support. Reuse the rapid-drop and persistence rules.
        if len(people) != 1:
            self.bed_observation = None
            self.tracker = FallTracker(self.confidence)
            for person in people:
                person["fall"] = "horizontal_review" if posture == "horizontal_candidate" else "unclear"
            return False
        person = people[0]
        points = person.get("keypoints", ())
        posture = posture17(points, self.confidence)
        support = (view.support(points, width, height, self.confidence)
                   if view and posture == "horizontal_candidate" else None)
        if posture != "upright_candidate" and support != "floor":
            self.tracker = FallTracker(self.confidence)
            prior = self.bed_observation
            if support == "bed":
                self.bed_observation = (now, person["box"])
                if prior and 0 < now - prior[0] <= .8 and iou(prior[1], person["box"]) >= .3:
                    person["fall"] = "bed_rest"
                    return False
            else:
                self.bed_observation = None
            person["fall"] = "horizontal_review" if posture == "horizontal_candidate" else "unclear"
            return False
        self.bed_observation = None
        if moving and posture == "upright_candidate":
            # An unverified camera displacement must never become a rapid drop.
            self.tracker = FallTracker(self.confidence)
            person["fall"] = "upright"
            return False
        if posture == "upright_candidate" and any(track.alert for track in self.tracker.tracks):
            self.tracker = FallTracker(self.confidence)
        self.tracker.update(people, height, now)
        if posture == "upright_candidate":
            person["fall"] = "upright"
        return person["fall"] in {"fall_candidate", "lying_candidate"}
