"""Outbound corner guide for the surveyed approach from point 3 to point 6."""
from xml.etree import ElementTree as ET

from .waypoint_guard import same_waypoint

MAP_ID = "db594483ed22ef6f800ef4831dc46a272c1dd624a4a52d409dcbc23262cd618b"
START_ID = "72fa120ddf794042a0cac318bc007472"
END_ID = "686f3a6f130a4121bdcd623209fd16f2"
START = (4.44404, 2.29838, 1.80408)
END = (1.40870, 7.00378, 3.13801)
GUIDE = (3.10, 6.86, 2.50)


def uses_corner_guide(map_id, previous, current):
    return (map_id == MAP_ID and previous["id"] == START_ID and current["id"] == END_ID
            and not current["waypoints"] and same_waypoint(previous["target"], START)
            and same_waypoint(current["target"], END))


def write_corner_tree(source, destination):
    tree = ET.parse(source)
    rate = tree.find(".//RateController")
    # Reevaluate proximity often enough to release the via while driving through it.
    rate.set("hz", "2.0")
    rate.find(".//RemovePassedGoals").set("radius", "0.30")
    tree.write(destination, encoding="utf-8")
    return str(destination.resolve(strict=True))
