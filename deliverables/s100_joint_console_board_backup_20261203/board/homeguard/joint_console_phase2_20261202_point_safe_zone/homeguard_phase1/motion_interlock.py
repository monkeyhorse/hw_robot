"""Mutual exclusion for chassis-motion owners running under the Homeguard user."""

import os
from contextlib import contextmanager
from pathlib import Path


BUSY_MESSAGE = "另一个控制端占用运动权限，请先停止并等待停稳"


def try_claim_motion():
    """Return an exclusive claim or None while another owner holds it."""
    from fcntl import LOCK_EX, LOCK_NB, flock

    path = Path(f"/run/user/{os.getuid()}") / "homeguard-motion.lock"
    handle = path.open("ab")
    try:
        flock(handle.fileno(), LOCK_EX | LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    except BaseException:
        handle.close()
        raise
    return handle


def release_motion(handle):
    if handle is not None:
        handle.close()


def motion_busy():
    """Report availability for display. Callers still need to acquire at start."""
    try:
        handle = try_claim_motion()
    except OSError:
        return True
    release_motion(handle)
    return handle is None


@contextmanager
def claim_motion():
    try:
        handle = try_claim_motion()
    except OSError as error:
        raise RuntimeError("运动权限暂不可用") from error
    if handle is None:
        raise RuntimeError(BUSY_MESSAGE)
    try:
        yield
    finally:
        release_motion(handle)
