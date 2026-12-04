import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deliverables.s100_rknn_20261123.native_console import mq2_serial


class Mq2SerialTests(unittest.TestCase):
    def test_unconfigured_port_does_not_open_any_device(self):
        opener = Mock()
        with patch.object(mq2_serial.importlib, 'import_module',
                          return_value=SimpleNamespace(Serial=opener)):
            monitor = mq2_serial.Mq2SerialMonitor(None)
        status = monitor.poll(0.0)
        self.assertEqual(status.unavailable_reason, '未配置 STM32 串口')
        self.assertEqual(status.mq7.unavailable_reason, status.unavailable_reason)
        opener.assert_not_called()

    def make_monitor(self, *open_results):
        opener = Mock(side_effect=open_results)
        with patch.object(mq2_serial.importlib, 'import_module',
                          return_value=SimpleNamespace(Serial=opener)):
            monitor = mq2_serial.Mq2SerialMonitor('/dev/mq2')
        self.addCleanup(monitor.close)
        return monitor, opener

    def test_fragmented_alarm_frame_does_not_require_ppm(self):
        port = Mock()
        port.read.side_effect = [
            b'MQ2_PPM,NA\r\nMQ2,THRESHOLD,1750,',
            b'100,NA\r\n',
            b'MQ2,MONITORING,1400,50,628\r\n',
        ]
        monitor, opener = self.make_monitor(port)
        self.assertIsNone(monitor.poll(0.0).reading)
        opener.assert_called_once_with('/dev/mq2', 115200, timeout=0)
        threshold = monitor.poll(0.1).reading
        self.assertTrue(threshold.threshold_active)
        self.assertIsNone(threshold.propane_ppm)
        self.assertEqual(threshold.threshold_percent, 100)
        recovered = monitor.poll(0.2)
        self.assertFalse(recovered.last_threshold_active)
        self.assertEqual(recovered.reading.propane_ppm, 628)

    def test_adc_fault_and_bad_frames_never_clear_last_alarm(self):
        port = Mock()
        port.read.side_effect = [
            b'MQ2,THRESHOLD,1700,100,3049\r\n',
            b'MQ2,ADC_FAULT\r\n',
            b'MQ2,MONITORING,1400,101,628\r\n',
        ]
        monitor, _ = self.make_monitor(port)
        self.assertTrue(monitor.poll(0.0).reading.threshold_active)
        fault = monitor.poll(0.1)
        self.assertIsNone(fault.reading)
        self.assertEqual(fault.unavailable_reason, 'ADC 采样故障')
        stale = monitor.poll(3.2)
        self.assertIsNone(stale.reading)
        self.assertEqual(stale.unavailable_reason, '串口数据超时')
        self.assertTrue(stale.last_threshold_active)

    def test_below_model_range_is_a_valid_reading(self):
        port = Mock()
        port.read.return_value = b'MQ2,MONITORING,1139,6,<300\r\n'
        monitor, _ = self.make_monitor(port)
        status = monitor.poll(0.0)
        self.assertEqual(status.unavailable_reason, '')
        self.assertEqual(status.reading.pa0_mv, 1139)
        self.assertIsNone(status.reading.propane_ppm)
        self.assertTrue(status.reading.propane_below_range)

    def test_usb_disconnect_reopens_port_without_old_partial_frame(self):
        first, second = Mock(), Mock()
        first.read.side_effect = [b'MQ2,THRESHOLD,1700,100,3049\r\nMQ2,MONITOR',
                                  OSError('USB unplugged')]
        second.read.side_effect = [b'ING,1400,50,628\r\n', b'MQ2,MONITORING,1400,50,628\r\n']
        monitor, opener = self.make_monitor(first, second)
        self.assertTrue(monitor.poll(0.0).reading.threshold_active)
        self.assertTrue(monitor.poll(0.1).last_threshold_active)
        first.close.assert_called_once()
        self.assertIsNone(monitor.poll(0.9).reading)
        self.assertEqual(opener.call_count, 1)
        self.assertIsNone(monitor.poll(1.2).reading)
        self.assertEqual(opener.call_count, 2)
        self.assertFalse(monitor.poll(1.3).reading.threshold_active)

    def test_fixed_width_frames_are_decoded_across_reads(self):
        port = Mock()
        port.read.side_effect = [
            b'MQ2,1,1700,100,00011\r\nMQ7,0,00',
            b'40,002,00001\r\n',
            b'MQ2,2,----,---,-----\r\nMQ7,1,3300,100,-----\r\n',
            b'MQ7,2,----,---,-----\r\n',
        ]
        monitor, _ = self.make_monitor(port)
        first = monitor.poll(0.0)
        self.assertEqual(first.reading.adc_pin, 'PA3')
        self.assertEqual(first.reading.propane_ppm, 11)
        self.assertTrue(first.reading.threshold_active)
        self.assertIsNone(first.mq7.mv)
        self.assertEqual(monitor.poll(0.1).mq7, mq2_serial.Mq7Status(40, 1, threshold_percent=2))
        fault = monitor.poll(0.2)
        self.assertIsNone(fault.reading)
        self.assertTrue(fault.last_threshold_active)
        self.assertEqual(fault.mq7, mq2_serial.Mq7Status(3300, None, threshold_percent=100,
                                                       last_threshold_active=True))
        mq7_fault = monitor.poll(0.3).mq7
        self.assertEqual(mq7_fault.unavailable_reason, 'ADC 采样故障')
        self.assertTrue(mq7_fault.last_threshold_active)

    def test_mq2_traffic_does_not_keep_mq7_reading_fresh(self):
        port = Mock()
        port.read.side_effect = [
            b'MQ7,0,0040,---,00001\r\n',
            b'',
            b'MQ2,0,0040,000,00001\r\n',
        ]
        monitor, _ = self.make_monitor(port)
        self.assertEqual(monitor.poll(0.0).mq7, mq2_serial.Mq7Status(40, 1))
        self.assertEqual(monitor.poll(1.1).mq7.mv, 40)
        status = monitor.poll(3.1)
        self.assertEqual(status.reading.propane_ppm, 1)
        self.assertEqual(status.mq7.unavailable_reason, '串口数据超时')
