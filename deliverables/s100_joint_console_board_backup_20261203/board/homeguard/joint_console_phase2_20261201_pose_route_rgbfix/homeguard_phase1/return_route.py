"""Return through the recorded outbound waypoints facing the opposite direction."""

import math
from xml.etree import ElementTree as ET


def return_legs(waypoints, parking):
    legs = [
        (f"return_waypoint_{number}", (x, y, math.remainder(heading + math.pi, math.tau)))
        for number, (x, y, heading) in reversed(tuple(enumerate(waypoints, 1)))
    ]
    legs.append(("parking", parking))
    return legs


def write_forward_return_tree(source, destination):
    """Keep Nav2 replanning and select the forward-only return controller."""
    tree = ET.parse(source)
    root = tree.getroot()
    follow = root.findall(".//FollowPath")
    recovery = root.findall(".//RoundRobin[BackUp]")
    if len(follow) != 1 or len(recovery) != 1:
        raise ValueError("当前 Nav2 行为树不符合前进返航模板")
    follow[0].set("controller_id", "FollowPathForward")
    recovery[0].remove(recovery[0].find("BackUp"))
    if any(node.tag in {"BackUp", "S100GuardedBackUp"} for node in root.iter()):
        raise ValueError("前进返航的配置中仍包含倒车动作")
    ET.indent(tree, space="  ")
    tree.write(destination, encoding="utf-8")
