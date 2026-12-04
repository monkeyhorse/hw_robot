"""Nonblocking reader for the STM32 gas telemetry."""

from dataclasses import dataclass
import importlib
import re


_FRAME = re.compile(rb'MQ2,(MONITORING|THRESHOLD),([0-9]{1,4}),([0-9]{1,3}),(NA|<300|[0-9]{1,5})')
_FAULT_FRAME = b'MQ2,ADC_FAULT'
_FIXED_FRAME = re.compile(rb'(MQ[27]),([012]),([0-9]{4}|----),([0-9]{3}|---),([0-9]{5}|-----)')
_LEGACY_MQ7_FRAME = re.compile(rb'MQ7,([0-9]{1,4}),(NA|[0-9]{1,5})')
_FRAME_TIMEOUT_S = 3.0
_RECONNECT_INTERVAL_S = 1.0
_MAX_FRAME_BYTES = 80


@dataclass(frozen=True)
class Mq2Reading:
    pa0_mv: int
    threshold_percent: int
    propane_ppm: int | None
    threshold_active: bool
    propane_below_range: bool = False
    adc_pin: str = 'PA0'


@dataclass(frozen=True)
class Mq7Status:
    mv: int | None = None
    reference_ppm: int | None = None
    unavailable_reason: str = ''
    threshold_percent: int | None = None
    last_threshold_active: bool = False


@dataclass(frozen=True)
class Mq2Status:
    reading: Mq2Reading | None = None
    unavailable_reason: str = ''
    last_threshold_active: bool = False
    mq7: Mq7Status = Mq7Status(unavailable_reason='等待 STM32 数据')


class Mq2SerialMonitor:
    def __init__(self, port_name: str | None):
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
        self._mq7_received_at = None
        self._mq7 = Mq7Status(unavailable_reason='等待 STM32 数据')
        self._last_threshold_active = False

    def close(self):
        port, self._port = self._port, None
        self._pending = b''
        self._received_at = None
        self._reading = None
        self._mq7_received_at = None
        self._mq7 = self._mq7_unavailable('等待 STM32 数据')
        if port is not None:
            try:
                port.close()
            except OSError:
                pass

    def poll(self, now: float) -> Mq2Status:
        if not self._port_name:
            return self._unavailable('未配置 STM32 串口')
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
        mq7 = self._mq7
        if self._mq7_received_at is not None and now - self._mq7_received_at >= _FRAME_TIMEOUT_S:
            mq7 = self._mq7_unavailable('串口数据超时')
        if self._received_at is None:
            reason = '等待 STM32 数据'
        elif now - self._received_at >= _FRAME_TIMEOUT_S:
            reason = '串口数据超时'
        elif self._reading is None:
            reason = 'ADC 采样故障'
        else:
            return Mq2Status(reading=self._reading, last_threshold_active=self._last_threshold_active, mq7=mq7)
        return Mq2Status(unavailable_reason=reason, last_threshold_active=self._last_threshold_active, mq7=mq7)

    def _unavailable(self, reason: str) -> Mq2Status:
        return Mq2Status(unavailable_reason=reason, last_threshold_active=self._last_threshold_active,
                         mq7=self._mq7_unavailable(reason))

    def _mq7_unavailable(self, reason: str) -> Mq7Status:
        return Mq7Status(unavailable_reason=reason, last_threshold_active=self._mq7.last_threshold_active)

    def _consume(self, chunk: bytes, now: float):
        lines = (self._pending + chunk).split(b'\n')
        pending = lines.pop()
        # Invalidate an oversized partial line until its newline arrives.
        self._pending = pending if len(pending) <= _MAX_FRAME_BYTES else b'!'
        for line in lines:
            line = line.removesuffix(b'\r')
            fixed = _FIXED_FRAME.fullmatch(line)
            if fixed is not None:
                self._consume_fixed(*fixed.groups(), now)
                continue
            mq7 = _LEGACY_MQ7_FRAME.fullmatch(line)
            if mq7 is not None:
                mv, ppm = mq7.groups()
                self._mq7 = Mq7Status(int(mv), int(ppm) if ppm.isdigit() else None)
                self._mq7_received_at = now
                continue
            if line == b'MQ7,ADC_FAULT':
                self._mq7 = self._mq7_unavailable('ADC 采样故障')
                self._mq7_received_at = now
                continue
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

    def _consume_fixed(self, sensor: bytes, state: bytes, mv: bytes, percent: bytes, ppm: bytes, now: float):
        if state == b'2':
            if (mv, percent, ppm) != (b'----', b'---', b'-----'):
                return
            if sensor == b'MQ2':
                self._reading = None
                self._received_at = now
            else:
                self._mq7 = self._mq7_unavailable('ADC 采样故障')
                self._mq7_received_at = now
            return
        if not mv.isdigit() or int(mv) > 3300:
            return
        ppm_value = int(ppm) if ppm.isdigit() else None
        threshold_percent = int(percent) if percent.isdigit() else None
        if threshold_percent is not None and threshold_percent > 100:
            return
        if sensor == b'MQ2' and threshold_percent is not None:
            self._last_threshold_active = state == b'1'
            self._reading = Mq2Reading(int(mv), threshold_percent, ppm_value, self._last_threshold_active,
                                       adc_pin='PA3')
            self._received_at = now
        elif sensor == b'MQ7' and (threshold_percent is not None or state == b'0'):
            self._mq7 = Mq7Status(int(mv), ppm_value, threshold_percent=threshold_percent,
                                  last_threshold_active=state == b'1')
            self._mq7_received_at = now
