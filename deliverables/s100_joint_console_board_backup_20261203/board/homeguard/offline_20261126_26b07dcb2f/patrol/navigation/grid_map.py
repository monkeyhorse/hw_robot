from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GridMap:
    rows: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.rows or len({len(row) for row in self.rows}) != 1:
            raise ValueError("Grid must be non-empty and rectangular")
        allowed = {".", "#"}
        if any(set(row) - allowed for row in self.rows):
            raise ValueError("Grid rows may contain only '.' and '#'")

    @property
    def width(self) -> int:
        return len(self.rows[0])

    @property
    def height(self) -> int:
        return len(self.rows)

    def in_bounds(self, cell: tuple[int, int]) -> bool:
        x, y = cell
        return 0 <= x < self.width and 0 <= y < self.height

    def is_free(self, cell: tuple[int, int], extra_obstacles: set[tuple[int, int]] | None = None) -> bool:
        x, y = cell
        return (
            self.in_bounds(cell)
            and self.rows[y][x] == "."
            and (extra_obstacles is None or cell not in extra_obstacles)
        )

    @classmethod
    def from_config(cls, raw: dict) -> "GridMap":
        return cls(tuple(raw["rows"]))
