from __future__ import annotations

from .model import LayoutPolygon
from .polygon import contains_polygon


class RegionIndex:
    def __init__(self, regions: dict[str, LayoutPolygon]) -> None:
        self.regions = dict(regions)

    def memberships(self, polygon: LayoutPolygon) -> list[str]:
        return sorted(
            name
            for name, region in self.regions.items()
            if region.cell_name == polygon.cell_name and contains_polygon(region, polygon)
        )

    def assign(
        self, polygons: list[LayoutPolygon] | tuple[LayoutPolygon, ...]
    ) -> dict[str, list[str]]:
        return {polygon.polygon_id: self.memberships(polygon) for polygon in polygons}
