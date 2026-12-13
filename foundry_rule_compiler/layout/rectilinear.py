"""Exact regularized Boolean regions made from integer-nm rectangles.

Regions are filled areas, not object-ID sets. Zero-area edge/point contacts do
not survive intersection; this is not TOUCH, connectivity, or foundry authority.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from ..core import FRCError

Interval = tuple[int, int]
Slab = tuple[int, int, tuple[Interval, ...]]


@dataclass
class WorkBudget:
    limit: int = 2000000
    used: int = 0

    def __post_init__(self):
        if type(self.limit) is not int or self.limit < 1:
            raise FRCError("Region work limit must be a positive integer")

    def spend(self, amount: int):
        self.used += amount
        if self.used > self.limit:
            raise FRCError(f"Region Boolean work exceeds resource limit ({self.limit})")


def _append(slabs: list[Slab], left: int, right: int, intervals: tuple[Interval, ...]):
    if not intervals:
        return
    if slabs and slabs[-1][1] == left and slabs[-1][2] == intervals:
        slabs[-1] = (slabs[-1][0], right, intervals)
    else:
        slabs.append((left, right, intervals))


def _merge(intervals) -> tuple[Interval, ...]:
    result = []
    for lo, hi in sorted(intervals):
        if result and lo <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], hi))
        else:
            result.append((lo, hi))
    return tuple(result)


def _interval_boolean(
    a: tuple[Interval, ...], b: tuple[Interval, ...], op: str
) -> tuple[Interval, ...]:
    events = defaultdict(lambda: [0, 0])
    for index, intervals in enumerate((a, b)):
        for lo, hi in intervals:
            events[lo][index] += 1
            events[hi][index] -= 1
    active = [0, 0]
    previous = None
    result = []
    for y, delta in sorted(events.items()):
        inside = (
            (active[0] > 0 or active[1] > 0)
            if op == "OR"
            else (active[0] > 0 and active[1] > 0)
            if op == "AND"
            else (active[0] > 0 and active[1] == 0)
            if op == "DIFFERENCE"
            else ((active[0] > 0) != (active[1] > 0))
        )
        if inside and previous is not None and previous < y:
            if result and result[-1][1] == previous:
                result[-1] = (result[-1][0], y)
            else:
                result.append((previous, y))
        active[0] += delta[0]
        active[1] += delta[1]
        previous = y
    return tuple(result)


@dataclass(frozen=True)
class RectilinearRegion:
    cell_name: str
    slabs: tuple[Slab, ...]

    def __post_init__(self):
        if not isinstance(self.cell_name, str) or not self.cell_name.strip():
            raise FRCError("Region requires an explicit placed cell")
        last = None
        for lo, hi, intervals in self.slabs:
            if type(lo) is not int or type(hi) is not int or lo >= hi or not intervals:
                raise FRCError("Region has an invalid integer-nm slab")
            if last and (lo < last[1] or (lo == last[1] and intervals == last[2])):
                raise FRCError("Region slabs are overlapping or noncanonical")
            y_previous = None
            for ylo, yhi in intervals:
                if (
                    type(ylo) is not int
                    or type(yhi) is not int
                    or ylo >= yhi
                    or (y_previous is not None and ylo <= y_previous)
                ):
                    raise FRCError("Region intervals are invalid or noncanonical")
                y_previous = yhi
            last = (lo, hi, intervals)

    @classmethod
    def from_rectangles(cls, cell_name: str, rectangles, budget: WorkBudget | None = None):
        budget = budget if budget is not None else WorkBudget()
        events = defaultdict(Counter)
        for rectangle in rectangles:
            budget.spend(1)
            if len(rectangle) != 4 or any(type(v) is not int for v in rectangle):
                raise FRCError("Region rectangles require four integer-nm bounds")
            x1, y1, x2, y2 = rectangle
            if x1 >= x2 or y1 >= y2:
                raise FRCError("Region rectangle must have positive area")
            events[x1][(y1, y2)] += 1
            events[x2][(y1, y2)] -= 1
        active = Counter()
        slabs = []
        xs = sorted(events)
        for index, x in enumerate(xs):
            for interval, delta in events[x].items():
                active[interval] += delta
                if active[interval] == 0:
                    del active[interval]
                elif active[interval] < 0:
                    raise FRCError("Invalid region sweep event accounting")
            budget.spend(len(active) + len(events[x]))
            if index + 1 < len(xs):
                _append(slabs, x, xs[index + 1], _merge(active))
        if active:
            raise FRCError("Region sweep has unclosed rectangles")
        return cls(cell_name, tuple(slabs))

    def boolean(self, other: RectilinearRegion, op: str, budget: WorkBudget | None = None):
        if not isinstance(op, str) or op not in {"AND", "OR", "DIFFERENCE", "XOR"}:
            raise FRCError("Region operation must be AND, OR, DIFFERENCE, or XOR")
        if self.cell_name != other.cell_name:
            raise FRCError("Cannot combine regions in different unplaced cells")
        budget = budget if budget is not None else WorkBudget()
        xs = sorted({x for region in (self, other) for slab in region.slabs for x in slab[:2]})
        cursors = [0, 0]
        slabs = []
        for index, x in enumerate(xs[:-1]):
            operands = []
            for i, region in enumerate((self, other)):
                while cursors[i] < len(region.slabs) and region.slabs[cursors[i]][1] <= x:
                    cursors[i] += 1
                slab = region.slabs[cursors[i]] if cursors[i] < len(region.slabs) else None
                operands.append(slab[2] if slab and slab[0] <= x < slab[1] else ())
            budget.spend(1 + sum(len(v) for v in operands))
            _append(slabs, x, xs[index + 1], _interval_boolean(*operands, op))
        return RectilinearRegion(self.cell_name, tuple(slabs))

    @property
    def area_nm2(self) -> int:
        return sum(
            (hi - lo) * sum(yhi - ylo for ylo, yhi in intervals) for lo, hi, intervals in self.slabs
        )

    def rectangles(self) -> tuple[tuple[int, int, int, int], ...]:
        return tuple(
            (lo, ylo, hi, yhi) for lo, hi, intervals in self.slabs for ylo, yhi in intervals
        )

    def to_dict(self) -> dict:
        return {
            "cell_name": self.cell_name,
            "area_nm2": str(self.area_nm2),
            "normalized_unit": "nm2",
            "slabs": [[lo, hi, [list(v) for v in intervals]] for lo, hi, intervals in self.slabs],
            "rectangle_count": sum(len(s[2]) for s in self.slabs),
            "geometry_basis": "regularized_rectilinear_filled_region",
        }
