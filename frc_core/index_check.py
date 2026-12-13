"""Differential check for the spacing index on a synthetic array of rectangles."""

from collections import Counter
from itertools import combinations
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

import klayout.db as k

from foundry_rule_compiler.layout import read_layout

from .backends.semantic_program import Geometry

Box = tuple[int, int, int, int]
Signature = tuple[str, Box, Box, int, int]


def _array() -> list[Box]:
    # A lattice prevents material merges. Jitter varies gaps and projections
    # independently in both directions, including across index partitions.
    rng = Random(72109)
    boxes = []
    for i in range(-8, 8):
        for j in range(-8, 8):
            x = i * 257 + rng.randint(-20, 20)
            y = j * 263 + rng.randint(-20, 20)
            boxes.append((x, y, x + rng.randint(144, 213), y + rng.randint(144, 213)))
    return boxes


def _expected(boxes: list[Box]) -> Counter[Signature]:
    """Enumerate unordered pairs from input coordinates without geometry libraries."""
    result: Counter[Signature] = Counter()
    for a, b in combinations(sorted(boxes), 2):
        for n, axis in enumerate("XY"):
            t = 1 - n
            gap = max(a[n], b[n]) - min(a[n + 2], b[n + 2])
            overlap = min(a[t + 2], b[t + 2]) - max(a[t], b[t])
            if 0 <= gap < 73 and overlap >= 137:
                result[(axis, a, b, gap, overlap)] += 1
    return result


def _signature(row: dict) -> Signature:
    def box(obj: dict) -> Box:
        x, y = zip(*obj["hull_nm"])
        return min(x), min(y), max(x), max(y)

    a, b = sorted(map(box, row["objects"]))
    measurement = row["measurement"]
    return (
        row["axis"],
        a,
        b,
        int(measurement["normal_spacing_nm"]),
        int(measurement["signed_prl_nm"]),
    )


def compare_index(program: dict) -> dict:
    """Compare reporting paths, measurements and pair counts on identical inputs."""
    boxes = _array()
    expected = _expected(boxes)
    layout = k.Layout()
    layout.dbu = 0.001
    cell = layout.create_cell("ARRAY")
    layer = cell.shapes(layout.layer(7, 1))
    for box in boxes:
        layer.insert(k.Box(*box))
    counts = {}
    with TemporaryDirectory() as folder:
        for fmt in ("gds", "oas"):
            path = Path(folder) / f"array.{fmt}"
            layout.write(str(path))
            placed = read_layout(path, flatten=True, top_cell="ARRAY")
            engine = Geometry(placed, {"PLATE": [7, 1]}, k)
            indexed = engine.run(program)
            exhaustive = engine.run(program, indexed=False)
            if indexed["results"] != exhaustive["results"]:
                raise AssertionError(f"{fmt}: index changed the reported edge pairs")
            actual = Counter(map(_signature, indexed["results"]))
            if actual != expected:
                raise AssertionError(
                    f"{fmt}: missing {sum((expected - actual).values())}, extra {sum((actual - expected).values())}"
                )
            counts[fmt] = {
                "findings": sum(actual.values()),
                "indexed_comparisons": indexed["candidate_comparisons"],
                "exhaustive_comparisons": exhaustive["candidate_comparisons"],
            }
    return {"rectangles": len(boxes), "formats": counts}
