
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
from homeguard_phase1.inspection_points import PointStore, detector_selection, new_check, validate_checks
from homeguard_phase1.inspection_vision import decide
from homeguard_phase1.moving_faces import MovingFaces, Sample, link_identity
import pose_observation
from pose_regions import RegionRegistration, save_reference
from replay_pose import person
from vision_modes import VisionModes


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


class PoseSettings(unittest.TestCase):
    def test_saved_setting_survives_restart_and_updates_live_tracker(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pose_settings.json"
            with patch.object(pose_observation, "POSE_SETTINGS_FILE", path):
                vision = VisionModes(None, None)
                self.assertEqual(vision.pose_persistence_seconds, 3.0)
                vision.mode = "pose"
                vision.fall_tracker = vision.new_pose_tracker()
                pose_observation.save_pose_persistence(6.5)
                vision.set_pose_persistence(6.5)
                vision.set_confidence("pose", None, "posture", 60)
                self.assertEqual(vision.fall_tracker.persistence_seconds, 6.5)
                self.assertEqual(VisionModes(None, None).pose_persistence_seconds, 6.5)
                with self.assertRaises(ValueError):
                    pose_observation.save_pose_persistence(True)
                self.assertEqual(pose_observation.load_pose_persistence(), 6.5)

    def test_setting_changes_alert_time_and_reset_retains_it(self):
        tracker = pose_observation.ObservationPoseTracker(.5, persistence_seconds=1.5)
        for index in range(5):
            alert = tracker.update([person("horizontal")], 640, 480, index * .4, None, moving=True)
            self.assertEqual(alert, index == 4)
        tracker.reset()
        self.assertEqual(tracker.persistence_seconds, 1.5)
        self.assertFalse(tracker.update([person("horizontal")], 640, 480, 3.5, None, moving=True))


class PointSafetyRules(unittest.TestCase):
    @staticmethod
    def point_zone(right=.75):
        return pose_observation.PointSafetyZone(dict(map_id="room", pose=[0., 0., 0.], size=[640, 480],
            polygon=[[.15, .66], [right, .66], [right, .9], [.15, .9]]))

    def test_whole_body_exempts_but_half_or_outside_alerts(self):
        for right, expected, support in ((.75, "safe_rest", "safe"), (.42, "fall", "boundary"),
                                         (.17, "fall", "outside")):
            with self.subTest(support=support):
                zone = self.point_zone(right)
                tracker = pose_observation.ObservationPoseTracker(.5, persistence_seconds=2.)
                responses = []
                for index in range(7):
                    detection = person("horizontal")
                    tracker.update([detection], 640, 480, index*.4, zone)
                    responses.append(frame(detection, pose_view_calibrated=True))
                verdict = decide("pose", responses)
                self.assertEqual(responses[verdict.sample]["detections"][0]["pose_support"], support)
                self.assertEqual(verdict.state, expected)
                self.assertEqual(verdict.status, "NORMAL" if support == "safe" else "ABNORMAL")

    def test_point_store_restores_zone_and_rejects_different_map(self):
        from time import monotonic
        check = dict(new_check("pose"), resolution="640x480", pose_safe_zone=self.point_zone().as_dict())
        with TemporaryDirectory() as temp:
            store = PointStore(Path(temp) / "points.json")
            snap = SimpleNamespace(grid=SimpleNamespace(map_id="room"), observed_at=monotonic(),
                                   stationary=True, pose=(0., 0., 0.))
            point = store.record(snap, [check])
            self.assertEqual(store.load()[0]["checks"][0]["pose_safe_zone"], check["pose_safe_zone"])
            updated = dict(check, confidence=75)
            store.update_checks(point["id"], [updated])
            self.assertEqual(store.load()[0]["checks"][0]["pose_safe_zone"], check["pose_safe_zone"])
            snap.grid.map_id = "other"
            with self.assertRaisesRegex(ValueError, "取景与巡检点不匹配"):
                store.record(snap, [check])
        with self.assertRaisesRegex(ValueError, "分辨率"):
            validate_checks([dict(check, resolution="1280x960")])

    def test_mismatched_view_cannot_exempt_even_with_a_saved_zone(self):
        vision = VisionModes(None, None, pose_persistence_seconds=2.)
        vision.mode = "pose"
        vision.model = SimpleNamespace(infer=lambda *_: {"detections": [person("horizontal")]})
        vision.fall_tracker = vision.new_pose_tracker()
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        for index in range(7):
            result = vision.infer(image, pose_context=("room", (.1, 0., 0.)),
                                  observation_time=index*.4, point_safe_zone=self.point_zone())
        self.assertEqual(result["point_safe_zone_status"], "view_mismatch")
        self.assertTrue(result["fall_alert"])
        self.assertEqual(result["detections"][0]["pose_support"], "unconfirmed")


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


class DepartureAlignment(unittest.TestCase):
    @staticmethod
    def path(points):
        return SimpleNamespace(header=SimpleNamespace(frame_id="map"), poses=[
            SimpleNamespace(pose=SimpleNamespace(position=SimpleNamespace(x=x, y=y))) for x, y in points])

    def test_departure_uses_the_beginning_of_the_path(self):
        from math import pi
        from homeguard_phase1.phase2_nav import departure_turn
        origin = (0., 0., 0.)
        self.assertAlmostEqual(abs(departure_turn(self.path([(0, 0), (-2, 0)]), origin)), pi)
        for points in ([], [(0, 0), (-0.1, 0)], [(0, 0), (1.4, 0), (-5, 0)],
                       [(0, 0), (0, 1.5)], [(1, 0), (-2, 0)]):
            self.assertIsNone(departure_turn(self.path(points), origin))
        wrapped = departure_turn(self.path([(0, 0), (2, 0)]), (0., 0., -pi + .01))
        self.assertAlmostEqual(wrapped, pi - .01)

    def test_departure_spin_requires_clearance_and_runs_only_once(self):
        from unittest.mock import Mock
        from homeguard_phase1 import phase2_nav as nav
        from math import pi
        stopped = nav.Settled(0, (0., 0., 0.), 12)
        robot = Mock(spec=nav.Navigation)
        robot.cancelled = Event()
        robot.tf, robot.node, robot.event = Mock(), Mock(), Mock()
        robot.active_goals, robot.odom = {}, (0, 0., 0.)
        robot._position_error = nav.Navigation._position_error
        robot._departure_path.return_value = self.path([(0, 0), (-2, 0)])
        robot._confirm_departure.return_value = stopped
        robot._run_action.return_value = nav.Settled(1, (0., 0., pi), 12)
        robot._wait.side_effect = lambda ready, *args, **kw: ready()
        with patch.object(nav, "ActionClient"), patch.object(nav, "HeadingClearance") as sensor:
            sensor.return_value.clearance.return_value = (False, "障碍")
            nav.Navigation._align_departure(robot, [(-5., 0., pi)], "point", stopped)
            robot._run_action.assert_not_called()
            sensor.return_value.clearance.return_value = (True, "")
            nav.Navigation._align_departure(robot, [(-5., 0., pi)], "point", stopped)
            robot._run_action.assert_called_once()
            args = robot._run_action.call_args
            self.assertAlmostEqual(abs(args.args[2].target_yaw), pi, places=5)
            sensor.return_value.clearance.return_value = (False, "障碍")
            with self.assertRaises(nav.DepartureObstructed):
                args.kwargs["motion_guard"](stopped.pose)
            sensor.return_value.clearance.return_value = (None, "无扫描")
            with self.assertRaises(nav.NavigationError):
                args.kwargs["motion_guard"](stopped.pose)

    def test_alternate_partial_arc_can_escape_a_side_wall(self):
        from math import degrees, radians, remainder, tau
        from homeguard_phase1.phase2_nav import departure_arcs
        requested = radians(-128.)
        arcs = list(departure_arcs(requested))
        self.assertAlmostEqual(degrees(arcs[0]), -128.)
        self.assertAlmostEqual(degrees(arcs[1]), 232.)
        chosen = next(a for a in arcs if 0 < degrees(a) <= 210)
        self.assertAlmostEqual(degrees(chosen), 202.)
        self.assertAlmostEqual(abs(degrees(remainder(requested - chosen, tau))), 30.)

    def test_wall_clearance_uses_the_actual_arc(self):
        from homeguard_phase1.heading_correction import swept_turn_clear
        from homeguard_phase1.obstacle_layers import Costmap
        from math import pi
        outline = [(-.28, -.16), (-.28, .16), (.12, .16), (.12, -.16)]
        center = SimpleNamespace(x=0., y=0.)
        cells = bytearray(10000)
        grid = Costmap(100, 100, .02, -1., -1., 0., cells)
        wall = [(i*.01, .29) for i in range(-45, 46)]
        def check(angle, points):
            return swept_turn_clear(outline, angle, points, grid, center, 0.)[0]
        self.assertTrue(check(pi/4, wall))
        self.assertFalse(check(-pi/4, wall))
        self.assertTrue(check(pi, wall))
        self.assertFalse(check(-pi, wall))
        self.assertFalse(check(pi/4, [(0., .12)]))
        # Unknown/lethal cells swept by the rear corner count even between endpoints.
        for value in (254, 255):
            cells[64*100+46] = value
            self.assertFalse(check(-pi/2, []))
            self.assertTrue(check(pi/4, []))
            cells[64*100+46] = 0
        rotated = Costmap(100, 100, .02, 1., -1., pi/2, cells)
        cells[64*100+46] = 255
        self.assertFalse(swept_turn_clear(outline, -pi/2, [], rotated, center, pi/2)[0])

    def test_reverse_measurement_splits_on_stop_and_missing_samples(self):
        from homeguard_phase1.phase2_nav import ReverseTravel
        track = ReverseTravel()
        for ms, vx in ((0,-.1),(100,-.1),(200,-.1),(300,0.),(400,-.1),(900,-.1),(1000,-.1)):
            track.observe(ms*1_000_000, vx)
        self.assertAlmostEqual(track.longest, .2)
        self.assertAlmostEqual(track.distance, .03)

    def test_turn_translation_evidence(self):
        from homeguard_phase1.phase2_nav import TurnWheelMotion
        def observe(speeds):
            motion = TurnWheelMotion((0, 0., 0.))
            for i, speed in enumerate(speeds, 1):
                motion.observe(i*50_000_000, speed)
            return motion
        self.assertTrue(observe([.04, 0., 0.]).minor_motion())
        self.assertFalse(observe([.04]*5+[0.]).minor_motion())
        self.assertFalse(observe([.10, 0.]).minor_motion())
        self.assertFalse(observe([.02]*35).minor_motion())
        motion = observe([0., 0.])
        motion.observe(990_000_000, 0.)
        self.assertFalse(motion.minor_motion())

    def test_pre_turn_reviews_confirmed_stop_before_resuming(self):
        from unittest.mock import Mock
        from homeguard_phase1 import phase2_nav as nav
        from math import pi
        stopped = nav.Settled(0, (0., 0., 0.), 12)
        shifted = nav.Settled(1, (.162, 0., -2.), 13)
        robot = Mock(spec=nav.Navigation)
        robot.node, robot.tf, robot.event, robot.cancelled = Mock(), Mock(), Mock(), Event()
        robot.active_goals, robot.odom = {}, (0, 0., 0.)
        robot._position_error = nav.Navigation._position_error
        robot._departure_path.return_value = self.path([(0, 0), (-2, 0)])
        robot._wait.side_effect = lambda ready, *a, **kw: ready()
        robot.pose.return_value = shifted.pose
        with patch.object(nav, "ActionClient"), patch.object(nav, "HeadingClearance") as sensor:
            sensor.return_value.clearance.return_value = (True, "")
            for speed, resume in ((0., True), (.11, False)):
                robot._confirm_departure.side_effect = [stopped, shifted]
                def run(*args, **kwargs):
                    robot.turn_wheels.observe(50_000_000, speed)
                    kwargs["motion_guard"](shifted.pose)
                robot._run_action.side_effect = run
                if resume:
                    nav.Navigation._align_departure(robot, [(-2., 0., pi)], "point", stopped)
                else:
                    with self.assertRaises(nav.NavigationError):
                        nav.Navigation._align_departure(robot, [(-2., 0., pi)], "point", stopped)
                reviews = [c.kwargs for c in robot.event.call_args_list if c.args[0]=="departure_motion_review"]
                self.assertEqual(reviews[-1]["resume"], resume)


class MissionPath(unittest.TestCase):
    def test_capture_uses_new_timestamps_and_persists_reason_and_evidence(self):
        navigation_module = ModuleType("homeguard_phase1.phase2_nav")
        navigation_module.Navigation = type("Navigation", (), {})
        navigation_module.NavigationError = type("NavigationError", (RuntimeError,), {})
        navigation_module.CaptureTimeout = type("CaptureTimeout", (navigation_module.NavigationError,), {})
        navigation_module.HeadingOutsideTolerance = type("HeadingOutsideTolerance", (navigation_module.NavigationError,), {})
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

        from homeguard_phase1 import phase2_mission as mission
        requests.clear()
        tracker = pose_observation.ObservationPoseTracker(.5, persistence_seconds=7.5)
        pose_detector = SimpleNamespace(lock=Lock(), fall_tracker=tracker, infer=lambda *a, **k: frame())
        capture_timeouts = []

        def capture_pose(stopped, **options):
            if requests:
                capture_timeouts.append(options["timeout"])
                raise navigation_module.CaptureTimeout
            return capture(stopped, **options)

        with patch.object(mission, "monotonic", return_value=100.0):
            capture_check(SimpleNamespace(capture=capture_pose, while_receiving=lambda operation: operation()),
                          None, SimpleNamespace(imgmsg_to_cv2=lambda *_: image), (640, 480, 30),
                          pose_detector, "pose")
        self.assertEqual(capture_timeouts, [9.5])

    def test_single_point_propagates_map_to_route_and_station(self):
        from homeguard_phase1 import phase2_mission as mission

        pose = (0., 0., 0.)
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        response = frame(hit("person", fall="bed_rest"), pose_view_calibrated=True)
        verdict = decide("pose", [response])
        seen = []
        active_thresholds = []
        camera_resolutions = []

        class FixtureNavigation:
            def __init__(self, *args):
                self.moving_frame = self.moving_tick = None

            def default_pose_tree(self):
                return outbound_tree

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

        def capture(*args, map_id=None, point_safe_zone=None, shared_rgb=False, **kwargs):
            seen.append(map_id)
            self.assertFalse(shared_rgb)
            self.assertEqual(point_safe_zone.map_id, map_id)
            return (image, pose, 1, response), verdict, 2

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = root / "map.yaml"
            map_path.touch()
            map_path.with_suffix(".pgm").touch()
            outbound_tree = root / "navigate_to_pose.xml"
            outbound_tree.write_text(
                '<root><BehaviorTree ID="MainTree">'
                '<FollowPath controller_id="FollowPath" goal_checker_id="goal_checker"/>'
                '<BackUp backup_dist="0.10" backup_speed="0.05" time_allowance="3.0"/>'
                '</BehaviorTree></root>', encoding="utf-8")
            models = root / "models"
            models.mkdir()
            weights = models / "person_pose.rknn"
            weights.write_bytes(b"fixture")
            weights.with_suffix(".rknn.json").write_text(json.dumps({
                "rknn_sha256": sha256(b"fixture").hexdigest(), "platform": "rk3588"}))
            def make_vision(*args, pose_persistence_seconds):
                active_thresholds.append(pose_persistence_seconds)
                tracker = pose_observation.ObservationPoseTracker(.5, persistence_seconds=pose_persistence_seconds)
                return SimpleNamespace(face_model=None, gallery=None, lock=Lock(),
                                       fall_tracker=tracker, select=lambda *a: None,
                                       set_confidence=lambda *a: None)
            actual_observer = mission.MovingFaces
            def observe(*args, **kwargs):
                seen.append(kwargs["map_id"])
                return actual_observer(*args, **kwargs)
            with (patch.object(mission, "MAP", map_path),
                  patch.object(mission, "check_patrol_routes"),
                  patch.object(mission.run_model, "ROOT", root),
                  patch.object(mission, "VisionModes", side_effect=make_vision),
                  patch.object(mission, "load_pose_persistence", return_value=7.5),
                  patch.object(mission, "MovingFaces", side_effect=observe),
                  patch.object(mission, "capture_check", side_effect=capture)):
                mission_dir, summary = mission.run_mission(
                    pose, [dict(new_check("pose"), resolution="640x480",
                                pose_safe_zone=dict(PointSafetyRules.point_zone().as_dict(), map_id="bedroom"))],
                    Event(), lambda _: None, prepare_rgb=lambda resolution, _: camera_resolutions.append(resolution),
                    runs=root / "missions", navigation_factory=FixtureNavigation, test=True,
                    route_pose=True, map_id="bedroom")
            self.assertEqual(summary["status"], "COMPLETED", summary.get("reason"))
            self.assertEqual(seen, ["bedroom", "bedroom", "bedroom"])
            self.assertEqual(active_thresholds, [7.5, 7.5])
            self.assertEqual(camera_resolutions, ["1280x960", "640x480", "1280x960"])
            manifest = json.loads((mission_dir / "mission.json").read_text())
            self.assertEqual(manifest["map_id"], "bedroom")
            self.assertEqual(manifest["pose_persistence_seconds"], 7.5)
            return_tree = Path(manifest["return_behavior_tree"]).read_text(encoding="utf-8")
            self.assertIn('controller_id="FollowPathReturn"', return_tree)
            self.assertIn('backup_dist="0.10" backup_speed="0.05" time_allowance="3.0"', return_tree)
            report = (mission_dir / "report.html").read_text(encoding="utf-8")
            self.assertIn("持续横躺告警时长已设为 7.5 秒", report)
            self.assertIn("途中采样诊断", report)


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

