"""Run a supervised inspection and report the checks at each observation pose."""

from datetime import datetime
from hashlib import sha256
from html import escape
import json
import math
import os
from pathlib import Path
from time import monotonic
from uuid import uuid4

import cv2
import numpy as np
from ament_index_python.packages import get_package_share_directory
from cv_bridge import CvBridge
from reporting.event_log import append_jsonl
from rgb_stream import RESOLUTIONS, format_rgb, sensor_profile
import run_model
from vision_modes import VisionModes

from .inspection_points import (EXPECTED_STATES, STATE_LABELS, TARGET_LABELS, available_models,
                                detector_selection, validate_checks, validate_waypoints)
from .inspection_vision import TARGET_DETECTIONS, WINDOW_SECONDS, decide, face_result_text
from .mission_outcome import STOP_WARNING, motion_outcome
from .moving_faces import MovingFaces, ROUTE_FACE_PROFILE, ROUTE_FACE_RESOLUTION
from .phase2_nav import (CaptureTimeout, Navigation, NavigationError, PARKING,
                         THROUGH_POSES_TREE, verify_goal_heading)
from .return_route import return_legs, write_forward_return_tree


DEFAULT_MAP = Path.home() / "hec_extension_20261123/output/map1124_toolbox/map1124_toolbox.yaml"
MAP = Path(os.environ.get("HOMEGUARD_MAP_YAML", DEFAULT_MAP))
RELEASE = Path(os.environ.get("HOMEGUARD_RELEASE", Path.home() / "homeguard/current"))
MISSIONS = Path.home() / "homeguard/missions"
RETURN_PROFILES = {"direct": "直接规划回停车位", "waypoints": "按去程途径点倒序返程"}


def default_return_profile():
    return os.environ.get("HOMEGUARD_PHASE2_RETURN_PROFILE", "waypoints")


def return_profile_text(profile, requested):
    if requested == "waypoints" and profile == "direct":
        return "没有去程中间途径点，直接规划回停车位"
    return RETURN_PROFILES.get(profile, "")


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def save_jpg(path, image):
    ok, data = cv2.imencode(".jpg", image)
    if not ok:
        raise OSError(f"未能编码 {path.name}")
    pending = path.with_suffix(".tmp")
    pending.write_bytes(data.tobytes())
    pending.replace(path)


def observation(image, response, kind, expected, directory, evidence_path, verdict=None):
    if response.get("error") and verdict is None:
        raise RuntimeError(response["error"])
    marked = image.copy()
    height, width = image.shape[:2]
    hits = []
    labels = TARGET_DETECTIONS.get(kind, {f"{kind}_{state}" for state in EXPECTED_STATES[kind]})
    for item in response["detections"]:
        label = item["label"]
        if label not in labels:
            continue
        confidence = float(item["confidence"])
        bounds = [float(value) for value in item["box"]]
        if len(bounds) != 4 or not all(map(math.isfinite, (*bounds, confidence))):
            continue
        x1, y1, x2, y2 = bounds
        if x2 <= x1 or y2 <= y1:
            continue
        hit = {"label": label, "confidence": confidence, "box": bounds}
        for field in ("identity", "fall", "linked_name"):
            if field in item:
                hit[field] = item[field]
        if kind == "face" and item.get("identity") == "registered" and item.get("name"):
            hit["name"] = item["name"]
        hits.append(hit)
        a = (int(x1 * width), int(y1 * height))
        b = (int(x2 * width), int(y2 * height))
        cv2.rectangle(marked, a, b, (90, 230, 150), 2)
        box_text = (f"Face {len(hits)} {item.get('identity', 'unclear')}" if kind == "face"
                    else f"{item.get('fall', label)} {confidence:.0%}" if kind == "pose"
                    else f"{label} {confidence:.0%}")
        cv2.putText(marked, box_text, (a[0], max(16, a[1] - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (90, 230, 150), 2)
    if kind == "pose":
        for name, polygon in response.get("pose_regions", {}).items():
            points = (np.asarray(polygon) * (width, height)).astype(np.int32)
            cv2.polylines(marked, [points], True, (110, 218, 74) if name == "bed" else (248, 189, 56), 2)
    if verdict is None:
        observed = {item["label"] for item in hits}
        state = next(iter(observed)).rsplit("_", 1)[1] if len(observed) == 1 else None
        status = "INDETERMINATE" if state is None else "NORMAL" if state == expected else "ABNORMAL"
        details = {}
    else:
        state, status = verdict.state, verdict.status
        details = {"observation_reason": verdict.reason}
        if kind == "pose":
            details["pose_view_calibrated"] = bool(response.get("pose_view_calibrated"))
    evidence = directory / evidence_path
    evidence.mkdir(parents=True)
    save_jpg(evidence / "original.jpg", image)
    save_jpg(evidence / "marked.jpg", marked)
    return dict(status=status, observed=state, detections=hits, inference_ms=response.get("total_ms"),
                evidence={"original": f"{evidence_path}/original.jpg", "marked": f"{evidence_path}/marked.jpg"},
                **details)


def format_inspection_rgb(raw, profile, *, shared_rgb=False):
    if shared_rgb and profile[:2] == (640, 480):
        full = format_rgb(raw, ROUTE_FACE_PROFILE)
        return None if full is None else cv2.resize(full, profile[:2], interpolation=cv2.INTER_AREA)
    return format_rgb(raw, profile)


def captured_sample(navigation, stopped, bridge, profile, detector, kind, target_yaw, shared_rgb, map_id=None, **capture_options):
    frame, pose = navigation.capture(stopped, **capture_options)
    if target_yaw is not None:
        verify_goal_heading(pose[2], target_yaw)
    stamp = frame.header.stamp.sec * 10**9 + frame.header.stamp.nanosec

    def infer():
        image = format_inspection_rgb(bridge.imgmsg_to_cv2(frame, "bgr8"), profile, shared_rgb=shared_rgb)
        if image is None or (image.shape[1], image.shape[0]) != profile[:2]:
            raise NavigationError("采集帧与巡检对象的 RGB 档位不匹配")
        if kind == "face":
            detector.model.cache.clear()
        if kind == "pose":
            return image, detector.infer(image, pose_context=(map_id, pose),
                                         observation_time=stamp / 1e9)
        return image, detector.infer(image)

    image, response = navigation.while_receiving(infer)
    return image, pose, stamp, response


def capture_check(navigation, stopped, bridge, profile, detector, kind, *, target_yaw=None, shared_rgb=False,
                  preview=None, map_id=None):
    if kind == "pose":
        with detector.lock:
            tracker = detector.fall_tracker
            detector.fall_tracker = type(tracker)(tracker.confidence)
    sample = captured_sample(navigation, stopped, bridge, profile, detector, kind, target_yaw, shared_rgb,
                             map_id=map_id)
    if preview is not None:
        preview(sample[0], sample[3])
    if kind not in WINDOW_SECONDS:
        return sample, None, 1
    deadline = monotonic() + WINDOW_SECONDS[kind]
    samples = [sample]
    while (remaining := deadline - monotonic()) > .03:
        try:
            sample = captured_sample(navigation, stopped, bridge, profile, detector, kind, target_yaw,
                                     shared_rgb, map_id=map_id, after_ns=samples[-1][2] + 200_000_000, timeout=remaining)
        except CaptureTimeout:
            break
        if preview is not None:
            preview(sample[0], sample[3])
        samples.append(sample)
    verdict = decide(kind, [sample[3] for sample in samples])
    return samples[verdict.sample], verdict, len(samples)


def write_report(directory, summary, events):
    labels = {"NORMAL": "正常", "ABNORMAL": "异常", "INDETERMINATE": "无法确认",
              "NOT_CHECKED": "未检查", "COMPLETED": "已完成", "FAILED": "未完成",
              "CANCELLED": "已取消", "SUCCEEDED": "已返位停稳", "NOT_STARTED": "未开始",
              "NOT_VISITED": "未到访"}
    rows = "".join(f"<tr><td>{row['seq']}</td><td>{escape(row['time'])}</td>"
                   f"<td>{escape(row['event'])}</td><td>{escape(str(row.get('leg', '')))}</td>"
                   f"<td>{TARGET_LABELS.get(row.get('kind'), '')}</td>"
                   f"<td>{escape(str(row.get('goal_uuid', '')))}</td></tr>"
                   for row in events)
    inspections = {}
    for check in summary["checks"]:
        kind = check["kind"]
        model = escape(available_models(kind)[check["model"]])
        size = escape(check["resolution"].replace("x", "×"))
        if check.get("rgb_derived"):
            size += "（由高清原帧缩放）"
        detail = ""
        if "event_id" in check:
            links = " ".join(f'<a href="{escape(check["evidence"][name], quote=True)}">{label}</a>'
                             for name, label in (("original", "原图"), ("marked", "检测框图")))
            pose = escape(str([round(value, 4) for value in check["pose"]]))
            detail = (f"<p>观测 {STATE_LABELS.get(check['observed'], '无法确认')} · "
                      f"事件 {escape(check['event_id'])} · 采集位姿 {pose} · {links}</p>")
            if "observation_reason" in check:
                detail += f"<p>{escape(check['observation_reason'])} · 采样 {check['sample_count']} 帧</p>"
            if kind == "face" and check.get("detections"):
                detail += f"<p>{escape(face_result_text(check['detections']))}</p>"
        expected_label = ("直立或床区横躺" if kind == "pose"
                          else STATE_LABELS[check["expected"]])
        inspections.setdefault(check.get("station"), []).append(
            f"<h3>{check['number']}. {TARGET_LABELS[kind]} · {labels[check['status']]}</h3>"
            f"<p>期望 {expected_label} · {model} · {size} · 置信度 {check['confidence']}%</p>{detail}")
    stations = summary.get("stations", ())
    title = "多点巡检汇总" if stations else "单点巡检"
    sections = "".join(inspections.get(None, []))
    overview = ""
    if stations:
        completed = sum(station["status"] == "COMPLETED" for station in stations)
        overview = f"<p>已完成 {completed}/{len(stations)} 个巡检点</p>"
        sections = "".join(
            f"<h2>{station['number']}. {escape(station['name'])} · {labels[station['status']]}</h2>"
            + "".join(inspections.get(station["number"], [])) for station in stations)
    route = return_profile_text(summary.get("return_profile"), summary.get("return_profile_requested"))
    route_detail = f"<p>返程路线 · {escape(route)}</p>" if route else ""
    speed_section = ""
    if speeds := summary.get("configured_speeds"):
        speed_section = (f"<p>启动时读回速度 · 去程上限 {speeds[0]:.2f} m/s · "
                         f"返程目标 {speeds[1]:.2f} m/s</p>")
    elif "configured_speeds" in summary:
        speed_section = "<p>启动时未确认控制器速度参数</p>"
    speed_rows = []
    for row in events:
        if row["event"] == "leg_speed_measured":
            peak = row["command_peak_mps"]
            command = f" · 底盘指令峰值 {peak:.3f} m/s" if peak is not None else " · 未采到速度指令"
            speed_rows.append(f"<li>{escape(row['leg'])} · 轮速里程计纵向峰值 "
                              f"{row['peak_linear_mps']:.3f} m/s{command}</li>")
    if speed_rows:
        speed_section += "<ul>" + "".join(speed_rows) + "</ul>"
    images = []
    for row in events:
        if row["event"] not in ("inspection_recorded", "route_face_observed", "route_pose_observed") or not row.get("evidence"):
            continue
        marked = escape(row["evidence"]["marked"], quote=True)
        original = escape(row["evidence"]["original"], quote=True)
        label = TARGET_LABELS[row["kind"]]
        state = STATE_LABELS.get(row.get("observed"), labels[row["status"]])
        faces = escape(face_result_text(row["detections"])) if row["kind"] == "face" else ""
        images.append(f'<p>{row["seq"]}. {label} · {state} {faces}<br>'
                      f'<a href="{marked}"><img src="{marked}" width="240"></a><br>'
                      f'<a href="{original}">原图</a></p>')
    image_section = "<h2>本次识别结果图</h2>" + "".join(images) if images else ""
    face_section = ""
    if summary.get("route_faces"):
        entries = []
        for row in events:
            if row["event"] not in ("route_face_observed", "route_face_unavailable", "route_face_finished"):
                continue
            leg = escape(str(row["leg"]))
            if row["event"] == "route_face_observed":
                links = row["evidence"]
                marked = escape(links["marked"], quote=True)
                state = STATE_LABELS.get(row["observed"], "待复核")
                entries.append(f'<li>{leg} · {state} · {escape(row["observation_reason"])} · '
                               f'<a href="{marked}">检测图</a> · '
                               f'{escape(face_result_text(row["detections"]))}</li>')
            elif row["event"] == "route_face_unavailable":
                entries.append(f'<li>{leg} · 人脸观察不可用 · {escape(row["reason"])}</li>')
            else:
                entries.append(f'<li>{leg} · 处理 {row["processed_frames"]} 张行驶帧 · '
                               f'记录 {row["encounters"]} 次观察</li>')
        face_section = "<h2>途中人脸观察</h2>" + ("<ul>" + "".join(entries) + "</ul>" if entries else "<p>未运行</p>")
    rgb_section = ""
    if any(row["event"] == "route_rgb_stats" for row in events):
        counts = []
        for row in events:
            if row["event"] == "route_rgb_stats":
                rgb, queue = row["rgb"], row["queue"]
                counts.append(f"<li>{escape(row['leg'])} · 收到 {rgb.get('received', 0)} 帧 · "
                              f"通过采图条件 {rgb.get('offered', 0)} 帧 · "
                              f"抽帧跳过 {queue.get('throttled', 0)} 帧 · "
                              f"排队替换 {queue.get('queue_replaced', 0)} 帧</li>")
            elif row["event"] in ("route_pose_finished", "route_face_finished") and "diagnostics" in row:
                d = row["diagnostics"]
                details = (f"人体 {d['person_frames']} 帧 · 区域匹配 {d['region_frames']} 帧 · "
                           f"缺少取景位姿 {d['missing_pose_frames']} 帧" if row["event"] == "route_pose_finished"
                           else f"检出人脸 {d['face_frames']} 帧 · 匹配登记人员 {d['registered_frames']} 帧")
                counts.append(f"<li>{escape(row['leg'])} · 推理 {row['processed_frames']} 帧 · {details}</li>")
        rgb_section = "<h2>途中采样诊断</h2><ul>" + "".join(counts) + "</ul>"
    pose_section = ""
    if summary.get("route_pose"):
        entries = []
        for row in events:
            if row["event"] == "route_pose_observed":
                leg = escape(row["leg"])
                state = STATE_LABELS.get(row.get("observed"), labels[row["status"]])
                marked = escape(row["evidence"]["marked"], quote=True)
                names = [escape(item["linked_name"]) for item in row["detections"] if item.get("linked_name")]
                identity = f' · 同帧身份 {"、".join(names)}' if names else ""
                entries.append(f'<li>{leg} · {state}{identity} · {escape(row["observation_reason"])} · '
                               f'<a href="{marked}">检测图</a></li>')
            elif row["event"] == "route_pose_unavailable":
                entries.append(f'<li>{escape(row["leg"])} · {escape(row["reason"])}</li>')
        pose_section = "<h2>途中姿态观察</h2>" + ("<ul>" + "".join(entries) + "</ul>" if entries
                                             else "<p>没有记录到横躺候选</p>")
    stop_status = summary.get("stop", {}).get("status")
    stop_message = {"UNCONFIRMED": STOP_WARNING, "CONFIRMED": "车轮停稳已确认",
                    "NOT_REQUIRED": "任务未启动导航运动"}.get(stop_status, "")
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>HOMEGUARD {title}</title>
<style>body{{font:16px system-ui;margin:2rem auto;max-width:58rem;padding:0 1rem}}table{{border-collapse:collapse}}
td,th{{padding:.4rem .75rem;border:1px solid #ccd5dd}}p{{line-height:1.6}}</style>
<h1>HOMEGUARD {title}报告</h1><p>任务 {escape(summary['mission_id'])} · {labels[summary['status']]}
{' · 隔离测试' if summary['test'] else ''}</p>
{route_detail}<p>返位 {labels.get(summary['return'], '未完成')}</p><p>{escape(stop_message)}</p>
<p>{escape(summary.get('reason', ''))}</p>
{speed_section}{overview}{sections}{face_section}{pose_section}{rgb_section}{image_section}
<table><thead><tr><th>序号</th><th>时间</th><th>事件</th><th>航段</th><th>对象</th><th>目标 UUID</th></tr></thead><tbody>{rows}</tbody></table>
"""
    tmp = directory / "report.tmp"
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(directory / "report.html")


def run_mission(target, checks, cancelled, notify, *, prepare_rgb, runs=MISSIONS, test=False,
                navigation_factory=Navigation, waypoints=(), stations=(), map_id=None, verify_map=None, return_profile=None,
                route_faces=False, route_pose=False, route_resolution=ROUTE_FACE_RESOLUTION, scale_from_hd=True,
                configured_speeds=None, preview=None):
    if route_resolution not in ("640x480", ROUTE_FACE_RESOLUTION):
        raise ValueError("途中人脸须使用标准档或高清全幅")
    visits = []
    all_checks = []
    if stations:
        if len({point["map_id"] for point in stations}) != 1 or len({point["id"] for point in stations}) != len(stations):
            raise ValueError("巡检队列须使用同一张地图且各点不能重复")
        if map_id is not None and map_id != stations[0]["map_id"]:
            raise ValueError("巡检队列与当前地图不一致")
        map_id = stations[0]["map_id"]
        for number, point in enumerate(stations, 1):
            pose = tuple(point[key] for key in ("x", "y", "yaw"))
            station_waypoints = tuple(
                (waypoint["x"], waypoint["y"], waypoint["yaw"])
                for waypoint in validate_waypoints(point.get("waypoints", ()), map_id)
            )
            first = len(all_checks)
            for check in validate_checks(point["checks"]):
                all_checks.append(dict(check, number=len(all_checks) + 1, station=number))
            visits.append((pose, station_waypoints, range(first, len(all_checks))))
        target = visits[0][0]
    else:
        all_checks = [dict(check, number=number) for number, check in enumerate(validate_checks(checks), 1)]
        visits.append((target, tuple(tuple(pose) for pose in waypoints), range(len(all_checks))))
    checks = all_checks
    if any(len(pose) != 3 or not all(map(math.isfinite, pose)) for pose, _, _ in visits):
        raise ValueError("观察点必须包含有限的 map x、y 和朝向")
    waypoints = tuple(waypoint for _, station_waypoints, _ in visits for waypoint in station_waypoints)
    if any(len(pose) != 3 or not all(map(math.isfinite, pose)) for pose in waypoints):
        raise ValueError("路线航点必须包含有限的 map x、y 和朝向")
    if return_profile is None:
        return_profile = default_return_profile()
    if return_profile not in RETURN_PROFILES:
        raise ValueError("返位配置须为 waypoints 或 direct")
    outbound = tuple(waypoint for pose, station_waypoints, _ in visits for waypoint in (*station_waypoints, pose))
    outbound = outbound[:-1]
    via_return = bool(outbound) and return_profile == "waypoints"
    effective_return = "waypoints" if via_return else "direct"
    saved_parking = os.environ.get("HOMEGUARD_MAP_PARKING_POSE")
    parking = tuple(map(float, saved_parking.split())) if saved_parking else PARKING
    if len(parking) != 3 or not all(map(math.isfinite, parking)):
        raise ValueError("当前地图的返位坐标无效")
    return_route = return_legs(outbound if via_return else (), parking)
    if test and navigation_factory is Navigation:
        raise ValueError("隔离测试须显式提供测试导航适配器")
    if not test and os.environ.get("HOMEGUARD_PHASE2_MOTION") != "1":
        raise NavigationError("实车巡检尚未授权")
    release = RELEASE.resolve(strict=True)
    mission_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8]
    directory = Path(runs) / mission_id
    directory.mkdir(parents=True, exist_ok=False)
    events = []

    def event(name, **details):
        sequence = len(events) + 1
        row = dict(schema_version=1, seq=sequence, mission_id=mission_id,
                   event_id=f"{mission_id}-{sequence:03d}", event=name,
                   time=datetime.now().astimezone().isoformat(), **details)
        append_jsonl(directory / "events.jsonl", row)
        events.append(row)
        notify(row)
        return row

    summary = {"mission_id": mission_id, "status": "FAILED", "return": "NOT_STARTED",
               "return_profile": effective_return, "return_profile_requested": return_profile,
               "check": None, "checks": [dict(check, status="NOT_CHECKED") for check in checks], "test": test,
               "configured_speeds": configured_speeds, "map_id": map_id,
               "route_faces": route_faces, "route_pose": route_pose,
               "route_resolution": route_resolution if route_faces or route_pose else None,
               "scale_from_hd": bool((route_faces or route_pose) and route_resolution == ROUTE_FACE_RESOLUTION and scale_from_hd)}
    if stations:
        summary["stations"] = [dict(id=point["id"], name=point["name"], number=number,
                                    target=pose, waypoints=station_waypoints, status="NOT_VISITED")
                                for number, (point, (pose, station_waypoints, _)) in enumerate(zip(stations, visits), 1)]
    detector = route_detector = navigation = None
    current_station = None
    shared_rgb = False

    def check_route():
        if cancelled.is_set():
            raise NavigationError("已取消，未开始下一步")
        if verify_map is not None:
            verify_map()

    def prepare_camera(resolution):
        navigation.while_receiving(lambda: prepare_rgb(resolution, cancelled))
        navigation.set_rgb_input_size(sensor_profile(RESOLUTIONS[resolution])[:2])

    def select_detector(mode, variant, confidence):
        def select():
            detector.select(mode, variant)
            detector.set_confidence(mode, variant, "detection", confidence)
        navigation.while_receiving(select)

    def travel(method, target, leg, **options):
        nonlocal route_detector
        if not (route_faces or route_pose):
            return method(target, leg, **options)
        title = "途中" + " / ".join(name for enabled, name in ((route_faces, "人脸"), (route_pose, "姿态")) if enabled)
        if preview is not None:
            preview(title)
        try:
            if not shared_rgb:
                prepare_camera(route_resolution)
        except (ImportError, OSError, ValueError, KeyError, RuntimeError, cv2.error) as exc:
            check_route()
            for kind, enabled in (("face", route_faces), ("pose", route_pose)):
                if enabled:
                    event(f"route_{kind}_unavailable", leg=leg, reason=str(exc))
            if preview is not None:
                preview(None)
            return method(target, leg, **options)

        ready_face = ready_pose = None
        for kind, enabled in (("face", route_faces), ("pose", route_pose)):
            if not enabled:
                continue
            try:
                if kind == "face":
                    select_detector("face", None, 90)
                    ready_face = detector
                else:
                    if route_detector is None:
                        route_detector = VisionModes(detector.face_model, detector.gallery)
                    navigation.while_receiving(lambda: route_detector.select("pose"))
                    with route_detector.lock:
                        tracker = route_detector.fall_tracker
                        route_detector.fall_tracker = type(tracker)(tracker.confidence)
                    ready_pose = route_detector
            except (ImportError, OSError, ValueError, KeyError, RuntimeError, cv2.error) as exc:
                event(f"route_{kind}_unavailable", leg=leg, reason=str(exc))
            check_route()

        if ready_face is None and ready_pose is None:
            if preview is not None:
                preview(None)
            return method(target, leg, **options)
        observer = MovingFaces(ready_face, bridge, RESOLUTIONS[route_resolution],
                               pose_detector=ready_pose, map_id=map_id,
                               preview=(lambda image, result: preview(title, image, result)) if preview else None)
        observations = {"face": [], "pose": []}

        def collect():
            for kind, results in (("face", observer.observations()), ("pose", observer.pose_observations())):
                for sample, verdict, count in results:
                    pose = navigation.moving_frame_pose(sample.stamp_ns)
                    observations[kind].append((sample, verdict, count, pose))

        for kind, ready in (("face", ready_face), ("pose", ready_pose)):
            if ready is not None:
                event(f"route_{kind}_started", leg=leg, resolution=route_resolution)
        rgb = {}
        navigation.moving_rgb_stats = rgb
        observer.start()
        navigation.moving_frame = (lambda message, stamp: observer.offer(
            message, stamp, navigation.moving_frame_pose(stamp))) if ready_pose else observer.offer
        navigation.moving_tick = collect
        try:
            return method(target, leg, **options)
        finally:
            navigation.moving_frame = navigation.moving_tick = None
            navigation.moving_rgb_stats = None
            try:
                navigation.while_receiving(observer.finish)
                collect()
                event("route_rgb_stats", leg=leg, resolution=route_resolution,
                      rgb=rgb, queue=dict(observer.queue_stats))
                for kind, ready, error, processed in (
                        ("face", ready_face, observer.error, observer.processed),
                        ("pose", ready_pose, observer.pose_error, observer.pose_processed)):
                    if ready is None:
                        continue
                    for index, (sample, verdict, count, pose) in enumerate(observations[kind], 1):
                        evidence = f"route_{kind}s/{leg}/{index:03d}"
                        expected = "registered" if kind == "face" else "upright"
                        output = navigation.while_receiving(
                            lambda: observation(sample.image, sample.response, kind, expected,
                                                directory, evidence, verdict))
                        event(f"route_{kind}_observed", leg=leg, kind=kind, pose=pose,
                              captured_stamp_ns=sample.stamp_ns, sample_count=count, **output)
                    if error or not processed:
                        event(f"route_{kind}_unavailable", leg=leg,
                              reason=error or "未收到符合时效的行驶画面")
                    event(f"route_{kind}_finished", leg=leg, processed_frames=processed,
                          encounters=len(observations[kind]), diagnostics=observer.diagnostics(kind))
            finally:
                navigation.while_receiving(lambda: detector.select("preview"))

    try:
        template = THROUGH_POSES_TREE
        if not via_return:
            templates = Path(get_package_share_directory("nav2_bt_navigator")) / "behavior_trees"
            template = templates / "navigate_to_pose_w_replanning_and_recovery.xml"
        return_tree = directory / "return_forward.xml"
        write_forward_return_tree(template, return_tree)
        return_options = {"behavior_tree": str(return_tree.resolve(strict=True))}
        manifest = []
        for check in checks:
            # The vision console can point the inference loader at a registered model overlay.
            if check["kind"] == "face":
                paths = [release / "rknn/models" / f"{name}.rknn" for name in ("yunet", "sface")]
            else:
                paths = [run_model.ROOT / "models" / f"{check['model']}.rknn"]
            components = []
            for model in paths:
                try:
                    checksum = sha256(model.read_bytes()).hexdigest()
                    if check["kind"] in WINDOW_SECONDS:
                        record = json.loads(model.with_suffix(".rknn.json").read_text(encoding="utf-8"))
                        if checksum != record.get("rknn_sha256") or record.get("platform") != "rk3588":
                            raise ValueError(f"巡检模型校验失败：{model.name}")
                except FileNotFoundError as exc:
                    raise FileNotFoundError(f"当前模型目录缺少 {check['kind']} 所需文件：{exc.filename}") from exc
                components.append({"path": str(model), "sha256": checksum})
            profile = RESOLUTIONS[check["resolution"]]
            manifest.append(dict(check, model_path=components[0]["path"], model_sha256=components[0]["sha256"],
                                 model_components=components, rgb_sensor_size=sensor_profile(profile)[:2],
                                 rgb_image_size=profile[:2]))
        mission_info = dict(
            schema_version=2, mission_id=mission_id, target=target, parking=parking, checks=manifest,
            configured_speeds=configured_speeds,
            route_faces=route_faces, route_pose=route_pose, route_resolution=summary["route_resolution"],
            scale_from_hd=summary["scale_from_hd"],
            map_id=map_id, **({"stations": summary["stations"]} if stations else {}),
            waypoints=waypoints, return_profile=effective_return, return_profile_requested=return_profile,
            return_route=[dict(leg=leg, target=pose) for leg, pose in return_route],
            return_behavior_tree=return_options["behavior_tree"],
            map_sha256=sha256(MAP.read_bytes()).hexdigest(),
            pgm_sha256=sha256(MAP.with_suffix(".pgm").read_bytes()).hexdigest(), test=test)
        write_json(directory / "mission.json", mission_info)
        event("task_started", target=target, count=len(checks), waypoints=len(waypoints),
              return_profile=effective_return, return_profile_requested=return_profile)
        check_route()
        detector = VisionModes(release / "rknn/models/yunet.rknn", Path.home() / "face-test-gallery.json")
        bridge = CvBridge()
        navigation = navigation_factory(cancelled, event)
        route_rgb_ready = False
        if route_faces or route_pose:
            try:
                prepare_camera(route_resolution)
                route_rgb_ready = True
                shared_rgb = summary["scale_from_hd"]
            except RuntimeError as exc:
                check_route()
                event("route_rgb_fallback", reason=str(exc))
        if shared_rgb:
            for item in manifest:
                item["rgb_sensor_size"] = sensor_profile(ROUTE_FACE_PROFILE)[:2]
                item["rgb_derived"] = item["rgb_image_size"] == (640, 480)
        elif not route_rgb_ready:
            prepare_camera(checks[0]["resolution"])
        mission_info["camera_policy"] = summary["camera_policy"] = "shared_hd" if shared_rgb else "per_check"
        write_json(directory / "mission.json", mission_info)
        parked = navigation.preflight()
        event("ready", pose=parked.pose, stamp_ns=parked.stamp_ns)
        for number, (point_pose, station_waypoints, check_indices) in enumerate(visits, 1):
            check_route()
            if stations:
                current_station = summary["stations"][number - 1]
                event("station_started", station=number, point=current_station["name"], target=point_pose)
            leg = f"observation_{number}" if stations else "observation"
            if station_waypoints:
                travel(navigation.navigate_through, (*station_waypoints, point_pose), leg)
            else:
                travel(navigation.navigate, point_pose, leg)
            for index in check_indices:
                check_route()
                check, item = checks[index], manifest[index]
                kind, expected = check["kind"], check["expected"]
                event("inspection_started", **check)
                title = f"到点检测 · {TARGET_LABELS[kind]} · {available_models(kind)[check['model']]}"
                if preview is not None:
                    preview(title)
                if not shared_rgb:
                    prepare_camera(check["resolution"])
                check_route()
                mode, variant = detector_selection(check)
                select_detector(mode, variant, check["confidence"])
                stopped = navigation.wait_stopped(interruptible=True)
                check_route()
                profile = RESOLUTIONS[check["resolution"]]
                sample, verdict, sample_count = capture_check(navigation, stopped, bridge, profile,
                                                               detector, kind, target_yaw=point_pose[2],
                                                               shared_rgb=shared_rgb,
                                                               map_id=map_id,
                                                               preview=(lambda image, result: preview(title, image, result))
                                                               if preview else None)
                image, pose, captured_at, response = sample
                evidence = "evidence" if len(checks) == 1 else f"evidence/{check['number']:02d}_{kind}"
                result = navigation.while_receiving(
                    lambda: observation(image, response, kind, expected, directory, evidence, verdict))
                if item.get("rgb_derived"):
                    result["rgb_derived"] = True
                if verdict is not None:
                    result["sample_count"] = sample_count
                record = event("inspection_recorded", **check, pose=pose, captured_stamp_ns=captured_at, **result)
                summary["checks"][index] = dict(check, **result, event_id=record["event_id"], pose=pose,
                                                captured_stamp_ns=captured_at)
                if len(checks) == 1:
                    summary["check"] = summary["checks"][0]
            if current_station is not None:
                current_station["status"] = "COMPLETED"
                event("station_completed", station=number, point=current_station["name"])
                current_station = None
        check_route()
        summary["return"] = "FAILED"
        if via_return:
            parked = travel(navigation.navigate_through, tuple(pose for _, pose in return_route), "parking",
                            **return_options)
        else:
            parked = travel(navigation.navigate, parking, "parking", **return_options)
        summary["return"] = "SUCCEEDED"
        summary["status"] = "COMPLETED"
        event("parked", pose=parked.pose)
        summary.update(motion_outcome(events))
    except Exception as exc:
        summary["status"] = "CANCELLED" if cancelled.is_set() else "FAILED"
        summary["reason"] = str(exc)
        summary.update(motion_outcome(events))
        if current_station is not None and current_station["status"] != "COMPLETED":
            current_station["status"] = summary["status"]
        event("task_interrupted", status=summary["status"], reason=str(exc),
              action_terminal=summary["action_terminal"], stop=summary["stop"])
    finally:
        try:
            if navigation is not None:
                navigation.close()
        finally:
            try:
                if detector is not None:
                    detector.select("preview")
                if route_detector is not None:
                    route_detector.select("preview")
            finally:
                write_json(directory / "summary.json", summary)
                write_report(directory, summary, events)
    return directory, summary
