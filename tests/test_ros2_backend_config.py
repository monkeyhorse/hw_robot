import unittest
from types import SimpleNamespace

from robotclaw.ros2_nav2_backend import Ros2Nav2Config, Ros2Nav2Backend


class Ros2BackendConfigTests(unittest.TestCase):
    def test_config_loads_without_ros_and_rejects_invalid_timeouts(self):
        self.assertEqual(Ros2Nav2Config().map_frame, "map")
        for timeout in (0, -1, float("nan"), float("inf")):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ValueError):
                    Ros2Nav2Config(navigation_timeout=timeout)

    def test_receiving_a_new_message_with_an_old_stamp_is_not_fresh_evidence(self):
        class Condition:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def wait_for(self, predicate, timeout): return True
        backend = Ros2Nav2Backend.__new__(Ros2Nav2Backend)
        backend.config = Ros2Nav2Config(max_image_age_seconds=3)
        backend._stopped = False
        backend._current_point = 'p1'
        backend._view = 'primary'
        backend._image_condition = Condition()
        backend._image_sequence = 1
        backend._node = SimpleNamespace(get_clock=lambda: SimpleNamespace(now=lambda: SimpleNamespace(nanoseconds=10_000_000_000)))
        for stamp in (0, 1, 20):
            backend._latest_image = SimpleNamespace(header=SimpleNamespace(stamp=SimpleNamespace(sec=stamp, nanosec=0)))
            with self.subTest(stamp=stamp), self.assertRaisesRegex(TimeoutError, 'timestamp'):
                backend.capture_image()
