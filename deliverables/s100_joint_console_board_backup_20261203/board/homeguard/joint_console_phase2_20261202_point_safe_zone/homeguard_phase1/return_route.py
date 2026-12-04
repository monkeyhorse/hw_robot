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


def write_return_tree(source, destination):
    """Use the outbound tree with the independently tunable return controller."""
    tree = ET.parse(source)
    follow = list(tree.iter("FollowPath"))
    if len(follow) != 1:
        raise ValueError("当前 Nav2 行为树缺少唯一的路径跟随配置")
    follow[0].set("controller_id", "FollowPathReturn")
    ET.indent(tree, space="  ")
    tree.write(destination, encoding="utf-8")
