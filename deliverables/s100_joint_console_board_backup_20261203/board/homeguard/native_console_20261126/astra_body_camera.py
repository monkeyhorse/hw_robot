"""Coordinate temporary Astra access between the RGB console and voice body tracking."""
from contextlib import contextmanager
from fcntl import LOCK_EX, LOCK_NB, LOCK_SH, flock
import os
from pathlib import Path
import subprocess
import sys


LEASE = Path(f'/run/user/{os.getuid()}') / 'homeguard-astra-body.lock'
BODY_SERVICE = 's100-voice-body.service'
BODY_SCRIPT = Path.home() / 's100_llm_ws/bin/body-perception'


def body_camera_requested():
    """Let the RGB driver yield while the voice process holds the camera lease."""
    with LEASE.open('a+b') as handle:
        try:
            flock(handle, LOCK_SH | LOCK_NB)
        except BlockingIOError:
            return True
    return False


def body_service_running():
    return subprocess.run(['systemctl', '--user', 'is-active', '--quiet', BODY_SERVICE],
                          timeout=3, check=False).returncode == 0


@contextmanager
def use_body_camera():
    with LEASE.open('a+b') as handle:
        try:
            flock(handle, LOCK_EX | LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('相机正在切换，请稍后再试') from error
        started_here = False
        try:
            if not body_service_running():
                started_here = True
                result = subprocess.run([BODY_SCRIPT, 'auto'], stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, timeout=28)
                if result.returncode:
                    message = result.stdout.strip().splitlines()
                    raise RuntimeError(message[-1] if message else '人体骨架服务启动失败')
                if not body_service_running():
                    raise RuntimeError('人体骨架服务未保持运行')
            yield
        except subprocess.TimeoutExpired as error:
            raise RuntimeError('等待相机切换超时') from error
        except OSError as error:
            raise RuntimeError(f'无法切换人体骨架相机：{error}') from error
        finally:
            if started_here:
                try:
                    subprocess.run([BODY_SCRIPT, 'stop'], timeout=10, check=True,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                except (OSError, subprocess.SubprocessError) as error:
                    print(f'恢复相机时未能结束骨架服务：{error}', file=sys.stderr, flush=True)
