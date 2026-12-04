"""Read and validate one two-sensor STM32 snapshot over Linux I²C."""

from dataclasses import replace
import errno
import os
import struct
from threading import Event, Lock, Thread
import time

if __package__:
    from .mq2_serial import Mq2Reading, Mq2Status, Mq7Status
else:
    from mq2_serial import Mq2Reading, Mq2Status, Mq7Status


_I2C_SLAVE = 0x0703
_ADDRESS = 0x42
_FRAME = struct.Struct('<2sBBBBHIBBHIB')
_STALE_AFTER = 3.0
_POLL_INTERVAL = 1.0


def _crc8(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x07 if crc & 0x80 else 0)) & 0xFF
    return crc


def decode_snapshot(frame):
    """Return the sequence and two validated sensor records."""
    if len(frame) != _FRAME.size or frame[:3] != b'MQ\x01' or _crc8(frame[:-1]) != frame[-1]:
        raise ValueError('无效的 STM32 数据帧')
    _, _, sequence, *fields = _FRAME.unpack(frame)
    records = []
    for start in (0, 4):
        state, progress, mv, ppm = fields[start:start + 4]
        if state == 2 and (progress, mv, ppm) == (0xFF, 0xFFFF, 0xFFFFFFFF):
            records.append(None)
        elif state in (0, 1) and progress <= 100 and mv <= 3300 and (ppm <= 99999 or ppm == 0xFFFFFFFF):
            records.append((bool(state), progress, mv, None if ppm == 0xFFFFFFFF else ppm))
        else:
            raise ValueError('无效的气体读数')
    return sequence, *records


def _read_snapshot(device):
    from fcntl import ioctl

    fd = os.open(device, os.O_RDWR)
    try:
        ioctl(fd, _I2C_SLAVE, _ADDRESS)
        return decode_snapshot(os.read(fd, _FRAME.size))
    finally:
        os.close(fd)


class I2cGasMonitor:
    def __init__(self, device):
        self._device = device
        self._lock = Lock()
        self._stop = Event()
        self._status = Mq2Status()
        self._error = '等待 STM32 I²C 数据'
        self._sequence = None
        self._updated_at = None
        Thread(target=self._run, name='stm32-gas-i2c', daemon=True).start()

    def close(self):
        self._stop.set()

    def poll(self, now):
        with self._lock:
            status = self._status
            reason = self._error
            if not reason and (self._updated_at is None or now - self._updated_at >= _STALE_AFTER):
                reason = 'I²C 采样序号停止更新'
        if reason:
            return Mq2Status(
                unavailable_reason=reason,
                last_threshold_active=status.last_threshold_active,
                mq7=Mq7Status(unavailable_reason=reason, last_threshold_active=status.mq7.last_threshold_active),
            )
        return status

    def _publish(self, sequence, mq2, mq7):
        previous = self._status
        if mq2 is None:
            status = Mq2Status(unavailable_reason='ADC 采样故障',
                               last_threshold_active=previous.last_threshold_active)
        else:
            active, progress, mv, ppm = mq2
            status = Mq2Status(reading=Mq2Reading(mv, progress, ppm, active, adc_pin='PA3'),
                               last_threshold_active=active)
        if mq7 is None:
            reading = Mq7Status(unavailable_reason='ADC 采样故障',
                                last_threshold_active=previous.mq7.last_threshold_active)
        else:
            active, progress, mv, ppm = mq7
            reading = Mq7Status(mv, ppm, threshold_percent=progress, last_threshold_active=active)
        self._status = replace(status, mq7=reading)
        if sequence != self._sequence:
            self._sequence = sequence
            self._updated_at = time.monotonic()

    def _run(self):
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                snapshot = _read_snapshot(self._device)
            except OSError as exc:
                reason = {
                    errno.EACCES: 'I²C 设备权限不足',
                    errno.ENOENT: 'I²C 设备未启用',
                    errno.ENXIO: 'STM32 I²C 地址 0x42 无应答',
                    errno.EREMOTEIO: 'STM32 I²C 地址 0x42 无应答',
                }.get(exc.errno, 'I²C 读取失败')
                with self._lock:
                    self._error = reason
            except ValueError as exc:
                with self._lock:
                    self._error = str(exc)
            else:
                with self._lock:
                    self._publish(*snapshot)
                    self._error = ''
            self._stop.wait(max(0, _POLL_INTERVAL - (time.monotonic() - started)))
