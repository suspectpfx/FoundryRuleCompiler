"""Polygon lookup with storage proportional to object count."""

from __future__ import annotations

from ..core import FRCError
from .bbox_tree import BoundingBoxTree
from .model import LayoutPolygon
from .polygon import intersects


class PolygonSpatialIndex:
    def __init__(
        self, polygons: list[LayoutPolygon] | tuple[LayoutPolygon, ...], bucket_size_nm: int = 1000
    ) -> None:
        # Keep the public constructor compatible with the previous uniform grid.
        if type(bucket_size_nm) is not int or bucket_size_nm <= 0:
            raise FRCError("Spatial-index bucket size must be a positive integer")
        self.bucket_size_nm = bucket_size_nm
        self.polygons = {polygon.polygon_id: polygon for polygon in polygons}
        self._tree = BoundingBoxTree(list(polygons))

    def query_bbox(
        self, bbox: tuple[int, int, int, int], cell_name: str | None = None
    ) -> list[LayoutPolygon]:
        if bbox[0] > bbox[2] or bbox[1] > bbox[3]:
            raise FRCError("Inverted bounding box")
        return sorted(
            (p for p in self._tree.query(bbox) if cell_name is None or p.cell_name == cell_name),
            key=lambda p: p.polygon_id,
        )

    def neighbors(self, polygon: LayoutPolygon, distance_nm: int = 0) -> list[LayoutPolygon]:
        if distance_nm < 0:
            raise FRCError("Neighbor distance cannot be negative")
        candidates = self.query_bbox(
            (
                polygon.xmin_nm - distance_nm,
                polygon.ymin_nm - distance_nm,
                polygon.xmax_nm + distance_nm,
                polygon.ymax_nm + distance_nm,
            ),
            cell_name=polygon.cell_name,
        )
        return [p for p in candidates if p.polygon_id != polygon.polygon_id]

    def intersecting_pairs(self) -> list[tuple[LayoutPolygon, LayoutPolygon]]:
        return [
            (a, b)
            for a in sorted(self.polygons.values(), key=lambda p: p.polygon_id)
            for b in self.neighbors(a)
            if a.polygon_id < b.polygon_id and intersects(a, b)
        ]
