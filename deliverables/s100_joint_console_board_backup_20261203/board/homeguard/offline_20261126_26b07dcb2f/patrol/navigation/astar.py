from __future__ import annotations

import heapq
from collections.abc import Iterable

from .grid_map import GridMap

Cell = tuple[int, int]


class AStarPlanner:
    """Deterministic four-neighbour A* on an occupancy grid."""

    def __init__(self, grid: GridMap) -> None:
        self.grid = grid

    @staticmethod
    def _heuristic(a: Cell, b: Cell) -> int:
        return abs(a[0] - b[0]) + abs(a[1] - b[1])

    def find_path(
        self,
        start: Cell,
        goal: Cell,
        extra_obstacles: Iterable[Cell] | None = None,
    ) -> list[Cell]:
        obstacles = set(extra_obstacles or ())
        if not self.grid.is_free(start, obstacles):
            raise ValueError(f"Start cell is blocked: {start}")
        if not self.grid.is_free(goal, obstacles):
            raise ValueError(f"Goal cell is blocked: {goal}")
        frontier: list[tuple[int, int, Cell]] = [(self._heuristic(start, goal), 0, start)]
        came_from: dict[Cell, Cell | None] = {start: None}
        cost_so_far: dict[Cell, int] = {start: 0}
        while frontier:
            _, cost, current = heapq.heappop(frontier)
            if current == goal:
                break
            if cost != cost_so_far[current]:
                continue
            x, y = current
            # Fixed order makes routes and tests reproducible.
            for neighbour in ((x + 1, y), (x, y + 1), (x - 1, y), (x, y - 1)):
                if not self.grid.is_free(neighbour, obstacles):
                    continue
                new_cost = cost + 1
                if neighbour not in cost_so_far or new_cost < cost_so_far[neighbour]:
                    cost_so_far[neighbour] = new_cost
                    priority = new_cost + self._heuristic(neighbour, goal)
                    heapq.heappush(frontier, (priority, new_cost, neighbour))
                    came_from[neighbour] = current
        if goal not in came_from:
            raise RuntimeError(f"No free path from {start} to {goal}")
        path: list[Cell] = []
        current: Cell | None = goal
        while current is not None:
            path.append(current)
            current = came_from[current]
        return list(reversed(path))
