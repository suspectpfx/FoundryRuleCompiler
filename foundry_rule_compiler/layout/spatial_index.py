from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from ..core import FRCError
from .model import LayoutPolygon
from .polygon import intersects


class PolygonSpatialIndex:
    def __init__(
        self, polygons: list[LayoutPolygon] | tuple[LayoutPolygon, ...], bucket_size_nm: int = 1000
    ) -> None:
        if bucket_size_nm <= 0:
            raise FRCError("Spatial-index bucket size must be positive")
        self.bucket_size_nm = bucket_size_nm
        self.polygons = {polygon.polygon_id: polygon for polygon in polygons}
        if len(self.polygons) != len(polygons):
            raise FRCError("Spatial index requires unique polygon IDs")
        self.buckets: dict[tuple[int, int], set[str]] = defaultdict(set)
        for polygon in polygons:
            for bucket in self._buckets_for_bbox(
                (polygon.xmin_nm, polygon.ymin_nm, polygon.xmax_nm, polygon.ymax_nm)
            ):
                self.buckets[bucket].add(polygon.polygon_id)

    def _buckets_for_bbox(self, bbox: tuple[int, int, int, int]):
        xmin, ymin, xmax, ymax = bbox
        for x in range(xmin // self.bucket_size_nm, xmax // self.bucket_size_nm + 1):
            for y in range(ymin // self.bucket_size_nm, ymax // self.bucket_size_nm + 1):
                yield (x, y)

    def query_bbox(
        self, bbox: tuple[int, int, int, int], cell_name: str | None = None
    ) -> list[LayoutPolygon]:
        xmin, ymin, xmax, ymax = bbox
        ids = set().union(
            *(self.buckets.get(bucket, set()) for bucket in self._buckets_for_bbox(bbox))
        )
        return sorted(
            (
                polygon
                for polygon_id in ids
                if (polygon := self.polygons[polygon_id]).xmax_nm >= xmin
                and polygon.xmin_nm <= xmax
                and polygon.ymax_nm >= ymin
                and polygon.ymin_nm <= ymax
                and (cell_name is None or polygon.cell_name == cell_name)
            ),
            key=lambda polygon: polygon.polygon_id,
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
        return [candidate for candidate in candidates if candidate.polygon_id != polygon.polygon_id]

    def intersecting_pairs(self) -> list[tuple[LayoutPolygon, LayoutPolygon]]:
        pairs: list[tuple[LayoutPolygon, LayoutPolygon]] = []
        seen: set[tuple[str, str]] = set()
        for ids in self.buckets.values():
            for a_id, b_id in combinations(sorted(ids), 2):
                pair = (a_id, b_id)
                if pair in seen:
                    continue
                seen.add(pair)
                a, b = self.polygons[a_id], self.polygons[b_id]
                if a.cell_name == b.cell_name and intersects(a, b):
                    pairs.append((a, b))
        return pairs
