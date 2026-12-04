import threading
import unittest
from unittest.mock import Mock

from robotclaw.ros2_nav2_backend import Ros2Nav2Backend, Ros2Nav2Config


class Ros2StopTests(unittest.TestCase):
    def backend(self):
        backend = Ros2Nav2Backend.__new__(Ros2Nav2Backend)
        backend.config = Ros2Nav2Config()
        backend._image_condition = threading.Condition()
        backend._node = Mock()
        backend._node.context.ok.return_value = True
        backend._stop_pub = Mock()
        backend._twist_type = Mock(return_value='zero_velocity')
        backend._goal_handle = Mock()
        backend._goal_result_future = Mock()
        backend._goal_result_future.done.return_value = False
        return backend

    def test_cancel_ack_is_not_treated_as_terminal_navigation_result(self):
        backend = self.backend()
        backend._await = Mock(side_effect=[object(), TimeoutError('result not confirmed')])
        handle = backend._goal_handle
        with self.assertRaises(TimeoutError): backend.stop()
        self.assertTrue(backend._stopped)
        self.assertIs(backend._goal_handle,handle)
        self.assertEqual(backend._stop_pub.publish.call_count,2)
        self.assertIs(backend._await.call_args.args[0],backend._goal_result_future)

    def test_finished_navigation_still_receives_zero_velocity_without_new_cancel(self):
        backend = self.backend()
        backend._goal_result_future.done.return_value = True
        backend.stop()
        backend._goal_handle.cancel_goal_async.assert_not_called()
        backend._stop_pub.publish.assert_called_with('zero_velocity')
