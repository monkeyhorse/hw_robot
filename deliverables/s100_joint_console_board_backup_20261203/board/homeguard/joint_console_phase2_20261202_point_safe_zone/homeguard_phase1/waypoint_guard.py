"""Detect repeated adjacent poses in recorded patrol routes (map metres and radians)."""

import math


POSITION_TOLERANCE_M = 0.02
HEADING_TOLERANCE_RAD = math.radians(5)


def _pose(value):
    if isinstance(value, dict):
        return value["x"], value["y"], value["yaw"]
    return value


def same_waypoint(first, second):
    x1, y1, yaw1 = _pose(first)
    x2, y2, yaw2 = _pose(second)
    return (math.hypot(x2 - x1, y2 - y1) <= POSITION_TOLERANCE_M + 1e-12
            and abs(math.remainder(yaw2 - yaw1, math.tau)) <= HEADING_TOLERANCE_RAD + 1e-12)


def check_new_waypoint(name, existing, candidate, target=None):
    number = len(existing) + 1
    if existing and same_waypoint(existing[-1], candidate):
        raise ValueError(f"{name}：第 {number - 1}、{number} 个航点重复，未录入。")
    if target is not None and same_waypoint(candidate, target):
        raise ValueError(f"{name}：第 {number} 个航点与最终巡检位姿重复，未录入。")


def _duplicate_groups(poses):
    start = 0
    for index in range(1, len(poses)):
        if not same_waypoint(poses[index - 1], poses[index]):
            if index - start > 1:
                yield start, index - 1
            start = index
    if len(poses) - start > 1:
        yield start, len(poses) - 1


def _waypoints_text(first, last):
    if first == last:
        return f"第 {first} 个航点"
    if last == first + 1:
        return f"第 {first}、{last} 个航点"
    return f"第 {first} 至第 {last} 个航点"


def check_patrol_routes(target, waypoints, stations, *, single_name="当前巡检点", return_parking=None):
    routes = ((station["name"], station.get("waypoints", ()), station) for station in stations)
    if not stations:
        routes = ((single_name, waypoints, target),)

    issues = []
    outbound = []
    for station_index, (name, via, destination) in enumerate(routes):
        poses = [_pose(waypoint) for waypoint in via] + [_pose(destination)]
        final_index = len(poses) - 1
        for start, end in _duplicate_groups(poses):
            label = _waypoints_text(start + 1, min(end + 1, final_index))
            if end == final_index:
                label += "与最终巡检位姿"
            issues.append(f"{name}：{label}重复")
        if return_parking is not None:
            for index, pose in enumerate(poses):
                label = "最终巡检位姿" if index == final_index else f"第 {index + 1} 个航点"
                outbound.append((station_index, f"{name}的{label}", pose))

    # Reverse returns join the separate station legs into one NavigateThroughPoses
    # request. The last inspection destination is not a target in that request.
    if return_parking is not None and len(outbound) > 1:
        previous = None
        for station_index, label, pose in reversed(outbound[:-1]):
            if previous and previous[0] != station_index and same_waypoint(previous[2], pose):
                issues.append(f"倒序返程：{previous[1]}与{label}重复")
            previous = station_index, label, pose
        _, label, (x, y, yaw) = previous
        if same_waypoint((x, y, yaw + math.pi), return_parking):
            issues.append(f"倒序返程：{label}（反向）与停车位重复")
    if issues:
        raise ValueError("路线检查未通过：" + "；".join(issues) + "。请编辑去程路线航点。")
