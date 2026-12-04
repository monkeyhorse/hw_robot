"""Nonblocking reader for the STM32 MQ-2 telemetry."""

from dataclasses import dataclass
import importlib
import re


_FRAME = re.compile(rb'MQ2,(MONITORING|THRESHOLD),([0-9]{1,4}),([0-9]{1,3}),(NA|<300|[0-9]{1,5})')
_FAULT_FRAME = b'MQ2,ADC_FAULT'
_FRAME_TIMEOUT_S = 1.0
_RECONNECT_INTERVAL_S = 1.0
_MAX_FRAME_BYTES = 80


@dataclass(frozen=True)
class Mq2Reading:
    pa0_mv: int
    threshold_percent: int
    propane_ppm: int | None
    threshold_active: bool
    propane_below_range: bool = False


@dataclass(frozen=True)
class Mq2Status:
    reading: Mq2Reading | None = None
    unavailable_reason: str = ''
    last_threshold_active: bool = False


class Mq2SerialMonitor:
    def __init__(self, port_name: str):
        self._port_name = port_name
        try:
            self._serial = importlib.import_module('serial')
        except ImportError:
            self._serial = None
        self._port = None
        self._pending = b''
        self._next_open_at = 0.0
        self._received_at = None
        self._reading = None
        self._last_threshold_active = False

    def close(self):
        port, self._port = self._port, None
        self._pending = b''
        self._received_at = None
        self._reading = None
        if port is not None:
            try:
                port.close()
            except OSError:
                pass

    def poll(self, now: float) -> Mq2Status:
        if self._serial is None:
            return self._unavailable('缺少 pyserial')
        if self._port is None:
            if now < self._next_open_at:
                return self._unavailable('串口未连接')
            self._next_open_at = now + _RECONNECT_INTERVAL_S
            try:
                self._port = self._serial.Serial(self._port_name, 115200, timeout=0)
            except OSError:
                return self._unavailable('串口未连接')
        try:
            chunk = self._port.read(2048)
        except OSError:
            self.close()
            self._next_open_at = now + _RECONNECT_INTERVAL_S
            return self._unavailable('串口未连接')

        if chunk:
            self._consume(chunk, now)
        if self._received_at is None:
            return self._unavailable('等待 STM32 数据')
        if now - self._received_at >= _FRAME_TIMEOUT_S:
            return self._unavailable('串口数据超时')
        if self._reading is None:
            return self._unavailable('ADC 采样故障')
        return Mq2Status(reading=self._reading, last_threshold_active=self._last_threshold_active)

    def _unavailable(self, reason: str) -> Mq2Status:
        return Mq2Status(unavailable_reason=reason, last_threshold_active=self._last_threshold_active)

    def _consume(self, chunk: bytes, now: float):
        lines = (self._pending + chunk).split(b'\n')
        pending = lines.pop()
        # Invalidate an oversized partial line until its newline arrives.
        self._pending = pending if len(pending) <= _MAX_FRAME_BYTES else b'!'
        for line in lines:
            line = line.removesuffix(b'\r')
            if line == _FAULT_FRAME:
                self._received_at = now
                self._reading = None
                continue
            match = _FRAME.fullmatch(line)
            if match is None:
                continue
            state, pa0, percent_text, ppm = match.groups()
            percent = int(percent_text)
            if percent > 100:
                continue
            self._last_threshold_active = state == b'THRESHOLD'
            self._reading = Mq2Reading(int(pa0), percent, int(ppm) if ppm.isdigit() else None,
                                       self._last_threshold_active, propane_below_range=ppm == b'<300')
            self._received_at = now
