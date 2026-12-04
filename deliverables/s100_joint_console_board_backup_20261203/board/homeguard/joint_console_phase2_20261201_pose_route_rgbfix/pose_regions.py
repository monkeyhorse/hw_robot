"""Reference image registration for moving pose observations."""

import base64
from copy import copy
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import cv2
import numpy as np

from pose_observation import ObservationView


VIEWS = Path.home() / ".config/homeguard/pose_views"
FEATURE_SIZE = (640, 480)
MAX_VIEWS = 16


def save_reference(image, map_id, pose, regions, directory=VIEWS):
    height, width = image.shape[:2]
    config = dict(map_id=map_id, pose=pose, aspect=width / height, **regions)
    view = ObservationView(config)
    if any(len(polygon) > 24 or not cv2.isContourConvex(polygon) for polygon in view.regions.values()):
        raise ValueError("请顺序点选区域外边缘，使用凸多边形。")
    overlap, _ = cv2.intersectConvexConvex(view.regions["bed"], view.regions["floor"])
    if overlap > .0001:
        raise ValueError("请让床面与地板之间留有空白，两个区域不能重叠。")
    # Keep image and polygon coordinates together in one atomic write.
    ok, encoded = cv2.imencode(".jpg", image)
    if not ok:
        raise ValueError("参考图编码失败")
    config["image"] = base64.b64encode(encoded).decode("ascii")
    reference = Reference(config)
    directory.mkdir(parents=True, exist_ok=True)
    if sum(1 for _ in directory.glob("*.json")) >= MAX_VIEWS:
        raise ValueError(f"参考图已达 {MAX_VIEWS} 张，请先移除不用的标定")
    with NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8") as file:
        temp = Path(file.name)
        try:
            json.dump(config, file, allow_nan=False)
            file.close()
            target = directory / f"{uuid4().hex}.json"
            temp.replace(target)
            return target, reference.feature_counts
        finally:
            temp.unlink(missing_ok=True)


class Reference:
    def __init__(self, config):
        self.view = ObservationView(config)
        self.projected = copy(self.view)
        self.projected.regions = {}
        data = np.frombuffer(base64.b64decode(config["image"], validate=True), dtype=np.uint8)
        image = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
        if image is None or abs(image.shape[1] / image.shape[0] / self.view.aspect - 1) > .01:
            raise ValueError("参考图与区域标定不匹配")
        gray = cv2.resize(image, FEATURE_SIZE, interpolation=cv2.INTER_AREA)
        orb = cv2.ORB_create(nfeatures=650)
        self.features = {}
        for name, polygon in self.view.regions.items():
            contour = (polygon * FEATURE_SIZE).astype(np.int32)
            mask = np.zeros(gray.shape, dtype=np.uint8)
            cv2.fillPoly(mask, [contour], 255)
            self.features[name] = orb.detectAndCompute(gray, mask)
        self.feature_counts = {name: len(points) for name, (points, _) in self.features.items()}


class RegionRegistration:
    def __init__(self, directory=VIEWS):
        self.references = []
        self.previous = None
        self.orb = cv2.ORB_create(nfeatures=1000)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        for path in sorted(Path(directory).glob("*.json"))[:MAX_VIEWS]:
            try:
                self.references.append(Reference(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError, TypeError, cv2.error) as exc:
                print(f"Pose reference {path.name}: {exc}", flush=True)

    def stationary(self, map_id, pose, aspect):
        return next((ref.view for ref in self.references if ref.view.matches(map_id, pose, aspect)), None)

    def moving(self, frame, map_id, pose, people):
        height, width = frame.shape[:2]
        if pose is None:
            return None
        x, y, yaw = pose
        eligible = [ref for ref in self.references if ref.view.map_id == map_id
                    and abs(width / height / ref.view.aspect - 1) <= .01
                    and math.hypot(x - ref.view.pose[0], y - ref.view.pose[1]) <= 1.7
                    and abs(math.remainder(yaw - ref.view.pose[2], math.tau)) <= .65]
        if not eligible:
            return None
        if self.previous in eligible:
            eligible.remove(self.previous)
            eligible.insert(0, self.previous)
        gray = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), FEATURE_SIZE,
                          interpolation=cv2.INTER_AREA)
        mask = np.full(gray.shape, 255, dtype=np.uint8)
        for person in people:
            x1, y1, x2, y2 = person["box"]
            a = (int(x1 * FEATURE_SIZE[0] / width), int(y1 * FEATURE_SIZE[1] / height))
            b = (int(x2 * FEATURE_SIZE[0] / width), int(y2 * FEATURE_SIZE[1] / height))
            cv2.rectangle(mask, a, b, 0, cv2.FILLED)
        keypoints, descriptors = self.orb.detectAndCompute(gray, mask)
        if descriptors is None or len(descriptors) < 2:
            return None
        for reference in eligible:
            regions = {}
            for name, (points, features) in reference.features.items():
                projected = self.project(reference.view.regions[name], points, features,
                                         keypoints, descriptors)
                if projected is None:
                    break
                regions[name] = projected
            if len(regions) == 2:
                reference.projected.regions = regions
                self.previous = reference
                return reference.projected
        return None

    def project(self, polygon, reference, features, current, descriptors):
        if features is None or len(features) < 12:
            return None
        matches = self.matcher.knnMatch(features, descriptors, k=2)
        good = {}
        for pair in matches:
            if len(pair) == 2 and pair[0].distance < .75 * pair[1].distance:
                match = pair[0]
                if match.trainIdx not in good or match.distance < good[match.trainIdx].distance:
                    good[match.trainIdx] = match
        if len(good) < 12:
            return None
        source = np.float32([reference[m.queryIdx].pt for m in good.values()])
        target = np.float32([current[m.trainIdx].pt for m in good.values()])
        matrix, mask = cv2.findHomography(source, target, cv2.RANSAC, 3.)
        if matrix is None or mask is None:
            return None
        inliers = mask.ravel().astype(bool)
        if np.count_nonzero(inliers) < 12 or inliers.mean() < .65:
            return None
        scale = np.float32(FEATURE_SIZE)
        pixels = polygon * scale
        area = cv2.contourArea(pixels)
        if cv2.contourArea(cv2.convexHull(source[inliers])) < .12 * area:
            return None
        result = cv2.perspectiveTransform(pixels[None], matrix)[0]
        area_ratio = cv2.contourArea(result) / area
        if (not np.isfinite(result).all() or (result < 0).any() or (result > scale).any()
                or not .4 <= area_ratio <= 2.5
                or cv2.contourArea(pixels, oriented=True) * cv2.contourArea(result, oriented=True) <= 0):
            return None
        return result / scale
