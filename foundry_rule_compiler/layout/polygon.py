from __future__ import annotations

from ..core import FRCError
from .edge import LayoutEdge
from .model import LayoutPolygon


def edges(polygon: LayoutPolygon) -> tuple[LayoutEdge, ...]:
    points = polygon.points_nm
    return tuple(
        LayoutEdge(f"{polygon.polygon_id}:edge-{index}", polygon.polygon_id, start, end)
        for index, (start, end) in enumerate(zip(points, points[1:] + points[:1]))
    )


def _point_on_segment(point: tuple[int, int], start: tuple[int, int], end: tuple[int, int]) -> bool:
    px, py = point
    ax, ay = start
    bx, by = end
    cross = (px - ax) * (by - ay) - (py - ay) * (bx - ax)
    return cross == 0 and min(ax, bx) <= px <= max(ax, bx) and min(ay, by) <= py <= max(ay, by)


def contains_point(
    polygon: LayoutPolygon, point: tuple[int, int], include_boundary: bool = True
) -> bool:
    if not (
        polygon.xmin_nm <= point[0] <= polygon.xmax_nm
        and polygon.ymin_nm <= point[1] <= polygon.ymax_nm
    ):
        return False
    result = False
    px, py = point
    for edge in edges(polygon):
        (ax, ay), (bx, by) = edge.start_nm, edge.end_nm
        if _point_on_segment(point, (ax, ay), (bx, by)):
            return include_boundary
        if (ay > py) != (by > py):
            cross = (px - ax) * (by - ay) - (py - ay) * (bx - ax)
            if cross * (by - ay) < 0:
                result = not result
    return result


def _orientation(a: tuple[int, int], b: tuple[int, int], c: tuple[int, int]) -> int:
    value = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return (value > 0) - (value < 0)


def segments_intersect(
    a1: tuple[int, int], a2: tuple[int, int], b1: tuple[int, int], b2: tuple[int, int]
) -> bool:
    o1, o2 = _orientation(a1, a2, b1), _orientation(a1, a2, b2)
    o3, o4 = _orientation(b1, b2, a1), _orientation(b1, b2, a2)
    if o1 != o2 and o3 != o4:
        return True
    return any(
        (
            o1 == 0 and _point_on_segment(b1, a1, a2),
            o2 == 0 and _point_on_segment(b2, a1, a2),
            o3 == 0 and _point_on_segment(a1, b1, b2),
            o4 == 0 and _point_on_segment(a2, b1, b2),
        )
    )


def intersects(a: LayoutPolygon, b: LayoutPolygon) -> bool:
    if (
        a.xmax_nm < b.xmin_nm
        or b.xmax_nm < a.xmin_nm
        or a.ymax_nm < b.ymin_nm
        or b.ymax_nm < a.ymin_nm
    ):
        return False
    if any(
        segments_intersect(edge_a.start_nm, edge_a.end_nm, edge_b.start_nm, edge_b.end_nm)
        for edge_a in edges(a)
        for edge_b in edges(b)
    ):
        return True
    return contains_point(a, b.points_nm[0]) or contains_point(b, a.points_nm[0])


def contains_polygon(region: LayoutPolygon, polygon: LayoutPolygon) -> bool:
    turns = {
        turn
        for a, b, c in zip(
            region.points_nm,
            region.points_nm[1:] + region.points_nm[:1],
            region.points_nm[2:] + region.points_nm[:2],
        )
        if (turn := _orientation(a, b, c)) != 0
    }
    if len(turns) != 1:
        raise FRCError("Polygon containment requires a convex region; complex region is unresolved")
    return all(contains_point(region, point) for point in polygon.points_nm)


def rectangular_overlap_area_nm2(a: LayoutPolygon, b: LayoutPolygon) -> int | None:
    if not (a.is_axis_aligned_rectangle and b.is_axis_aligned_rectangle):
        return None
    width = max(0, min(a.xmax_nm, b.xmax_nm) - max(a.xmin_nm, b.xmin_nm))
    height = max(0, min(a.ymax_nm, b.ymax_nm) - max(a.ymin_nm, b.ymin_nm))
    return width * height
