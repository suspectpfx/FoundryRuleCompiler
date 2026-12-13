from __future__ import annotations

from dataclasses import dataclass

from .model import LayoutPolygon
from .polygon import intersects
from .spatial_index import PolygonSpatialIndex


@dataclass(frozen=True)
class DerivedGeometry:
    """Object-selection set, not a clipped geometric region.

    The legacy union/intersection/difference below operate on IDs. Use
    RectilinearRegion for exact filled-area Boolean operations.
    """

    name: str
    polygon_ids: frozenset[str]
    derivation: str


def select_layer(
    polygons: list[LayoutPolygon] | tuple[LayoutPolygon, ...], layer: int, datatype: int
) -> DerivedGeometry:
    return DerivedGeometry(
        f"LAYER_{layer}_{datatype}",
        frozenset(
            polygon.polygon_id
            for polygon in polygons
            if polygon.layer == layer and polygon.datatype == datatype
        ),
        f"layer == {layer} and datatype == {datatype}",
    )


def union(a: DerivedGeometry, b: DerivedGeometry, name: str) -> DerivedGeometry:
    return DerivedGeometry(name, a.polygon_ids | b.polygon_ids, f"OR({a.name},{b.name})")


def intersection(a: DerivedGeometry, b: DerivedGeometry, name: str) -> DerivedGeometry:
    return DerivedGeometry(name, a.polygon_ids & b.polygon_ids, f"AND({a.name},{b.name})")


def difference(a: DerivedGeometry, b: DerivedGeometry, name: str) -> DerivedGeometry:
    return DerivedGeometry(name, a.polygon_ids - b.polygon_ids, f"NOT({a.name},{b.name})")


def interacting(
    source: DerivedGeometry,
    target: DerivedGeometry,
    polygons: dict[str, LayoutPolygon],
    name: str,
) -> DerivedGeometry:
    target_polygons = [polygons[item] for item in target.polygon_ids]
    index = PolygonSpatialIndex(target_polygons) if target_polygons else None
    selected: set[str] = set()
    if index is not None:
        for source_id in source.polygon_ids:
            polygon = polygons[source_id]
            if any(
                intersects(polygon, candidate)
                for candidate in index.query_bbox(
                    (polygon.xmin_nm, polygon.ymin_nm, polygon.xmax_nm, polygon.ymax_nm),
                    cell_name=polygon.cell_name,
                )
            ):
                selected.add(source_id)
    return DerivedGeometry(name, frozenset(selected), f"INTERACT({source.name},{target.name})")
