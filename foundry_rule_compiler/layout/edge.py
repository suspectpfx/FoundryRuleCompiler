from __future__ import annotations

from dataclasses import dataclass
from math import hypot
from typing import Any


@dataclass(frozen=True)
class LayoutEdge:
    edge_id: str
    polygon_id: str
    start_nm: tuple[int, int]
    end_nm: tuple[int, int]

    @property
    def dx_nm(self) -> int:
        return self.end_nm[0] - self.start_nm[0]

    @property
    def dy_nm(self) -> int:
        return self.end_nm[1] - self.start_nm[1]

    @property
    def orientation(self) -> str:
        if self.dy_nm == 0 and self.dx_nm != 0:
            return "HORIZONTAL"
        if self.dx_nm == 0 and self.dy_nm != 0:
            return "VERTICAL"
        return "OTHER"

    @property
    def length_nm(self) -> float:
        return hypot(self.dx_nm, self.dy_nm)

    @property
    def squared_length_nm2(self) -> int:
        return self.dx_nm * self.dx_nm + self.dy_nm * self.dy_nm

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "polygon_id": self.polygon_id,
            "start_nm": list(self.start_nm),
            "end_nm": list(self.end_nm),
            "orientation": self.orientation,
            "squared_length_nm2": self.squared_length_nm2,
            "length_nm": self.length_nm,
        }
