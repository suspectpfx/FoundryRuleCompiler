from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from ..core import FRCError
from .model import LayoutPolygon


@dataclass
class _Node:
    bbox: tuple[int, int, int, int]
    polygons: tuple[LayoutPolygon, ...] = ()
    left: _Node | None = None
    right: _Node | None = None


def _intersects(a: tuple, b: tuple) -> bool:
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


class BoundingBoxTree:
    """Median-split bounding-box index with bounded storage per polygon.

    This avoids allocating a grid bucket for every unit crossed by a large shape.
    It is only a conservative candidate filter; exact predicates run afterward.
    """

    def __init__(self, polygons: list[LayoutPolygon]):
        if len({p.polygon_id for p in polygons}) != len(polygons):
            raise FRCError("Bounding-box tree requires unique polygon IDs")

        def build(items: list[LayoutPolygon]) -> _Node | None:
            if not items:
                return None
            bounds = (
                min(p.xmin_nm for p in items),
                min(p.ymin_nm for p in items),
                max(p.xmax_nm for p in items),
                max(p.ymax_nm for p in items),
            )
            if len(items) <= 16:
                return _Node(bounds, tuple(sorted(items, key=lambda p: p.polygon_id)))
            axis = 0 if bounds[2] - bounds[0] >= bounds[3] - bounds[1] else 1
            ordered = sorted(
                items,
                key=lambda p: (
                    (p.xmin_nm + p.xmax_nm) if axis == 0 else (p.ymin_nm + p.ymax_nm),
                    p.polygon_id,
                ),
            )
            middle = len(ordered) // 2
            return _Node(bounds, left=build(ordered[:middle]), right=build(ordered[middle:]))

        self.root = build(polygons)

    def query(self, bbox: tuple[int, int, int, int]) -> Iterator[LayoutPolygon]:
        pending = [self.root] if self.root else []
        while pending:
            node = pending.pop()
            if not _intersects(node.bbox, bbox):
                continue
            for polygon in node.polygons:
                if _intersects(
                    (polygon.xmin_nm, polygon.ymin_nm, polygon.xmax_nm, polygon.ymax_nm), bbox
                ):
                    yield polygon
            if node.right is not None:
                pending.append(node.right)
            if node.left is not None:
                pending.append(node.left)


def spacing_candidate_pairs(
    polygons: list[LayoutPolygon], axis: str, radius_nm: int, max_pairs: int = 1000000
) -> Iterator[tuple[LayoutPolygon, LayoutPolygon]]:
    from collections import defaultdict

    if axis not in {"X", "Y"} or radius_nm < 0:
        raise FRCError("Invalid spacing candidate axis or radius")
    cells = defaultdict(list)
    for polygon in polygons:
        cells[polygon.cell_name].append(polygon)
    emitted = 0
    for cell in sorted(cells):
        tree = BoundingBoxTree(cells[cell])
        for polygon in sorted(cells[cell], key=lambda p: p.polygon_id):
            dx, dy = (radius_nm, 0) if axis == "X" else (0, radius_nm)
            box = (
                polygon.xmin_nm - dx,
                polygon.ymin_nm - dy,
                polygon.xmax_nm + dx,
                polygon.ymax_nm + dy,
            )
            for other in tree.query(box):
                if other.polygon_id <= polygon.polygon_id:
                    continue
                emitted += 1
                if emitted > max_pairs:
                    raise FRCError(f"Spacing candidate count exceeds resource limit ({max_pairs})")
                yield polygon, other
