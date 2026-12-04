"""Create visualization-only markers for the selected or drafted teaching route."""

from math import cos, sin


ROUTE_MARKERS_TOPIC = "/homeguard/inspection_route_markers"


def route_markers(waypoints, destination):
    from geometry_msgs.msg import Point
    from visualization_msgs.msg import Marker, MarkerArray

    clear = Marker(action=Marker.DELETEALL)
    clear.header.frame_id = "map"
    messages = [clear]
    anchors = [*waypoints, destination] if waypoints and destination is not None else waypoints

    def marker(kind, namespace, number, pose=None):
        result = Marker(type=kind, ns=namespace, id=number, action=Marker.ADD)
        result.header.frame_id = "map"
        result.pose.orientation.w = 1.0
        result.color.r, result.color.g, result.color.b, result.color.a = .07, .8, .59, 1.0
        if pose is not None:
            x, y, yaw = pose
            result.pose.position = Point(x=x, y=y, z=.10)
            result.pose.orientation.z, result.pose.orientation.w = sin(yaw / 2), cos(yaw / 2)
        messages.append(result)
        return result

    if len(anchors) >= 2:
        line = marker(Marker.LINE_STRIP, "route_order", 0)
        line.scale.x = .025
        line.color.a = .65
        line.points = [Point(x=x, y=y, z=.07) for x, y, _ in anchors]
    for number, pose in enumerate(anchors, 1):
        arrow = marker(Marker.ARROW, "route_heading", number, pose)
        arrow.scale.x, arrow.scale.y, arrow.scale.z = .27, .065, .095
        label = marker(Marker.TEXT_VIEW_FACING, "route_number", number, pose)
        label.pose.position.z = .28
        label.scale.z = .21
        label.text = str(number)
        if destination is not None and number > len(waypoints):
            label.text = "Goal"
            for result in (label, arrow):
                result.color.r, result.color.g, result.color.b = 1.0, .64, .22
    return MarkerArray(markers=messages)
