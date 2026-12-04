import unittest
from unittest.mock import patch

from deliverables.s100_rknn_20261123.native_console import mq_i2c


class I2cGasTests(unittest.TestCase):
    GOOD_FRAME = bytes.fromhex('4d 51 01 00 00 02 30 00 01 00 00 00 01 64 a4 06 0b 00 00 00 f0')
    FAULT_FRAME = bytes.fromhex('4d 51 01 01 01 64 e4 0c ff ff ff ff 02 ff ff ff ff ff ff ff d8')

    def test_decode_firmware_frames_and_fault_markers(self):
        self.assertEqual(mq_i2c.decode_snapshot(self.GOOD_FRAME), (0, (False, 2, 48, 1), (True, 100, 1700, 11)))
        self.assertEqual(mq_i2c.decode_snapshot(self.FAULT_FRAME), (1, (True, 100, 3300, None), None))

    def test_reject_short_frame_or_bad_crc(self):
        with self.assertRaises(ValueError):
            mq_i2c.decode_snapshot(self.GOOD_FRAME[:-1])
        with self.assertRaises(ValueError):
            mq_i2c.decode_snapshot(self.GOOD_FRAME[:-1] + b'\x00')

    def test_duplicate_sequence_expires_and_a_new_sample_recovers(self):
        with patch.object(mq_i2c, 'Thread'):
            monitor = mq_i2c.I2cGasMonitor('/dev/i2c-5')
        monitor._error = ''
        with patch.object(mq_i2c.time, 'monotonic', return_value=10.0):
            monitor._publish(*mq_i2c.decode_snapshot(self.GOOD_FRAME))
        with patch.object(mq_i2c.time, 'monotonic', return_value=12.9):
            monitor._publish(*mq_i2c.decode_snapshot(self.GOOD_FRAME))
        self.assertEqual(monitor.poll(12.9).reading.pa0_mv, 48)
        stale = monitor.poll(13.1)
        self.assertIsNone(stale.reading)
        self.assertTrue(stale.mq7.last_threshold_active)
        with patch.object(mq_i2c.time, 'monotonic', return_value=14.0):
            monitor._publish(*mq_i2c.decode_snapshot(self.FAULT_FRAME))
        recovered = monitor.poll(14.0)
        self.assertEqual(recovered.reading.pa0_mv, 3300)
        self.assertEqual(recovered.mq7.unavailable_reason, 'ADC 采样故障')
