from __future__ import annotations

from .model import LayoutPolygon


def horizontal_gap_nm(a: LayoutPolygon, b: LayoutPolygon) -> int | None:
    vertical_overlap = min(a.ymax_nm, b.ymax_nm) - max(a.ymin_nm, b.ymin_nm)
    if vertical_overlap <= 0:
        return None
    if a.xmax_nm <= b.xmin_nm:
        return b.xmin_nm - a.xmax_nm
    if b.xmax_nm <= a.xmin_nm:
        return a.xmin_nm - b.xmax_nm
    return 0


def vertical_gap_nm(a: LayoutPolygon, b: LayoutPolygon) -> int | None:
    horizontal_overlap = min(a.xmax_nm, b.xmax_nm) - max(a.xmin_nm, b.xmin_nm)
    if horizontal_overlap <= 0:
        return None
    if a.ymax_nm <= b.ymin_nm:
        return b.ymin_nm - a.ymax_nm
    if b.ymax_nm <= a.ymin_nm:
        return a.ymin_nm - b.ymax_nm
    return 0
