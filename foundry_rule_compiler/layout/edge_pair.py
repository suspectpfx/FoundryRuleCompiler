"""Exact source-neutral facing-edge measurements, not a foundry PRL recipe."""

from dataclasses import dataclass

from ..core import FRCError
from .model import LayoutPolygon

SIDES = {"LEFT", "RIGHT", "BOTTOM", "TOP"}
OPPOSITE = {"LEFT": "RIGHT", "RIGHT": "LEFT", "BOTTOM": "TOP", "TOP": "BOTTOM"}


@dataclass(frozen=True)
class RectangleSide:
    polygon: LayoutPolygon
    side: str

    def __post_init__(self):
        if not isinstance(self.side, str) or self.side not in SIDES:
            raise FRCError("Edge selection requires explicit LEFT/RIGHT/BOTTOM/TOP")
        if not self.polygon.is_axis_aligned_rectangle:
            raise FRCError("Facing-edge contract requires rectangles; no bbox substitution")
        if any(type(v) is not int for p in self.polygon.points_nm for v in p):
            raise FRCError("Facing-edge coordinates must be exact integer nm")

    @property
    def tangent_axis(self):
        return "Y" if self.side in {"LEFT", "RIGHT"} else "X"

    @property
    def interval(self):
        p = self.polygon
        return (p.ymin_nm, p.ymax_nm) if self.tangent_axis == "Y" else (p.xmin_nm, p.xmax_nm)

    @property
    def position(self):
        p = self.polygon
        return {"LEFT": p.xmin_nm, "RIGHT": p.xmax_nm, "BOTTOM": p.ymin_nm, "TOP": p.ymax_nm}[
            self.side
        ]

    @property
    def normal_sign(self):
        return 1 if self.side in {"RIGHT", "TOP"} else -1

    def to_dict(self):
        a, b = self.interval
        points = (
            [[self.position, a], [self.position, b]]
            if self.tangent_axis == "Y"
            else [[a, self.position], [b, self.position]]
        )
        return {
            "polygon_id": self.polygon.polygon_id,
            "cell_name": self.polygon.cell_name,
            "side": self.side,
            "gds_layer": self.polygon.layer,
            "gds_datatype": self.polygon.datatype,
            "endpoints_nm": points,
            "tangent_axis": self.tangent_axis,
            "hierarchy_path": list(self.polygon.hierarchy_path),
            "source_polygon_id": self.polygon.source_polygon_id,
            "source_cell_name": self.polygon.source_cell_name,
        }


def measure_facing_edges(a: RectangleSide, b: RectangleSide) -> dict:
    if a.polygon.cell_name != b.polygon.cell_name:
        raise FRCError("Facing edges must belong to the same fully placed cell")
    if a.polygon.polygon_id == b.polygon.polygon_id:
        raise FRCError("Same-object edge measurements need a separate notch/width contract")
    if OPPOSITE[a.side] != b.side:
        raise FRCError("Selected rectangle edges must have opposite parallel normals")
    normal_gap = (b.position - a.position) * a.normal_sign
    if normal_gap < 0:
        raise FRCError("Selected edges face away or have overlapping normal interiors")
    signed = min(a.interval[1], b.interval[1]) - max(a.interval[0], b.interval[0])
    overlap, gap = max(0, signed), max(0, -signed)
    return {
        "edge_a": a.to_dict(),
        "edge_b": b.to_dict(),
        "normal_axis": "X" if a.tangent_axis == "Y" else "Y",
        "tangent_axis": a.tangent_axis,
        "signed_projected_overlap_nm": str(signed),
        "projection_relation": "overlap"
        if signed > 0
        else "endpoint_touch"
        if signed == 0
        else "separated",
        "projected_overlap_length_nm": str(overlap),
        "longitudinal_gap_nm": str(gap),
        "normal_clearance_nm": str(normal_gap),
        "minimum_segment_distance_squared_nm2": str(normal_gap * normal_gap + gap * gap),
        "contract": "rectangular_facing_edges_signed_projection_v1",
    }
