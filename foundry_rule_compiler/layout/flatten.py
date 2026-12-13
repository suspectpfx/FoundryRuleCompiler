from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
from math import isfinite

from ..core import FRCError, canonical_json, sha256_bytes
from .model import LayoutCell, LayoutDatabase, LayoutInstance, LayoutPolygon

IDENTITY = (Fraction(1), Fraction(0), Fraction(0), Fraction(1), Fraction(0), Fraction(0))


def _compose(parent: tuple, child: tuple) -> tuple:
    a, b, c, d, x, y = parent
    e, f, g, h, u, v = child
    return (
        a * e + b * g,
        a * f + b * h,
        c * e + d * g,
        c * f + d * h,
        a * u + b * v + x,
        c * u + d * v + y,
    )


def _instance_transform(instance: LayoutInstance, offset: tuple[int, int]) -> tuple:
    angle = instance.rotation_degrees
    if not isfinite(angle) or abs(angle / 90 - round(angle / 90)) > 1e-9:
        raise FRCError(f"Only orthogonal instance rotations are supported: {instance.instance_id}")
    if not isfinite(instance.magnification) or instance.magnification <= 0:
        raise FRCError("Instance magnification must be finite and positive")
    a, b, c, d = ((1, 0, 0, 1), (0, -1, 1, 0), (-1, 0, 0, -1), (0, 1, -1, 0))[round(angle / 90) % 4]
    scale = Fraction(str(instance.magnification))
    reflected = -scale if instance.x_reflection else scale
    return (
        a * scale,
        b * reflected,
        c * scale,
        d * reflected,
        Fraction(instance.origin_nm[0] + offset[0]),
        Fraction(instance.origin_nm[1] + offset[1]),
    )


def flatten_layout(
    layout: LayoutDatabase, top_cell: str | None = None, max_polygons: int = 250000
) -> LayoutDatabase:
    """Place one top's polygon hierarchy with exact rational affine arithmetic.

    Source definitions remain traceable. Paths are explicitly unsupported; only
    orthogonal rotations are accepted. A count preflight bounds array expansion.
    """
    if max_polygons < 1:
        raise FRCError("Maximum polygon count must be positive")
    cells = {cell.name for cell in layout.cells}
    if len(cells) != len(layout.cells):
        raise FRCError("Duplicate cell name in layout")
    tops = [cell.name for cell in layout.cells if cell.is_top_level]
    if top_cell is None:
        if len(tops) != 1:
            raise FRCError(
                "Hierarchy expansion requires --top-cell when there is not exactly one top"
            )
        top_cell = tops[0]
    if top_cell not in tops:
        raise FRCError(f"Missing or non-root top cell: {top_cell}")

    polygons: dict[str, list[LayoutPolygon]] = defaultdict(list)
    children: dict[str, list[LayoutInstance]] = defaultdict(list)
    for polygon in layout.polygons:
        polygons[polygon.cell_name].append(polygon)
    for instance in layout.instances:
        if instance.parent_cell not in cells or instance.referenced_cell not in cells:
            raise FRCError("Layout instance references an unknown cell")
        children[instance.parent_cell].append(instance)
    paths = layout.manifest.get("path_count_by_cell", {})
    reachable: set[str] = set()
    counts: dict[str, tuple[int, int]] = {}

    def count(cell: str, ancestors: tuple[str, ...]) -> tuple[int, int]:
        if cell in ancestors:
            raise FRCError(f"Cyclic layout hierarchy at cell {cell}")
        if len(ancestors) >= 128:
            raise FRCError("Hierarchy exceeds supported depth of 128")
        reachable.add(cell)
        if cell in counts:
            return counts[cell]
        if paths.get(cell, 0):
            raise FRCError(f"Hierarchy contains unsupported path geometry in cell {cell}")
        total = sum(len(p.repetition_offsets_nm) for p in polygons[cell])
        instances = 0
        for instance in children[cell]:
            _instance_transform(instance, (0, 0))
            child_polygons, child_instances = count(instance.referenced_cell, ancestors + (cell,))
            repeats = len(instance.repetition_offsets_nm)
            total += repeats * child_polygons
            instances += repeats * (1 + child_instances)
            if total > max_polygons or instances > max_polygons * 4:
                raise FRCError(
                    f"Hierarchy expansion exceeds resource limit ({max_polygons} polygons)"
                )
        if total > max_polygons:
            raise FRCError(f"Hierarchy expansion exceeds resource limit ({max_polygons} polygons)")
        counts[cell] = (total, instances)
        return counts[cell]

    expected_count, expanded_instances = count(top_cell, ())
    placed: list[LayoutPolygon] = []

    def place(cell: str, transform: tuple, hierarchy: tuple[str, ...]) -> None:
        if len(hierarchy) > 255:
            raise FRCError("Hierarchy exceeds supported depth of 128")
        a, b, c, d, x, y = transform
        for polygon in polygons[cell]:
            for repeat_index, (dx, dy) in enumerate(polygon.repetition_offsets_nm):
                points = []
                for px, py in polygon.points_nm:
                    nx, ny = a * (px + dx) + b * (py + dy) + x, c * (px + dx) + d * (py + dy) + y
                    if nx.denominator != 1 or ny.denominator != 1:
                        raise FRCError(
                            f"Placed polygon is off the native 1 nm grid: {polygon.polygon_id}"
                        )
                    # Bound both positions and spans before converting to native 32-bit points.
                    if max(abs(nx), abs(ny)) > 1_000_000_000:
                        raise FRCError(
                            f"Placed coordinate exceeds the supported range: {polygon.polygon_id}"
                        )
                    points.append((int(nx), int(ny)))
                identity = {
                    "source_polygon_id": polygon.polygon_id,
                    "hierarchy_path": hierarchy,
                    "polygon_repeat": repeat_index,
                }
                ident = "placed-" + sha256_bytes(canonical_json(identity).encode())[:32]
                xs, ys = [p[0] for p in points], [p[1] for p in points]
                placed.append(
                    LayoutPolygon(
                        ident,
                        top_cell,
                        polygon.layer,
                        polygon.datatype,
                        tuple(points),
                        min(xs),
                        min(ys),
                        max(xs),
                        max(ys),
                        hierarchy,
                        source_polygon_id=polygon.polygon_id,
                        source_cell_name=cell,
                    )
                )
        for instance in children[cell]:
            for repeat_index, offset in enumerate(instance.repetition_offsets_nm):
                child_path = hierarchy + (
                    f"{instance.instance_id}[{repeat_index}]",
                    instance.referenced_cell,
                )
                place(
                    instance.referenced_cell,
                    _compose(transform, _instance_transform(instance, offset)),
                    child_path,
                )

    place(top_cell, IDENTITY, (top_cell,))
    if len(placed) != expected_count:
        raise FRCError("Hierarchy expansion count disagrees with its preflight")
    manifest = {
        **layout.manifest,
        "geometry_view": "selected_top_flattened",
        "selected_top_cell": top_cell,
        "top_level_cells": sorted(tops),
        "source_cell_count": len(layout.cells),
        "source_instance_count": len(layout.instances),
        "source_polygon_count": len(layout.polygons),
        "source_path_count": layout.manifest.get("path_count", 0),
        "reachable_cell_count": len(reachable),
        "expanded_instance_count": expanded_instances,
        "cell_count": 1,
        "instance_count": 0,
        "polygon_count": len(placed),
        "polygon_repetition_count": 0,
        "path_count": 0,
        "path_count_by_cell": {},
        "layers": sorted({f"{p.layer}:{p.datatype}" for p in placed}),
        "instance_placement_evaluation": "orthogonal_exact_rational",
        "max_polygons": max_polygons,
    }
    return LayoutDatabase(
        layout.source_format,
        layout.unit_nm,
        (LayoutCell(top_cell, True),),
        (),
        tuple(placed),
        manifest,
    )
