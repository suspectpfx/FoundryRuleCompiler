from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class LayoutCell:
    name: str
    is_top_level: bool

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Layout cell name cannot be empty")

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "is_top_level": self.is_top_level}


@dataclass(frozen=True)
class LayoutInstance:
    instance_id: str
    parent_cell: str
    referenced_cell: str
    origin_nm: tuple[int, int]
    rotation_degrees: float = 0.0
    magnification: float = 1.0
    x_reflection: bool = False
    repetition: str | None = None
    repetition_offsets_nm: tuple[tuple[int, int], ...] = ((0, 0),)

    def __post_init__(self) -> None:
        if (
            not self.instance_id.strip()
            or not self.parent_cell.strip()
            or not self.referenced_cell.strip()
        ):
            raise ValueError(
                "Layout instance requires IDs for itself, its parent, and its referenced cell"
            )
        if self.magnification <= 0:
            raise ValueError("Layout instance magnification must be positive")

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "parent_cell": self.parent_cell,
            "referenced_cell": self.referenced_cell,
            "origin_nm": list(self.origin_nm),
            "rotation_degrees": self.rotation_degrees,
            "magnification": self.magnification,
            "x_reflection": self.x_reflection,
            "repetition": self.repetition,
            "repetition_offsets_nm": [list(offset) for offset in self.repetition_offsets_nm],
        }


@dataclass(frozen=True)
class LayoutPolygon:
    polygon_id: str
    cell_name: str
    layer: int
    datatype: int
    points_nm: tuple[tuple[int, int], ...]
    xmin_nm: int
    ymin_nm: int
    xmax_nm: int
    ymax_nm: int
    hierarchy_path: tuple[str, ...] = ()
    repetition_offsets_nm: tuple[tuple[int, int], ...] = ((0, 0),)
    source_polygon_id: str | None = None
    source_cell_name: str | None = None

    def __post_init__(self) -> None:
        if not self.polygon_id.strip() or not self.cell_name.strip():
            raise ValueError("Layout polygon requires polygon and cell IDs")
        if len(self.points_nm) < 3:
            raise ValueError("Layout polygon requires at least three vertices")
        xs = [point[0] for point in self.points_nm]
        ys = [point[1] for point in self.points_nm]
        if (min(xs), min(ys), max(xs), max(ys)) != (
            self.xmin_nm,
            self.ymin_nm,
            self.xmax_nm,
            self.ymax_nm,
        ):
            raise ValueError("Layout polygon bounding box disagrees with its vertices")
        if self.doubled_area_nm2 == 0:
            raise ValueError("Layout polygon must have nonzero area")

    @property
    def width_nm(self) -> int:
        return self.xmax_nm - self.xmin_nm

    @property
    def height_nm(self) -> int:
        return self.ymax_nm - self.ymin_nm

    @property
    def is_axis_aligned_rectangle(self) -> bool:
        if len(self.points_nm) != 4:
            return False
        xs = {p[0] for p in self.points_nm}
        ys = {p[1] for p in self.points_nm}
        return (
            len(set(self.points_nm)) == 4
            and len(xs) == 2
            and len(ys) == 2
            and self.width_nm > 0
            and self.height_nm > 0
            and self.doubled_area_nm2 == 2 * self.width_nm * self.height_nm
        )

    @property
    def doubled_area_nm2(self) -> int:
        return abs(
            sum(
                x1 * y2 - x2 * y1
                for (x1, y1), (x2, y2) in zip(
                    self.points_nm, self.points_nm[1:] + self.points_nm[:1]
                )
            )
        )

    @property
    def area_nm2(self) -> Decimal:
        whole, half = divmod(self.doubled_area_nm2, 2)
        return Decimal(f"{whole}.{5 if half else 0}")

    def to_dict(self) -> dict:
        return {
            "polygon_id": self.polygon_id,
            "cell_name": self.cell_name,
            "layer": self.layer,
            "datatype": self.datatype,
            "points_nm": [list(p) for p in self.points_nm],
            "bbox_nm": [self.xmin_nm, self.ymin_nm, self.xmax_nm, self.ymax_nm],
            "width_nm": self.width_nm,
            "height_nm": self.height_nm,
            "doubled_area_nm2": self.doubled_area_nm2,
            "area_nm2": str(self.area_nm2),
            "is_axis_aligned_rectangle": self.is_axis_aligned_rectangle,
            "hierarchy_path": list(self.hierarchy_path),
            "repetition_offsets_nm": [list(offset) for offset in self.repetition_offsets_nm],
            "source_polygon_id": self.source_polygon_id,
            "source_cell_name": self.source_cell_name,
        }


@dataclass(frozen=True)
class LayoutDatabase:
    source_format: str
    unit_nm: float
    cells: tuple[LayoutCell, ...]
    instances: tuple[LayoutInstance, ...]
    polygons: tuple[LayoutPolygon, ...]
    manifest: dict[str, Any]

    def __post_init__(self) -> None:
        if self.source_format not in {"GDSII", "OASIS"}:
            raise ValueError("Unsupported layout database format")
        if self.unit_nm <= 0:
            raise ValueError("Layout database unit must be positive")
        cell_names = [cell.name for cell in self.cells]
        polygon_ids = [polygon.polygon_id for polygon in self.polygons]
        instance_ids = [instance.instance_id for instance in self.instances]
        if len(cell_names) != len(set(cell_names)):
            raise ValueError("Layout database contains duplicate cell names")
        if len(polygon_ids) != len(set(polygon_ids)):
            raise ValueError("Layout database contains duplicate polygon IDs")
        if len(instance_ids) != len(set(instance_ids)):
            raise ValueError("Layout database contains duplicate instance IDs")

    def to_dict(self, include_polygons: bool = True) -> dict[str, Any]:
        result = {
            "source_format": self.source_format,
            "unit_nm": self.unit_nm,
            "cells": [cell.to_dict() for cell in self.cells],
            "instances": [instance.to_dict() for instance in self.instances],
            "manifest": self.manifest,
        }
        if include_polygons:
            result["polygons"] = [polygon.to_dict() for polygon in self.polygons]
        return result
