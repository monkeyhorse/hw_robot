"""Sequence and bound phone presses before passing them to the existing drive bridge."""

import re
from collections import OrderedDict
from dataclasses import dataclass
from math import isfinite
from secrets import compare_digest, token_hex


LEASE_SECONDS = .32
PREVIEW_SECONDS = .65
RENEW_MS = 100
PRESS_ID = re.compile(r"[a-f0-9]{32}")
DIRECTIONS = {"forward": (1, 0), "left": (0, 1), "right": (0, -1)}
SPEED_PROFILE = "forward10-20-30"
FORWARD_SPEEDS = {"forward10": (.10, 0.), "forward20": (.20, 0.), "forward30": (.30, 0.)}
TURN_SPEEDS = {"slow": (0., .16), "medium": (0., .24), "fast": (0., .32)}
SPEEDS = {**FORWARD_SPEEDS, **TURN_SPEEDS}
SPEED_IDS_BY_DIRECTION = {"forward": tuple(FORWARD_SPEEDS), "left": tuple(TURN_SPEEDS), "right": tuple(TURN_SPEEDS)}


def fresh_preview(now, stamp):
    return type(stamp) is float and isfinite(stamp) and 0 <= now - stamp < PREVIEW_SECONDS


@dataclass
class MobilePress:
    ident: str
    owner: str
    direction: str
    speed: str
    lease: str
    deadline: float
    preview_at: float
    seq: int = 0

    def reply(self):
        return {"ok": True, "id": self.ident, "lease": self.lease, "seq": self.seq,
                "lease_ms": round(LEASE_SECONDS * 1000), "speed_profile": SPEED_PROFILE}


class MobileDrive:
    """Access under the existing Vehicle lock, alongside family remote driving."""

    def __init__(self):
        self.press = None
        self.ended = OrderedDict()

    def remember_ended(self, ident, now):
        self.ended[ident] = now
        self.ended.move_to_end(ident)
        if len(self.ended) > 4096:
            self.ended.popitem(last=False)

    def retire(self, now):
        if self.press is not None:
            self.remember_ended(self.press.ident, now)
            self.press = None

    def check(self, now, ready):
        press = self.press
        if press is not None and (now >= press.deadline or not fresh_preview(now, press.preview_at) or not ready):
            self.retire(now)

    @staticmethod
    def reject(reason, status=409):
        return status, {"ok": False, "reason": reason}

    def command(self, data, now, ready, family_busy):
        phase, ident = data.get("phase"), data.get("id")
        owner = data.get("owner")
        if (not isinstance(ident, str) or not PRESS_ID.fullmatch(ident)
                or not isinstance(owner, str) or not 0 < len(owner) <= 96):
            return self.reject("invalid_command", 400)
        self.check(now, ready)
        press = self.press
        if phase in ("claim", "release"):
            while self.ended and now - next(iter(self.ended.values())) >= 60:
                self.ended.popitem(last=False)
        if phase == "release":
            if press is not None and press.ident == ident:
                if press.owner != owner:
                    return self.reject("controller_busy")
                self.retire(now)
            else:
                self.remember_ended(ident, now)
            return 200, {"ok": True, "id": ident}
        preview_at = data.get("preview_at")
        if phase == "claim":
            direction, speed = data.get("direction"), data.get("speed")
            if data.get("speed_profile") != SPEED_PROFILE:
                return self.reject("speed_profile_mismatch")
            if not isinstance(direction, str) or direction not in DIRECTIONS or not isinstance(speed, str):
                return self.reject("invalid_command", 400)
            if speed not in SPEED_IDS_BY_DIRECTION[direction]:
                return self.reject("invalid_speed_for_direction", 400)
            if press is not None and press.ident == ident and press.owner == owner:
                if (press.direction, press.speed) != (direction, speed):
                    return self.reject("claim_conflict")
                return 200, press.reply()
            if ident in self.ended:
                return self.reject("press_ended")
            if press is not None or family_busy:
                self.remember_ended(ident, now)
                return self.reject("controller_busy")
            if not ready or not fresh_preview(now, preview_at):
                self.remember_ended(ident, now)
                return self.reject("interlock" if not ready else "preview_required")
            self.press = MobilePress(ident, owner, direction, speed, token_hex(16), now + LEASE_SECONDS, preview_at)
            return 200, self.press.reply()
        if phase != "hold":
            return self.reject("invalid_command", 400)
        lease, seq = data.get("lease"), data.get("seq")
        if not isinstance(lease, str) or not PRESS_ID.fullmatch(lease) or type(seq) is not int or not 1 <= seq < 2**31:
            return self.reject("invalid_command", 400)
        if press is None or (press.ident, press.owner) != (ident, owner) or not compare_digest(press.lease, lease):
            return self.reject("press_ended")
        if seq != press.seq + 1:
            return self.reject("out_of_order")
        if not fresh_preview(now, preview_at):
            self.retire(now)
            return self.reject("preview_required")
        press.seq = seq
        press.deadline = now + LEASE_SECONDS
        press.preview_at = preview_at
        return 200, press.reply()
