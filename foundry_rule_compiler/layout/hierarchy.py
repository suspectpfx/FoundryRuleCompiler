from __future__ import annotations

from collections import defaultdict

from ..core import FRCError
from .model import LayoutCell, LayoutInstance


class LayoutHierarchy:
    def __init__(
        self, cells: tuple[LayoutCell, ...], instances: tuple[LayoutInstance, ...]
    ) -> None:
        self.cells = {cell.name: cell for cell in cells}
        self.instances = instances
        self.children: dict[str, list[LayoutInstance]] = defaultdict(list)
        for instance in instances:
            if instance.parent_cell not in self.cells or instance.referenced_cell not in self.cells:
                raise FRCError("Layout instance references an unknown cell")
            self.children[instance.parent_cell].append(instance)
        self._validate_acyclic()

    def _validate_acyclic(self) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(cell: str) -> None:
            if cell in visiting:
                raise FRCError(f"Cyclic layout hierarchy at cell {cell}")
            if cell in visited:
                return
            visiting.add(cell)
            for instance in self.children.get(cell, []):
                visit(instance.referenced_cell)
            visiting.remove(cell)
            visited.add(cell)

        for name in self.cells:
            visit(name)

    def paths_to_cell(self, target: str) -> list[tuple[str, ...]]:
        paths: list[tuple[str, ...]] = []

        def descend(cell: str, path: tuple[str, ...]) -> None:
            if cell == target:
                paths.append(path)
            for instance in self.children.get(cell, []):
                descend(
                    instance.referenced_cell,
                    path + (instance.instance_id, instance.referenced_cell),
                )

        for cell in self.cells.values():
            if cell.is_top_level:
                descend(cell.name, (cell.name,))
        return paths
