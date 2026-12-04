import unittest

from perception.pose_tracking import FallTracker


def person(box, *, horizontal=False, visibility=1.0):
    points = [[0.0, 0.0, visibility] for _ in range(17)]
    for index, point in zip((5, 6, 11, 12), ((260, 190), (300, 190), (340, 192), (380, 192))
                            if horizontal else ((260, 130), (300, 130), (260, 250), (300, 250))):
        points[index][:2] = point
    return {'box': box, 'keypoints': points}


class FallTrackerTests(unittest.TestCase):
    def test_keypoint_threshold_applies_to_posture(self):
        box = (245, 78, 328, 400)
        relaxed = person(box, visibility=.65)
        strict = person(box, visibility=.65)
        FallTracker(keypoint_threshold=.60).update([relaxed], 480, 1.)
        FallTracker(keypoint_threshold=.70).update([strict], 480, 1.)
        self.assertEqual(relaxed['fall'], 'upright')
        self.assertEqual(strict['fall'], 'unclear')

    def test_large_drop_needs_two_horizontal_observations_and_survives_occlusion(self):
        tracker = FallTracker()
        upright = (245, 78, 328, 400)
        landed = (120, 326, 414, 408)
        self.assertFalse(tracker.update([person(upright)], 480, 10.0))
        self.assertFalse(tracker.update([person(landed, horizontal=True)], 480, 10.3))
        observed = person(landed, horizontal=True)
        self.assertTrue(tracker.update([observed], 480, 10.5))
        self.assertEqual(observed['fall'], 'fall_candidate')
        self.assertTrue(tracker.update([person(landed, visibility=0.1)], 480, 10.7))

    def test_persistent_horizontal_uses_contiguous_observations(self):
        tracker = FallTracker()
        box = (120, 326, 414, 408)
        for i in range(4):
            self.assertFalse(tracker.update([person(box, horizontal=True)], 480, 10.0 + i * 0.2))
        self.assertFalse(tracker.update([person(box, horizontal=True)], 480, 20.0))
        for i in range(1, 6):
            candidate = tracker.update([person(box, horizontal=True)], 480, 20.0 + i * .5)
            self.assertFalse(candidate)
        observed = person(box, horizontal=True)
        self.assertTrue(tracker.update([observed], 480, 23.0))
        self.assertEqual(observed['fall'], 'lying_candidate')
