"""Manage a field SLAM session without running navigation on the same serial ports."""

import argparse
from contextlib import contextmanager, nullcontext
from math import hypot, isfinite, remainder, tau
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, mkdtemp
from threading import Event
from time import monotonic, sleep


from .motion_interlock import claim_motion
WORKSPACE = Path.home() / "hec_extension_20261123"
CONSOLE = Path(__file__).resolve().parents[1]
RECORDS = WORKSPACE / "Intermediate_file/homeguard_site_mapping"
OUTPUT = WORKSPACE / "output"
SESSION = RECORDS / "session.json"
PROFILE = CONSOLE / "map_profile.sh"
POINTS = Path.home() / "homeguard/inspection_points.json"
MAPPER = "homeguard-site-mapping.service"
VIEW = "homeguard-site-mapping-rviz.service"
KEYBOARD = "homeguard-site-mapping-keyboard.scope"
SWITCH = "homeguard-site-map-switch.service"
GUI = "homeguard-joint-console-phase2.service"
DRIVING = ("homeguard-live-navigation.service", "homeguard-live-velocity.service",
           "homeguard-live-localization.service", "homeguard-phase1-odom-tf.service")
ROS = 'source /opt/ros/humble/setup.bash && source "$HOME/wheeltec_ros2/install/setup.bash" && exec "$@"'
PYTHON = "/usr/bin/python3"


def in_progress():
    return SESSION.is_file()


def session():
    try:
        return json.loads(SESSION.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def atomic_text(path, contents):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        stream.write(contents)
    try:
        pending.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o644)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def write_session(data):
    atomic_text(SESSION, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@contextmanager
def operation_lock(*, wait=False):
    import fcntl

    RECORDS.mkdir(parents=True, exist_ok=True)
    with (RECORDS / "operation.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("另一项地图操作正在进行") from error
        yield


def run(*args, timeout=20):
    completed = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if completed.returncode:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(detail or f"{args[0]} 退出码 {completed.returncode}")
    return completed.stdout.strip()


def active(unit):
    return subprocess.run(("systemctl", "--user", "is-active", "--quiet", unit),
                          timeout=6, check=False).returncode == 0


def stop(*units):
    for unit in units:
        if active(unit):
            run("systemctl", "--user", "stop", unit, timeout=35)


def close_console_for_switch():
    if not active(GUI):
        return
    # Qt handles SIGTERM and stops the Astra launch it owns before exiting.
    run("systemctl", "--user", "kill", "--kill-who=main", "--signal=SIGTERM", GUI)
    deadline = monotonic() + 30
    while monotonic() < deadline:
        state = run("systemctl", "--user", "show", GUI, "-p", "ActiveState", "--value", timeout=3)
        if state in ("inactive", "failed"):
            return
        sleep(0.25)
    raise RuntimeError("联合控制台未能正常退出，地图切换已暂停")


def start_unit(unit, *command):
    variables = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY",
                 "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "QT_QPA_PLATFORM") if key in os.environ}
    variables.update(ROS_DOMAIN_ID="42", ROS_LOCALHOST_ONLY="1", PYTHONDONTWRITEBYTECODE="1",
                     PYTHONPATH=str(CONSOLE))
    run("systemd-run", "--user", "--collect", f"--unit={unit}",
        *(f"--setenv={key}={value}" for key, value in variables.items()),
        "/bin/bash", "-c", ROS, "_", *command)


def validate_name(name):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", name):
        raise RuntimeError("地图名以英文字母开头，最多 48 字符，可用字母、数字和下划线")


def saved_map_pose(name):
    import yaml

    validate_name(name)
    directory = OUTPUT / name
    try:
        metadata = yaml.safe_load((directory / f"{name}.yaml").read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise RuntimeError(f"{name} 的地图 YAML 无法解析") from error
    if (not isinstance(metadata, dict) or metadata.get("image") != f"{name}.pgm"
            or not (directory / metadata["image"]).is_file()):
        raise RuntimeError(f"{name} 的地图文件不完整")
    data = json.loads((directory / "parking_pose.json").read_text(encoding="utf-8"))
    pose = data.get("pose") if isinstance(data, dict) else None
    if (not isinstance(pose, list) or data.get("map") != name or len(pose) != 3
            or any(type(value) not in (int, float) or not isfinite(value) for value in pose)):
        raise RuntimeError(f"{name} 的停车位姿无效")
    return tuple(pose)


def saved_maps():
    maps = {}
    if OUTPUT.is_dir():
        for directory in sorted(OUTPUT.iterdir()):
            if not directory.is_dir() or directory.is_symlink():
                continue
            try:
                maps[directory.name] = saved_map_pose(directory.name)
            except (OSError, RuntimeError, ValueError):
                continue
    return maps


def parked_pose(*, mapping=False, require_map=True):
    from action_msgs.msg import GoalStatus, GoalStatusArray
    from rclpy.qos import DurabilityPolicy, QoSProfile
    from .phase2_nav import Navigation

    nav = Navigation(Event(), lambda *_args, **_kw: None)
    busy = {}
    active_states = {GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING}
    qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
    try:
        for name in ("navigate_to_pose", "follow_path", "backup", "homeguard_rviz/navigate_to_pose",
                     "homeguard_rviz/navigate_through_poses", "homeguard_rviz/follow_waypoints"):
            nav.node.create_subscription(
                GoalStatusArray, f"/{name}/_action/status",
                lambda msg, key=name: busy.update({key: any(s.status in active_states for s in msg.status_list)}),
                qos,
            )
        if mapping:
            nav._wait(lambda: any(info.node_name == "slam_toolbox" for info in
                                  nav.node.get_publishers_info_by_topic("/map")),
                      12, "等待 SLAM Toolbox 发布地图")
        if require_map:
            pose = nav.wait_stopped().pose
        else:
            start = 0

            def still():
                nonlocal start
                if nav.odom is None:
                    return False
                stamp, linear, angular = nav.odom
                now = nav.node.get_clock().now().nanoseconds
                if (not 0 <= now - stamp <= 4e8 or not isfinite(linear) or not isfinite(angular)
                        or max(abs(linear), abs(angular)) > 0.01):
                    start = 0
                    return False
                start = start or stamp
                return stamp - start >= 6e8

            nav._wait(still, 8, "未确认新鲜轮速停稳，暂时无法切出导航")
            pose = ()
        if any(busy.values()) or any(nav.active_goals.values()) or not all(isfinite(value) for value in pose):
            raise RuntimeError("还有导航目标在执行，或停车位姿无效")
        return pose
    finally:
        nav.close()


def same_pose(first, second):
    return (hypot(first[0]-second[0], first[1]-second[1]) <= 0.04
            and abs(remainder(first[2]-second[2], tau)) <= 0.07)


def require_session():
    data = session()
    if data is None:
        raise RuntimeError("请先启动现场建图")
    return data


def open_view():
    name = require_session()["name"]
    if not active(MAPPER):
        raise RuntimeError("当前没有运行中的建图服务")
    if not active(VIEW):
        template = WORKSPACE / "src/map1128toolbox/map1128toolbox.rviz"
        path = RECORDS / "mapping.rviz"
        atomic_text(path, template.read_text().replace("map1128toolbox (live)", name + " (live)"))
        start_unit(VIEW, "rviz2", "-d", str(path), "-t", "HOMEGUARD 现场建图")


def start_mapping(name):
    validate_name(name)
    destination = OUTPUT / name
    if destination.exists() or destination.is_symlink():
        raise RuntimeError(f"已有同名地图 {destination}")
    previous = session()
    if active(MAPPER) or (previous and (previous["name"] != name or previous["saved"])):
        raise RuntimeError("已有建图会话，请从当前会话继续")
    write_session({"name": name, "pose": None, "saved": False})
    try:
        if any(active(unit) for unit in DRIVING):
            parked_pose(require_map=False)
    except Exception:
        if previous is None:
            SESSION.unlink(missing_ok=True)
        raise
    stop(*DRIVING)
    start_unit(MAPPER, "ros2", "launch", str(WORKSPACE / "src/map1128toolbox/map1128toolbox.launch.py"),
               f"map_name:={name}")
    parked_pose(mapping=True)
    data = require_session()
    data["mapping_ready"] = True
    write_session(data)
    open_view()
    print("现场建图已启动。看建图 RViz，打开键盘遥控后低速扫描现场。")


def open_keyboard():
    data = require_session()
    if data["saved"] or not data.get("mapping_ready") or not active(MAPPER):
        raise RuntimeError("建图就绪后才能打开键盘遥控")
    if active(KEYBOARD):
        raise RuntimeError("建图遥控终端已打开")
    subprocess.Popen(("gnome-terminal", "--wait", "--title=HOMEGUARD 建图遥控", "--",
                      "systemd-run", "--user", "--scope", "--unit=homeguard-site-mapping-keyboard",
                      "/bin/bash", "-c", ROS, "_", "env", "ROS_DOMAIN_ID=42", "ROS_LOCALHOST_ONLY=1",
                      "ros2", "run", "wheeltec_robot_keyboard", "wheeltec_keyboard"),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    print("已打开遥控终端。完成后按 k 或空格停车，再回到控制台记录停车位姿。")


def record_parking():
    data = require_session()
    if data["saved"] or not active(MAPPER):
        raise RuntimeError("记录位姿需要一份正在建图的地图")
    parked_pose(mapping=True)
    stop(KEYBOARD)
    data["pose"] = parked_pose(mapping=True)
    write_session(data)
    x, y, yaw = data["pose"]
    print(f"停车位姿已记录：x={x:.4f} m，y={y:.4f} m，yaw={yaw:.4f} rad")


def save_map():
    import yaml

    data = require_session()
    if data["saved"] or data["pose"] is None:
        raise RuntimeError("请先记录停车位姿")
    if not active(MAPPER):
        raise RuntimeError("保存需要 SLAM Toolbox 仍在运行")
    if not same_pose(data["pose"], parked_pose(mapping=True)):
        raise RuntimeError("车体或地图位姿已变化，请重新记录停车位姿")
    stop(KEYBOARD)
    name = data["name"]
    destination = OUTPUT / name
    if not data.get("saving") or not destination.is_dir():
        if destination.exists() or destination.is_symlink():
            raise RuntimeError(f"已有同名地图 {destination}")
        data["saving"] = True
        write_session(data)
        run("bash", str(WORKSPACE / "Intermediate_file/map1124_toolbox/save_map1124_toolbox.sh"),
            str(WORKSPACE), name, timeout=180)
    path = destination / f"{name}.yaml"
    cfg = yaml.safe_load(path.read_text())
    if cfg.get("image") != f"{name}.pgm" or cfg.get("mode") != "trinary" or cfg.get("negate") != 0:
        raise RuntimeError("保存的地图与三值 PGM 配置不一致")
    for ext in ("pgm", "posegraph", "data"):
        if not (destination / f"{name}.{ext}").stat().st_size:
            raise RuntimeError(f"地图文件为空：{name}.{ext}")
    cfg["free_thresh"] = 0.19
    atomic_text(path, yaml.safe_dump(cfg, sort_keys=False))
    atomic_text(destination / "parking_pose.json", json.dumps({"map": name, "pose": data["pose"]}) + "\n")
    data.pop("saving", None)
    data["saved"] = True
    write_session(data)
    print(f"新地图和停车位姿已保存到 {destination}")


def archive_and_select(data):
    name = data["name"]
    validate_name(name)
    cfg = OUTPUT / name / f"{name}.yaml"
    if not cfg.is_file() or not (cfg.parent / "parking_pose.json").is_file():
        raise RuntimeError("新地图文件或停车位姿不完整")
    old_profile = PROFILE.read_text(encoding="utf-8")
    selected = re.search(r"^HOMEGUARD_MAP_NAME=([A-Za-z0-9_]+)$", old_profile, re.MULTILINE)
    if not selected:
        raise RuntimeError("现有地图配置的名称格式无法识别")
    x, y, yaw = data["pose"]
    if not all(isfinite(value) for value in (x, y, yaw)):
        raise RuntimeError("停车位姿数值无效")
    updated = re.sub(r"^HOMEGUARD_MAP_NAME=.*$", f"HOMEGUARD_MAP_NAME={name}", old_profile, count=1, flags=re.MULTILINE)
    updated, replaced = re.subn(r"^HOMEGUARD_MAP_PARKING_POSE=.*$",
                               f"HOMEGUARD_MAP_PARKING_POSE='{x:.8f} {y:.8f} {yaw:.8f}'",
                               updated, count=1, flags=re.MULTILINE)
    if not replaced:
        raise RuntimeError("现有地图配置缺少停车位姿")
    archives = RECORDS / "archives"
    archives.mkdir(exist_ok=True)
    backup = Path(mkdtemp(prefix=selected[1]+"_", dir=archives))
    shutil.copy2(PROFILE, backup / PROFILE.name)
    if POINTS.is_file():
        shutil.copy2(POINTS, backup / POINTS.name)
    atomic_text(PROFILE, updated)
    return backup


def schedule_switch():
    data = require_session()
    if not data["saved"]:
        raise RuntimeError("请先保存新地图")
    if active(SWITCH):
        raise RuntimeError("地图切换正在进行")
    data.pop("error", None)
    write_session(data)
    start_unit(SWITCH, PYTHON, "-B", "-m", "homeguard_phase1.site_mapping", "apply")
    print("正在切换地图。控制台会重新打开，请等原生 RViz 显示新地图。")


def schedule_existing_map(name):
    if in_progress() or active(MAPPER) or active(SWITCH):
        raise RuntimeError("请先完成当前建图或切图")
    write_session({"name": name, "pose": saved_map_pose(name), "saved": True, "existing": True})
    try:
        schedule_switch()
    except Exception:
        SESSION.unlink(missing_ok=True)
        raise


def apply_switch():
    data = require_session()
    if not data["saved"]:
        raise RuntimeError("请先保存新地图")
    if data.get("existing"):
        if active(MAPPER) or tuple(data["pose"]) != saved_map_pose(data["name"]):
            raise RuntimeError("建图状态或现有地图的停车位姿已变化，请重新选择")
        if any(active(unit) for unit in DRIVING):
            parked_pose(require_map=False)
    elif active(MAPPER) and not same_pose(data["pose"], parked_pose(mapping=True)):
        raise RuntimeError("请把车摆回已记录的停车位置和朝向，再加载新地图")
    stop(KEYBOARD)
    close_console_for_switch()
    selected = False
    try:
        stop(VIEW, MAPPER)
        stop(*DRIVING)
        for unit in (MAPPER, *DRIVING):
            state = run("systemctl", "--user", "show", unit, "-p", "ActiveState", "--value")
            if state not in ("inactive", "failed"):
                raise RuntimeError(f"{unit} 仍为 {state}，保留原地图")
        backup = archive_and_select(data)
        selected = True
        print(f"旧地图配置和巡检点备份：{backup}", flush=True)
        SESSION.unlink()
        output = run("env", "HOMEGUARD_SITE_OPEN_RVIZ=1", str(CONSOLE / "open_phase2.sh"), timeout=200)
        print(output, flush=True)
        if not all(active(unit) for unit in (DRIVING[0], DRIVING[2], GUI)):
            detail = next((line for line in output.splitlines() if line.startswith("HOMEGUARD_STARTUP_WAIT ")), "")
            raise RuntimeError(detail.removeprefix("HOMEGUARD_STARTUP_WAIT ") or "定位、导航或控制台服务未全部启动")
    except Exception as error:
        stage = "新地图已选定，实车服务未就绪" if selected else "保留原地图，未提交新配置"
        data["error"] = f"{stage}，请检查后重试。{error}"
        write_session(data)
        run(str(CONSOLE / "open_phase2.sh"), timeout=25)
        raise


def cancel_mapping():
    data = require_session()
    if active(MAPPER):
        parked_pose(mapping=True)
    stop(KEYBOARD, VIEW, MAPPER)
    SESSION.unlink()
    saved = OUTPUT / data["name"]
    print(f"建图已结束。现有地图配置保留。{'已保存地图仍在 ' + str(saved) if saved.exists() else ''}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "view", "keyboard", "record", "save", "switch",
                                           "switch-existing", "apply", "cancel"))
    parser.add_argument("name", nargs="?")
    args = parser.parse_args()
    actions = {"start": lambda: start_mapping(args.name or ""), "view": open_view, "keyboard": open_keyboard,
               "record": record_parking, "save": save_map, "switch": schedule_switch,
               "switch-existing": lambda: schedule_existing_map(args.name or ""),
               "apply": apply_switch, "cancel": cancel_mapping}
    try:
        takes_motion = args.action in ("start", "switch-existing", "apply")
        with operation_lock(wait=args.action == "apply"), claim_motion() if takes_motion else nullcontext():
            actions[args.action]()
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        if args.action == "apply" and (data := session()) is not None and "error" not in data:
            data["error"] = str(error)
            write_session(data)
        print(str(error), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
