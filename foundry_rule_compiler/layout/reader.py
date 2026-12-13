from __future__ import annotations

from math import degrees, isfinite
from pathlib import Path

from ..core import FRCError, sha256_file
from .model import LayoutCell, LayoutDatabase, LayoutInstance, LayoutPolygon


def _gdstk():
    try:
        import gdstk
    except ImportError as exc:
        raise FRCError(
            "gdstk is required for GDSII layout inspection; install the physical extra"
        ) from exc
    return gdstk


def _integer_nm(value: float, unit_nm: float, context: str) -> int:
    converted = float(value) * unit_nm
    if not isfinite(converted):
        raise FRCError(f"Non-finite layout coordinate in {context}")
    nearest = round(converted)
    if abs(converted - nearest) > 1e-6:
        raise FRCError(f"Layout coordinate in {context} is off the native 1 nm grid")
    return nearest


def _repetition_offsets(
    repetition, unit_nm: float, context: str, limit: int
) -> tuple[tuple[int, int], ...]:
    if repetition is None or repetition.size == 0:
        return ((0, 0),)
    if repetition.size > limit:
        raise FRCError(f"Repetition exceeds resource limit in {context}")
    return tuple(
        (_integer_nm(x, unit_nm, context), _integer_nm(y, unit_nm, context))
        for x, y in repetition.get_offsets()
    )


def _read_layout(path: Path, source_format: str, max_polygons: int = 250000) -> LayoutDatabase:
    if not path.is_file():
        raise FRCError("Layout file does not exist")
    gdstk = _gdstk()
    if source_format == "GDSII":
        library = gdstk.read_gds(str(path))
    elif source_format == "OASIS":
        reader = getattr(gdstk, "read_oas", None)
        if reader is None:
            raise FRCError("Installed gdstk does not support OASIS input")
        library = reader(str(path))
    else:
        raise FRCError(f"Unsupported layout format: {source_format}")

    unit_nm = float(library.unit) * 1_000_000_000
    top_level_names = {cell.name for cell in library.top_level()}
    cells = tuple(
        LayoutCell(cell.name, cell.name in top_level_names)
        for cell in sorted(library.cells, key=lambda item: item.name)
    )
    if len({c.name for c in cells}) != len(cells):
        raise FRCError("Duplicate cell names make hierarchy placement ambiguous")
    instances: list[LayoutInstance] = []
    for cell in sorted(library.cells, key=lambda item: item.name):
        for index, reference in enumerate(cell.references, 1):
            referenced = getattr(reference, "cell_name", None)
            if referenced is None:
                referenced_cell = getattr(reference, "cell", None)
                referenced = getattr(referenced_cell, "name", str(referenced_cell))
            origin = getattr(reference, "origin", (0.0, 0.0))
            rotation = getattr(reference, "rotation", 0.0) or 0.0
            repetition = getattr(reference, "repetition", None)
            instances.append(
                LayoutInstance(
                    instance_id=f"{cell.name}:instance-{index}",
                    parent_cell=cell.name,
                    referenced_cell=str(referenced),
                    origin_nm=(
                        _integer_nm(origin[0], unit_nm, f"instance {cell.name}:{index} X origin"),
                        _integer_nm(origin[1], unit_nm, f"instance {cell.name}:{index} Y origin"),
                    ),
                    rotation_degrees=degrees(float(rotation)),
                    magnification=float(getattr(reference, "magnification", 1.0)),
                    x_reflection=bool(getattr(reference, "x_reflection", False)),
                    repetition=None if repetition is None else str(repetition),
                    repetition_offsets_nm=_repetition_offsets(
                        repetition, unit_nm, f"instance {cell.name}:{index}", max_polygons
                    ),
                )
            )

    polygons: list[LayoutPolygon] = []
    counter = 0
    for cell in sorted(library.cells, key=lambda item: item.name):
        for polygon in cell.polygons:
            bbox = polygon.bounding_box()
            if bbox is None:
                continue
            if counter >= max_polygons:
                raise FRCError("Layout polygon count exceeds resource limit")
            counter += 1
            points_nm = tuple(
                (
                    _integer_nm(x, unit_nm, f"polygon {counter} X vertex"),
                    _integer_nm(y, unit_nm, f"polygon {counter} Y vertex"),
                )
                for x, y in polygon.points
            )
            xmin = min(x for x, _ in points_nm)
            ymin = min(y for _, y in points_nm)
            xmax = max(x for x, _ in points_nm)
            ymax = max(y for _, y in points_nm)
            polygons.append(
                LayoutPolygon(
                    polygon_id=f"poly-{counter}",
                    cell_name=cell.name,
                    layer=int(polygon.layer),
                    datatype=int(polygon.datatype),
                    points_nm=points_nm,
                    xmin_nm=xmin,
                    ymin_nm=ymin,
                    xmax_nm=xmax,
                    ymax_nm=ymax,
                    hierarchy_path=(cell.name,),
                    repetition_offsets_nm=_repetition_offsets(
                        polygon.repetition, unit_nm, f"polygon {counter}", max_polygons
                    ),
                )
            )
    manifest = {
        "layout_path": str(path),
        "layout_sha256": sha256_file(path),
        "source_format": source_format,
        "unit_nm": unit_nm,
        "native_coordinate_grid_nm": 1,
        "cell_count": len(cells),
        "top_level_cells": sorted(top_level_names),
        "instance_count": len(instances),
        "polygon_count": len(polygons),
        "polygon_repetition_count": sum(len(p.repetition_offsets_nm) > 1 for p in polygons),
        "path_count": sum(len(cell.paths) for cell in library.cells),
        "path_count_by_cell": {cell.name: len(cell.paths) for cell in library.cells if cell.paths},
        "layers": sorted({f"{p.layer}:{p.datatype}" for p in polygons}),
        "geometry_view": "cell_definitions_unflattened",
        "instance_placement_evaluation": "unsupported",
    }
    return LayoutDatabase(
        source_format, unit_nm, cells, tuple(instances), tuple(polygons), manifest
    )


def read_layout(
    path: Path, *, flatten: bool = False, top_cell: str | None = None, max_polygons: int = 250000
) -> LayoutDatabase:
    if max_polygons < 1:
        raise FRCError("Maximum polygon count must be positive")
    if top_cell is not None and not flatten:
        raise FRCError("--top-cell requires --flatten")
    suffix = path.suffix.lower()
    if suffix in {".gds", ".gdsii"}:
        layout = _read_layout(path, "GDSII", max_polygons)
    elif suffix in {".oas", ".oasis"}:
        layout = _read_layout(path, "OASIS", max_polygons)
    else:
        raise FRCError("Layout input must use .gds, .gdsii, .oas, or .oasis")
    if flatten:
        from .flatten import flatten_layout

        return flatten_layout(layout, top_cell, max_polygons)
    return layout


def read_gds(path: Path) -> tuple[list[LayoutPolygon], dict]:
    layout = _read_layout(path, "GDSII")
    return list(layout.polygons), layout.manifest
