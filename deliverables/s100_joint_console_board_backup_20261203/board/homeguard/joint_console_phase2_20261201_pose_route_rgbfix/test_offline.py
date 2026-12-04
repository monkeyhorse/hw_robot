
"""Offline regressions for the staged Phase 2 overlay."""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

import stage_release

import homeguard_phase1

if baseline := os.environ.get("HOMEGUARD_TEST_PHASE2_BASE"):
    homeguard_phase1.__path__.append(str(Path(baseline) / "homeguard_phase1"))
from homeguard_phase1.face_gallery import Gallery
from homeguard_phase1.inspection_points import detector_selection, new_check, validate_checks
from homeguard_phase1.inspection_vision import decide
from homeguard_phase1.moving_faces import MovingFaces, Sample, link_identity
from pose_regions import RegionRegistration, save_reference


def frame(*detections, **extra):
    return {"detections": list(detections), "total_ms": 12.0, **extra}


def hit(label, **metadata):
    return {"label": label, "box": [.1, .2, .4, .6], "confidence": .9, **metadata}


class PointChecks(unittest.TestCase):
    def test_new_and_existing_model_routes(self):
        checks = [new_check(kind) for kind in ("door", "window", "light", "fire_smoke", "pose", "face")]
        self.assertEqual(validate_checks(checks), checks)
        self.assertEqual([detector_selection(check) for check in checks],
                         [("door", "door"), ("window", "window"), ("light", None),
                          ("fire_smoke", None), ("pose", None), ("face", None)])
        self.assertEqual(checks[-1]["resolution"], "1280x960")
        self.assertEqual(checks[-1]["confidence"], 90)
        with self.assertRaises(ValueError):
            validate_checks([dict(checks[-1], model="person_pose")])


class ObservationRules(unittest.TestCase):
    def test_fire_or_smoke_requires_repetition_in_distinct_frames(self):
        fire = frame(hit("fire"), hit("fire"))
        smoke = frame(hit("smoke"))
        self.assertEqual(decide("fire_smoke", [fire, smoke, frame()]).status, "INDETERMINATE")
        self.assertEqual(decide("fire_smoke", [fire, frame(), fire]).state, "fire")
        self.assertEqual(decide("fire_smoke", [smoke, frame(), smoke]).state, "smoke")
        negative = decide("fire_smoke", [frame()] * 3)
        self.assertEqual((negative.status, negative.state), ("INDETERMINATE", "clear"))

    def test_pose_distinguishes_lying_from_fall_and_no_person(self):
        self.assertEqual(decide("pose", [frame()]).status, "INDETERMINATE")
        self.assertEqual(decide("pose", [frame(hit("person", fall="lying_candidate"))]).state, "lying")
        self.assertEqual(decide("pose", [frame(hit("person", fall="fall_candidate"))]).status, "ABNORMAL")
        self.assertEqual(decide("pose", [frame(hit("person", fall="upright"))] * 2).state, "upright")

    def test_face_matches_only_after_same_face_consensus(self):
        member = hit("face", identity="registered", name="member-1")
        other = hit("face", identity="registered", name="member-2")
        stranger = hit("face", identity="unmatched")
        self.assertEqual(decide("face", [frame(member)] * 3).status, "NORMAL")
        self.assertEqual(decide("face", [frame(member), frame(other), frame(member)]).status, "INDETERMINATE")
        self.assertEqual(decide("face", [frame(member, other)] * 3).status, "INDETERMINATE")
        self.assertEqual(decide("face", [frame(member), frame(member), frame()]).status, "INDETERMINATE")
        no_match = decide("face", [frame(stranger)] * 3)
        self.assertEqual((no_match.status, no_match.state), ("INDETERMINATE", "unmatched"))
        self.assertEqual(decide("face", [frame(registered_members=0)]).reason, "登记库为空")


class MovingFaceRules(unittest.TestCase):
    def test_single_encounter_reports_one_confirmed_match(self):
        observer = MovingFaces(None, None)
        member = hit("face", identity="registered", name="member")
        for index in range(6):
            observer._observe(Sample(index * 300_000_000, None, frame(member)))
        observer._close_encounter()
        results = list(observer.observations())
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][1].status, "NORMAL")
        self.assertEqual(results[0][0].stamp_ns, 0)
        self.assertEqual(results[0][2], 1)

    def test_missed_frame_breaks_unmatched_votes_and_gap_starts_another_encounter(self):
        observer = MovingFaces(None, None)
        member = hit("face", identity="unmatched")
        for index, response in enumerate((frame(member), frame(member), frame(), frame(member), frame(member))):
            observer._observe(Sample(index * 300_000_000, None, response))
        self.assertEqual(list(observer.observations()), [])
        observer._observe(Sample(2_200_000_000, None, frame(member)))
        result, = list(observer.observations())
        self.assertEqual(result[1].status, "INDETERMINATE")
        self.assertEqual(result[2], 2)

    def test_consistent_registered_track_can_move_past_its_previous_box(self):
        observer = MovingFaces(None, None)
        for stamp, x in ((0, .10), (300_000_000, .20), (900_000_000, .34)):
            if stamp == 900_000_000:
                observer._observe(Sample(600_000_000, None, frame()))
            member = dict(hit("face", identity="registered", name="member"), box=[x, .3, x+.06, .39])
            observer._observe(Sample(stamp, None, frame(member)))
        result, = list(observer.observations())
        self.assertEqual(result[1].status, "NORMAL")
        self.assertEqual(result[2], 1)

    def test_different_members_are_not_joined_under_displacement(self):
        observer = MovingFaces(None, None)
        for index, name in enumerate(("a", "a", "b")):
            x = .10 + .095 * index
            member = dict(hit("face", identity="registered", name=name), box=[x,.3,x+.06,.39])
            observer._observe(Sample(index*300_000_000, None, frame(member)))
        results = list(observer.observations())
        self.assertEqual([sample.response["detections"][0]["name"] for sample, _, _ in results], ["a", "b"])
        self.assertTrue(all(verdict.status == "NORMAL" and count == 1 for _, verdict, count in results))

    def test_multiface_observation_keeps_each_model_result(self):
        observer = MovingFaces(None, None)
        group = frame(hit("face", identity="registered", name="a"), hit("face", identity="unmatched"),
                      hit("face", identity="checking"))
        observer._observe(Sample(0, None, group))
        for index in range(1, 7):
            observer._observe(Sample(index * 300_000_000, None, frame(hit("face", identity="face_small"))))
        observer._close_encounter()
        sample, verdict, _ = list(observer.observations())[0]
        self.assertEqual(verdict.status, "INDETERMINATE")
        self.assertEqual([face["identity"] for face in sample.response["detections"]],
                         ["registered", "unmatched", "checking"])
        from homeguard_phase1.inspection_vision import face_result_text
        self.assertIn("人脸 2 未匹配", face_result_text(sample.response["detections"]))

    def test_offer_retains_latest_and_throttles_frames(self):
        observer = MovingFaces(None, None)
        observer.offer("first", 0)
        observer.offer("too soon", 100_000_000)
        observer.offer("newest", 300_000_000)
        image, stamp, _, _ = observer.frames.get_nowait()
        self.assertEqual((image, stamp), ("newest", 300_000_000))


class MovingPoseRules(unittest.TestCase):
    def test_pose_only_worker_runs_without_a_face_detector(self):
        pixels = np.zeros((480, 640, 3), dtype=np.uint8)
        published = Event()
        calls = []

        def infer(_, **kwargs):
            calls.append(kwargs)
            return frame(hit("person", fall="bed_rest"), pose_view_calibrated=True)

        worker = MovingFaces(None, SimpleNamespace(imgmsg_to_cv2=lambda *_: pixels),
                             profile=(640, 480, 30), pose_detector=SimpleNamespace(infer=infer),
                             map_id="room", preview=lambda *_: published.set())
        worker.start()
        try:
            worker.offer(object(), 1_000_000_000, (.3, .2, .1))
            self.assertTrue(published.wait(2))
        finally:
            worker.finish()
        self.assertEqual(calls[0]["pose_context"], ("room", (.3, .2, .1)))
        self.assertEqual(worker.pose_processed, 1)
        self.assertEqual(worker.diagnostics("pose")["region_frames"], 1)
        self.assertEqual(worker.processed, 0)

    def test_face_link_uses_head_and_rejects_ambiguous_association(self):
        face = dict(hit("face", identity="registered", name="member"), box=[.4, .15, .6, .3])
        person = dict(hit("person"), box=[.1, .1, .9, .8], keypoints=[[.5, .2, .9]])
        link_identity([person], [face])
        self.assertEqual(person.pop("linked_name"), "member")
        another = dict(person)
        link_identity([person, another], [face])
        self.assertNotIn("linked_name", person)
        self.assertNotIn("linked_name", another)

    def test_reference_follows_small_displacement_and_rejects_wrong_map_and_blank_frame(self):
        rng = np.random.default_rng(9)
        image = rng.integers(0, 255, (480, 640, 3), dtype=np.uint8)
        # Stable features on two separate planar regions.
        image = cv2.GaussianBlur(image, (3, 3), 0)
        bed = [[.12, .13], [.7, .13], [.7, .48], [.12, .48]]
        floor = [[.17, .58], [.81, .58], [.81, .88], [.17, .88]]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            save_reference(image, "room", (0, 0, 0), dict(bed=bed, floor=floor), path)
            registration = RegionRegistration(path)
            moved = cv2.warpAffine(image, np.float32([[1, 0, 14], [0, 1, 8]]), (640, 480))
            view = registration.moving(moved, "room", (.2, 0, 0), [])
            self.assertIsNotNone(view)
            np.testing.assert_allclose(view.regions["bed"], np.array(bed) + [14 / 640, 8 / 480], atol=.018)
            self.assertIsNone(registration.moving(moved, "different", (.2, 0, 0), []))
            self.assertIsNone(registration.moving(moved, "room", (2., 0, 0), []))
            self.assertIsNone(registration.moving(moved, "room", None, []))
            self.assertIsNone(registration.moving(np.zeros_like(image), "room", (.2, 0, 0), []))

    def test_moving_pose_emits_floor_and_bed_with_calibration(self):
        worker = MovingFaces(None, None)
        for index, condition in enumerate(("bed_rest", "lying_candidate")):
            response = frame(hit("person", fall=condition), pose_view_calibrated=True)
            worker._record_pose(None, index, response, None)
            worker._record_pose(None, index+1, response, None)
        self.assertEqual([verdict.state for _, verdict, _ in worker.pose_observations()],
                         ["bed_rest", "floor_lying"])


class GalleryTests(unittest.TestCase):
    def test_enroll_and_delete_keep_existing_schema_with_no_photo(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sface.rknn.json").write_text('{"onnx_sha256":"test"}')
            gallery = Gallery(root / "gallery.json", root / "yunet.rknn")
            template = np.eye(128, dtype=np.float32)
            with patch.object(gallery, "extract", return_value=template[0]):
                with self.assertRaises(ValueError):
                    gallery.enroll(None, "alias", consent=False)
                self.assertEqual(gallery.enroll(None, "alias", consent=True), (1, True))
                self.assertEqual(gallery.enroll(None, "alias", consent=True), (1, False))
                with self.assertRaises(ValueError):
                    gallery.enroll(None, "duplicate", consent=True)
            # Different views can have a low score against the first template.
            with patch.object(gallery, "extract", return_value=template[1]):
                self.assertEqual(gallery.enroll(None, "alias", consent=True), (2, True))
                self.assertEqual(gallery.enroll(None, "alias", consent=True), (2, False))
                with self.assertRaisesRegex(ValueError, "其他登记记录"):
                    gallery.enroll(None, "other", consent=True)
            member = gallery.load()["members"][0]
            self.assertEqual(len(gallery.load()["members"]), 1)
            np.testing.assert_array_equal(member["templates"], template[:2])
            self.assertEqual(gallery.path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(ValueError):
                gallery.delete("stale-id")
            gallery.delete(member["id"])
            self.assertEqual(gallery.load()["members"], [])
            self.assertEqual(list(root.glob("*.jpg")), [])

    def test_corrupt_gallery_is_not_overwritten(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sface.rknn.json").write_text('{"onnx_sha256":"test"}')
            gallery = Gallery(root / "gallery.json", root / "yunet.rknn")
            gallery.path.write_text('{"schema":99}')
            with self.assertRaises(ValueError):
                gallery.store_template("alias", np.eye(128)[0])
            self.assertEqual(gallery.path.read_text(), '{"schema":99}')


class MissionPath(unittest.TestCase):
    def test_capture_uses_new_timestamps_and_persists_reason_and_evidence(self):
        navigation_module = ModuleType("homeguard_phase1.phase2_nav")
        navigation_module.Navigation = type("Navigation", (), {})
        navigation_module.NavigationError = type("NavigationError", (RuntimeError,), {})
        navigation_module.CaptureTimeout = type("CaptureTimeout", (navigation_module.NavigationError,), {})
        navigation_module.PARKING = (0., 0., 0.)
        navigation_module.THROUGH_POSES_TREE = Path("return.xml")
        navigation_module.verify_goal_heading = lambda actual, target: self.assertEqual(actual, target)
        bridge_module = ModuleType("cv_bridge")
        bridge_module.CvBridge = object
        with patch.dict(sys.modules, {navigation_module.__name__: navigation_module, "cv_bridge": bridge_module}):
            from homeguard_phase1.phase2_mission import capture_check, format_inspection_rgb, observation, write_report

        hd = np.zeros((1024, 1280, 3), dtype=np.uint8)
        hd[:960] = 123
        small = format_inspection_rgb(hd, (640, 480, 30), shared_rgb=True)
        self.assertEqual(small.shape, (480, 640, 3))
        self.assertTrue(np.all(small == 123))
        self.assertIsNone(format_inspection_rgb(hd, (640, 480, 30)))
        requests = []

        def capture(stopped, **options):
            if len(requests) == 3:
                raise navigation_module.CaptureTimeout
            stamp = SimpleNamespace(sec=1 + len(requests), nanosec=0)
            requests.append(options.get("after_ns"))
            return SimpleNamespace(header=SimpleNamespace(stamp=stamp)), (0., 0., 0.)

        image = np.zeros((480, 640, 3), dtype=np.uint8)
        detector = SimpleNamespace(infer=lambda _: frame(hit("fire")))
        sample, verdict, count = capture_check(SimpleNamespace(capture=capture, while_receiving=lambda operation: operation()), None,
                                                SimpleNamespace(imgmsg_to_cv2=lambda *_: image),
                                                (640, 480, 30), detector, "fire_smoke", target_yaw=0.)
        self.assertEqual(requests, [None, 1_200_000_000, 2_200_000_000])
        self.assertEqual(count, 3)
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            result = observation(sample[0], sample[3], "fire_smoke", "clear", directory, "evidence", verdict)
            check = dict(new_check("fire_smoke"), **result, event_id="event", pose=sample[1], number=1, sample_count=count)
            write_report(directory, {"checks": [check], "status": "COMPLETED", "return": "SUCCEEDED",
                                     "mission_id": "test", "test": True}, [])
            self.assertTrue((directory / "evidence/marked.jpg").is_file())
            self.assertIn("疑似明火", (directory / "report.html").read_text(encoding="utf-8"))

    def test_single_point_propagates_map_to_route_and_station(self):
        from homeguard_phase1 import phase2_mission as mission

        pose = (0., 0., 0.)
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        response = frame(hit("person", fall="bed_rest"), pose_view_calibrated=True)
        verdict = decide("pose", [response])
        seen = []

        class FixtureNavigation:
            def __init__(self, *args):
                self.moving_frame = self.moving_tick = None

            def navigate(self, target, leg, **options):
                return self.preflight()

            def preflight(self):
                return SimpleNamespace(pose=pose, stamp_ns=1)

            def close(self):
                pass

            def while_receiving(self, operation):
                return operation()

            def set_rgb_input_size(self, size):
                pass

            def wait_stopped(self, **options):
                return self.preflight()

        def capture(*args, map_id=None, **kwargs):
            seen.append(map_id)
            return (image, pose, 1, response), verdict, 2

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = root / "map.yaml"
            map_path.touch()
            map_path.with_suffix(".pgm").touch()
            models = root / "models"
            models.mkdir()
            weights = models / "person_pose.rknn"
            weights.write_bytes(b"fixture")
            weights.with_suffix(".rknn.json").write_text(json.dumps({
                "rknn_sha256": sha256(b"fixture").hexdigest(), "platform": "rk3588"}))
            class FixtureTracker:
                def __init__(self, confidence):
                    self.confidence = confidence

            def make_vision(*args):
                return SimpleNamespace(face_model=None, gallery=None, lock=Lock(),
                                       fall_tracker=FixtureTracker(.5), select=lambda *a: None,
                                       set_confidence=lambda *a: None)
            actual_observer = mission.MovingFaces
            def observe(*args, **kwargs):
                seen.append(kwargs["map_id"])
                return actual_observer(*args, **kwargs)
            with (patch.object(mission, "MAP", map_path),
                  patch.object(mission.run_model, "ROOT", root),
                  patch.object(mission, "VisionModes", side_effect=make_vision),
                  patch.object(mission, "MovingFaces", side_effect=observe),
                  patch.object(mission, "capture_check", side_effect=capture),
                  patch.object(mission, "get_package_share_directory", return_value=tmp),
                  patch.object(mission, "write_forward_return_tree", side_effect=lambda _, dest: dest.touch())):
                mission_dir, summary = mission.run_mission(
                    pose, [new_check("pose")], Event(), lambda _: None, prepare_rgb=lambda *_: None,
                    runs=root / "missions", navigation_factory=FixtureNavigation, test=True,
                    route_pose=True, map_id="bedroom")
            self.assertEqual(summary["status"], "COMPLETED", summary.get("reason"))
            self.assertEqual(seen, ["bedroom", "bedroom", "bedroom"])
            self.assertEqual(json.loads((mission_dir / "mission.json").read_text())["map_id"], "bedroom")
            self.assertIn("途中采样诊断", (mission_dir / "report.html").read_text(encoding="utf-8"))


class ReleaseStage(unittest.TestCase):
    def test_stage_does_not_modify_shared_model_directory(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "base"
            paths = {key: "original" for key in stage_release.document(stage_release.ROOT / "base_files.json")}
            for name, content in paths.items():
                path = base / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            assets = base / "window_site_v8m_assets"
            assets.mkdir()
            catalog = assets / "models.json"
            catalog.write_text('{"window":{"size":640}}')
            shared = root / "shared"
            shared.mkdir()
            (shared / "window.rknn").touch()
            (assets / "models").symlink_to(shared, target_is_directory=True)
            expected = {name: stage_release.digest(base / name) for name in paths}
            document = stage_release.document
            with patch.object(stage_release, "document",
                              side_effect=lambda path: expected if path.name == "base_files.json" else document(path)):
                target = stage_release.stage(base, root / "staged")
                self.assertTrue((target / "window_site_v8m_assets/models/fire_smoke.rknn").is_file())
                self.assertTrue((target / "window_site_v8m_assets/models/window.rknn").is_file())
                self.assertEqual(set(document(target / "window_site_v8m_assets/models.json")), {"window", "fire_smoke"})
                self.assertFalse((shared / "fire_smoke.rknn").exists())
                self.assertEqual(set(json.loads(catalog.read_text())), {"window"})
                (base / next(iter(paths))).write_text("board changed")
                with self.assertRaises(ValueError):
                    stage_release.stage(base, root / "other")


if __name__ == "__main__":
    unittest.main()

