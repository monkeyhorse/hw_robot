
"""Observe faces on fresh RGB frames without blocking the navigation executor."""

from collections import Counter
from dataclasses import dataclass
from queue import Empty, Full, Queue, SimpleQueue
from threading import Thread
from time import monotonic

import cv2

from perception.pose_tracking import iou
from rgb_stream import RESOLUTIONS, format_rgb

from .inspection_vision import decide


ROUTE_FACE_RESOLUTION = "1280x960"
ROUTE_FACE_PROFILE = RESOLUTIONS[ROUTE_FACE_RESOLUTION]


@dataclass
class Sample:
    stamp_ns: int
    image: object
    response: dict


def same_registered_face(before, after, elapsed):
    if (before.get("identity") != "registered" or after.get("identity") != "registered"
            or not before.get("name") or before["name"] != after.get("name") or elapsed > .8):
        return False
    x1, y1, x2, y2 = before["box"]
    u1, v1, u2, v2 = after["box"]
    width, height = x2 - x1, y2 - y1
    next_width, next_height = u2 - u1, v2 - v1
    if min(width, height, next_width, next_height) <= 0:
        return False
    # A turn can shift a face horizontally across several face widths.
    # Limit displacement, height change and elapsed time even when IDs agree.
    dy = abs((y1 + y2) - (v1 + v2)) / 2
    dx = abs((x1 + x2) - (u1 + u2)) / 2
    return (.5 <= next_height / height <= 2 and .5 <= next_width / width <= 2
            and dx <= min(.32, .04 + .60 * elapsed)
            and dy <= max(.045, .70 * max(height, next_height)))


def link_identity(people, faces):
    """Associate identity only when a same-frame face fits exactly one head."""
    for face in faces:
        if face.get("identity") != "registered" or not face.get("name"):
            continue
        x1, y1, x2, y2 = face["box"]
        nearby = []
        for person in people:
            bx1, by1, bx2, by2 = person["box"]
            head = person.get("keypoints", ())[:5]
            if not (bx1 <= (x1 + x2) / 2 <= bx2 and by1 <= (y1 + y2) / 2 <= by2):
                continue
            if any(score >= .5 and x1 <= x <= x2 and y1 <= y <= y2 for x, y, score in head):
                nearby.append(person)
        if len(nearby) == 1:
            person = nearby[0]
            if "linked_name" in person:
                person["linked_name"] = None
            else:
                person["linked_name"] = face["name"]


class MovingFaces:
    def __init__(self, detector, bridge, profile=ROUTE_FACE_PROFILE, *, preview=None, pose_detector=None, map_id=None):
        self.detector = detector
        self.pose_detector = pose_detector
        self.map_id = map_id
        self.last_face_stamp = None
        self.pose_results = SimpleQueue()
        self.last_pose_state = None
        self.queue_stats = Counter()
        self.face_stats = Counter(face_frames=0, registered_frames=0)
        self.pose_stats = Counter(person_frames=0, region_frames=0, missing_pose_frames=0,
                                  missing_map_frames=0)
        self.pose_last_stamp = None
        self.pose_processed = 0
        self.pose_error = None
        self.bridge = bridge
        self.profile = profile
        self.preview = preview
        self.frames = Queue(maxsize=1)
        self.results = SimpleQueue()
        self.last_stamp_ns = None
        self.processed = 0
        self.error = None
        self.samples = []
        self.best_group = None
        self.emitted = False
        self.interrupted = False
        self.worker = Thread(target=self._run, name="homeguard-moving-faces")

    def start(self):
        self.worker.start()

    def _replace_pending(self, item):
        try:
            self.frames.put_nowait(item)
        except Full:
            try:
                self.frames.get_nowait()
                self.queue_stats["dropped_at_finish" if item is None else "queue_replaced"] += 1
            except Empty:
                pass
            self.frames.put_nowait(item)

    def offer(self, image, stamp_ns, pose=None):
        if self.last_stamp_ns is not None and stamp_ns - self.last_stamp_ns < (160_000_000 if self.pose_detector else 250_000_000):
            self.queue_stats["throttled"] += 1
            return
        self.last_stamp_ns = stamp_ns
        self._replace_pending((image, stamp_ns, monotonic(), pose))

    def finish(self):
        self._replace_pending(None)
        self.worker.join()

    def _run(self):
        try:
            while (pending := self.frames.get()) is not None:
                message, stamp, received, pose = pending
                if monotonic() - received > .45:
                    self.queue_stats["stale"] += 1
                    continue
                pixels = format_rgb(self.bridge.imgmsg_to_cv2(message, "bgr8"), self.profile)
                if pixels is None:
                    self.queue_stats["profile_mismatch"] += 1
                    continue
                combined = {"detections": [], "total_ms": 0}
                pose_response = self._infer_pose(pixels, stamp, pose)
                if pose_response is not None:
                    combined.update(pose_response)
                    combined["detections"] = list(pose_response["detections"])
                face_response = None
                if (self.detector is not None and self.error is None
                        and (self.last_face_stamp is None or stamp - self.last_face_stamp >= 250_000_000)):
                    self.last_face_stamp = stamp
                    self.detector.model.cache.clear()
                    response = self.detector.infer(pixels)
                    if response.get("error"):
                        self.error = response["error"]
                    else:
                        self.processed += 1
                        faces = [item for item in response["detections"] if item["label"] == "face"]
                        self.face_stats["face_frames"] += bool(faces)
                        self.face_stats["registered_frames"] += any(face.get("identity") == "registered" for face in faces)
                        for face in faces:
                            self.face_stats["identity_" + face.get("identity", "unknown")] += 1
                        self._observe(Sample(stamp, pixels, response))
                        face_response = response
                        combined["detections"].extend(response["detections"])
                        combined["total_ms"] += response["total_ms"]
                        if pose_response is None:
                            combined.update(response)
                if pose_response is not None:
                    self._record_pose(pixels, stamp, pose_response, face_response)
                if self.preview is not None:
                    self.preview(pixels, combined)
        except Exception as exc:
            if self.detector is not None:
                self.error = str(exc)
            if self.pose_detector is not None:
                self.pose_error = str(exc)
        finally:
            self._close_encounter()

    def _infer_pose(self, pixels, stamp, pose):
        if self.pose_detector is None or self.pose_error:
            return None
        image = cv2.resize(pixels, (640, 480), interpolation=cv2.INTER_AREA) if self.profile[0] > 640 else pixels
        response = self.pose_detector.infer(image, pose_context=(self.map_id, pose),
                                            observation_time=stamp / 1e9, moving=True)
        if response.get("error"):
            self.pose_error = response["error"]
            return None
        self.pose_processed += 1
        self.pose_stats["person_frames"] += any(item["label"] == "person" for item in response["detections"])
        self.pose_stats["region_frames"] += bool(response.get("pose_view_calibrated"))
        self.pose_stats["missing_pose_frames"] += pose is None
        self.pose_stats["missing_map_frames"] += self.map_id is None
        if self.pose_last_stamp is not None:
            gap_ms = round((stamp - self.pose_last_stamp) / 1e6)
            self.pose_stats["max_gap_ms"] = max(gap_ms, self.pose_stats["max_gap_ms"])
        self.pose_last_stamp = stamp
        return response

    def diagnostics(self, kind):
        return dict(self.face_stats if kind == "face" else self.pose_stats)

    def _record_pose(self, pixels, stamp, response, face_response):
        if face_response is not None:
            link_identity(response["detections"], face_response["detections"])
        states = {item.get("fall") for item in response["detections"]}
        state = next((label for label in ("fall_candidate", "lying_candidate", "horizontal_review",
                                         "bed_rest", "horizontal") if label in states), None)
        # The persistence window is evaluated on every pose sample; store an
        # evidence image only when the observed state changes.
        if state and state != self.last_pose_state:
            verdict = decide("pose", [response])
            self.pose_results.put((Sample(stamp, pixels, response), verdict, 1))
        self.last_pose_state = state

    def pose_observations(self):
        while True:
            try:
                yield self.pose_results.get_nowait()
            except Empty:
                return

    def _close_encounter(self):
        if self.best_group is not None and not self.emitted:
            _, group = self.best_group
            verdict = decide("face", [group.response], associated_track=True)
            self.results.put((group, verdict, 1))
        elif self.samples and not self.emitted:
            verdict = decide("face", [sample.response for sample in self.samples], associated_track=True)
            self.results.put((self.samples[verdict.sample], verdict, len(self.samples)))
        self.best_group = None
        self.samples.clear()
        self.emitted = False
        self.interrupted = False

    def _observe(self, sample):
        faces = sample.response["detections"]
        linked_registration = False
        if self.samples:
            previous = self.samples[-1]
            last_faces = previous.response["detections"]
            elapsed = (sample.stamp_ns - previous.stamp_ns) / 1e9
            if elapsed > .85:
                self._close_encounter()
            elif len(last_faces) == len(faces) == 1:
                before, after = last_faces[0], faces[0]
                linked_registration = same_registered_face(before, after, elapsed)
                changed_name = ("name" in before and "name" in after and before["name"] != after["name"])
                if changed_name or (iou(before["box"], after["box"]) < .3 and not linked_registration):
                    self._close_encounter()
        if not faces:
            self.interrupted = True
            return
        if self.interrupted and not linked_registration:
            self.samples.clear()
        self.interrupted = False
        if len(faces) > 1:
            compared = sum(face.get("identity") in ("registered", "unmatched") for face in faces)
            rank = (compared, sum(face.get("identity") == "registered" for face in faces), sample.stamp_ns)
            if self.best_group is None or rank > self.best_group[0]:
                self.best_group = (rank, sample)
        self.samples.append(sample)
        self.samples = self.samples[-5:]
        if self.emitted:
            return
        verdict = decide("face", [sample.response], single_face_frame=True)
        if verdict.status == "NORMAL":
            self.results.put((sample, verdict, 1))
            self.emitted = True

    def observations(self):
        while True:
            try:
                yield self.results.get_nowait()
            except Empty:
                break

