from __future__ import annotations

from dataclasses import dataclass

from .model import LayoutPolygon
from .spatial_index import PolygonSpatialIndex


@dataclass(frozen=True)
class ConnectivityComponent:
    component_id: str
    polygon_ids: tuple[str, ...]


def connected_components(
    polygons: list[LayoutPolygon] | tuple[LayoutPolygon, ...],
) -> list[ConnectivityComponent]:
    parent = {polygon.polygon_id: polygon.polygon_id for polygon in polygons}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def join(a: str, b: str) -> None:
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[max(root_a, root_b)] = min(root_a, root_b)

    if polygons:
        for a, b in PolygonSpatialIndex(polygons).intersecting_pairs():
            if a.layer == b.layer and a.datatype == b.datatype:
                join(a.polygon_id, b.polygon_id)

    groups: dict[str, list[str]] = {}
    for polygon_id in sorted(parent):
        groups.setdefault(find(polygon_id), []).append(polygon_id)
    return [
        ConnectivityComponent(f"component-{index}", tuple(members))
        for index, members in enumerate(sorted(groups.values()), 1)
    ]
