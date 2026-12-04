"""Serve the live inspection grid, recorded points, and localized pose for read-only clients."""

from base64 import b64encode
from functools import lru_cache
from math import cos, degrees, isfinite, sin
import re
from struct import pack
from zlib import compress, crc32

from .inspection_points import live_map_id
from .site_mapping import in_progress


MAP_ID = re.compile(r"[0-9a-f]{64}")
MAX_CELLS = 4_000_000


def _chunk(kind, data):
    return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))


@lru_cache(maxsize=2)
def _grid_png(grid):
    # OccupancyGrid starts at the bottom left. PNG rows start at the top.
    rows = b"".join(b"\0" + grid.pixels[row:row + grid.width]
                    for row in range(len(grid.pixels) - grid.width, -1, -grid.width))
    header = pack(">IIBBBBB", grid.width, grid.height, 8, 0, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
           + _chunk(b"IDAT", compress(rows)) + _chunk(b"IEND", b""))
    return b64encode(png).decode("ascii")


def _project(grid, x, y):
    dx, dy = x - grid.x, y - grid.y
    c, s = cos(grid.yaw), sin(grid.yaw)
    u = (c * dx + s * dy) / grid.resolution
    v = (-s * dx + c * dy) / grid.resolution
    if 0 <= u < grid.width and 0 <= v < grid.height:
        return {"left": round(100 * u / grid.width, 4), "top": round(100 * (1 - v / grid.height), 4)}
    return None


def _live_grid(reader):
    snapshot = reader.snapshot()
    if in_progress():
        return None, None
    try:
        live_map_id(snapshot)
    except ValueError:
        return None, None
    grid = snapshot.grid
    if (not MAP_ID.fullmatch(grid.map_id) or grid.width <= 0 or grid.height <= 0
            or grid.width * grid.height != len(grid.pixels) or len(grid.pixels) > MAX_CELLS
            or not all(map(isfinite, (grid.x, grid.y, grid.yaw, grid.resolution))) or grid.resolution <= 0):
        return None, None
    return grid, snapshot.pose


def read_patrol_map(dashboard, known=""):
    if dashboard.panel is None:
        return {"map": None}
    reader = dashboard.window.navigation.reader
    grid, pose = _live_grid(reader)
    if grid is None:
        return {"map": None}
    try:
        points = dashboard.panel.point_store.load()
    except (OSError, ValueError):
        points = ()
    markers = []
    for point in points:
        if point["map_id"] == grid.map_id:
            marker = _project(grid, point["x"], point["y"])
            if marker is not None:
                markers.append({"id": point["id"], **marker})
    robot = None
    if pose is not None and all(map(isfinite, pose)):
        robot = _project(grid, *pose[:2])
        if robot is not None:
            robot["heading"] = round(degrees(grid.yaw - pose[2]) % 360, 2)
    payload = {"id": grid.map_id, "width": grid.width, "height": grid.height,
               "points": markers, "robot": robot}
    if known != grid.map_id:
        payload["png"] = _grid_png(grid)
    current, _ = _live_grid(reader)
    return {"map": payload if current is not None and current.map_id == grid.map_id else None}
