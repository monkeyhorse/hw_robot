"""Feed verified S100 wheel telemetry to the installed driver through a one-way serial relay."""

import fcntl
import os
from pathlib import Path
import select
import signal
import subprocess
import termios
from time import monotonic
import tty


CONTROLLER = "/dev/wheeltec_controller"


def configure_source(fd):
    tty.setraw(fd)
    settings = termios.tcgetattr(fd)
    settings[2] = (settings[2] | termios.CLOCAL | termios.CREAD) & ~termios.HUPCL
    settings[4] = settings[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, settings)


def start_driver(slave):
    params = {
        "usart_port_name": slave,
        "serial_baud_rate": 115200,
        "robot_frame_id": "base_footprint",
        "odom_frame_id": "odom_combined",
        "cmd_vel": "cmd_vel",
        "akm_cmd_vel": "none",
        "product_number": 0,
        "odom_x_scale": 1.0,
        "odom_y_scale": 1.0,
        "odom_z_scale_positive": 1.0,
        "odom_z_scale_negative": 1.0,
    }
    args = ["ros2", "run", "turn_on_wheeltec_robot", "wheeltec_robot_node", "--ros-args"]
    for name, value in params.items():
        args.extend(("-p", f"{name}:={value}"))
    for name in ("cmd_vel", "red_vel", "robot_recharge_flag", "/set_charge"):
        args.extend(("-r", f"{name}:=/homeguard_readonly/blocked/{Path(name).name}"))
    return subprocess.Popen(args, start_new_session=True)


def stop_driver(process):
    if process.poll() is not None:
        return
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
            process.wait(timeout=2)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


def relay(source, master, process, stopping):
    pending = bytearray()
    received = forwarded = discarded = 0
    next_report = monotonic() + 5
    while not stopping[0]:
        if process.poll() is not None:
            raise RuntimeError(f"S100 driver exited ({process.returncode})")
        inputs = (source, master) if len(pending) < 65536 else (master,)
        ready, writable, _ = select.select(inputs, (master,) if pending else (), (), 0.2)
        if source in ready:
            chunk = os.read(source, 4096)
            if not chunk:
                raise RuntimeError("S100 controller disconnected")
            received += len(chunk)
            pending.extend(chunk)
        if master in ready:
            discarded += len(os.read(master, 4096))
        if writable:
            count = os.write(master, pending)
            forwarded += count
            del pending[:count]
        if monotonic() >= next_report:
            print(f"S100 read-only relay: controller_rx={received}, driver_rx={forwarded}, "
                  f"driver_tx_discarded={discarded}", flush=True)
            next_report = monotonic() + 30


def main():
    stopping = [False]

    def stop(*_):
        stopping[0] = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    source = os.open(CONTROLLER, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        if fcntl.fcntl(source, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY:
            raise RuntimeError("Controller descriptor must be read-only")
        configure_source(source)
        master, slave = os.openpty()
        try:
            tty.setraw(slave)
            os.set_blocking(master, False)
            port = os.ttyname(slave)
            print(f"S100 controller open O_RDONLY, installed driver uses {port}", flush=True)
            process = start_driver(port)
            try:
                relay(source, master, process, stopping)
            finally:
                stop_driver(process)
        finally:
            os.close(slave)
            os.close(master)
    finally:
        os.close(source)


if __name__ == "__main__":
    main()
