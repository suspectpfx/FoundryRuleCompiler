"""Cross-check layout primitives against integer references and explicit topology."""

from dataclasses import replace
from itertools import combinations
from random import Random

import klayout.db as k
import pytest

from foundry_rule_compiler.core import FRCError
from foundry_rule_compiler.layout import LayoutPolygon, read_layout
from foundry_rule_compiler.layout import derived_geometry as sets
from foundry_rule_compiler.layout.connectivity import connected_components
from foundry_rule_compiler.layout.hierarchy import LayoutHierarchy
from foundry_rule_compiler.layout.polygon import (
    contains_point,
    intersects,
    rectangular_overlap_area_nm2,
)
from foundry_rule_compiler.layout.rectilinear import RectilinearRegion, WorkBudget
from foundry_rule_compiler.layout.region_index import RegionIndex
from foundry_rule_compiler.layout.semantic_graph import build_layout_semantic_graph
from foundry_rule_compiler.layout.spatial import horizontal_gap_nm, vertical_gap_nm
from foundry_rule_compiler.layout.spatial_index import PolygonSpatialIndex


def rect(name, x, y, r, t, layer=1):
    return LayoutPolygon(name, "TOP", layer, 0, ((x, y), (r, y), (r, t), (x, t)), x, y, r, t)


def test_index_across_scales_and_cells():
    rng = Random(782)
    shapes = []
    for i in range(100):
        x, y = rng.randrange(-100, 101), rng.randrange(-100, 101)
        shapes.append(rect(str(i), x, y, x + rng.randrange(1, 50), y + rng.randrange(1, 50)))
    # One enclosing polygon must not allocate a bucket per square nanometre.
    frame = rect("frame", -(10**9), -(10**9), 10**9, 10**9)
    shapes.extend([frame, replace(frame, polygon_id="other", cell_name="OTHER")])
    index = PolygonSpatialIndex(shapes, bucket_size_nm=1)
    expected = {
        (a.polygon_id, b.polygon_id)
        for a, b in combinations(sorted(shapes, key=lambda p: p.polygon_id), 2)
        if a.cell_name == b.cell_name
        and max(a.xmin_nm, b.xmin_nm) <= min(a.xmax_nm, b.xmax_nm)
        and max(a.ymin_nm, b.ymin_nm) <= min(a.ymax_nm, b.ymax_nm)
    }
    pairs = [(a.polygon_id, b.polygon_id) for a, b in index.intersecting_pairs()]
    assert pairs == sorted(expected)
    assert len(index.neighbors(frame)) == 100
    with pytest.raises(FRCError):
        index.query_bbox((1, 2, 0, 3))
    with pytest.raises(FRCError):
        PolygonSpatialIndex([frame, frame])


def test_layer_membership_connection_and_contact():
    a = rect("A", 0, 0, 10, 20)
    b = rect("B", 10, 5, 20, 15)
    c = rect("C", 18, 4, 22, 18)
    d = rect("D", 2, 5, 4, 10, 2)
    data = [a, b, c, d]
    assert intersects(a, b) and rectangular_overlap_area_nm2(a, b) == 0
    assert rectangular_overlap_area_nm2(b, c) == 20
    assert contains_point(a, (10, 3)) and not contains_point(a, (10, 3), False)
    assert horizontal_gap_nm(a, c) == horizontal_gap_nm(c, a) == 8
    assert vertical_gap_nm(a, c) is None and horizontal_gap_nm(a, d) == 0
    assert [x.polygon_ids for x in connected_components(data)] == [("A", "B", "C"), ("D",)]
    assert RegionIndex({"plate": a}).assign([b, d]) == {"B": [], "D": ["plate"]}
    left, right = sets.select_layer(data, 1, 0), sets.select_layer(data, 2, 0)
    hit = sets.interacting(left, right, {p.polygon_id: p for p in data}, "OVERLAP")
    assert hit.polygon_ids == {"A"}
    assert sets.difference(left, hit, "OUT").polygon_ids == {"B", "C"}
    assert not sets.intersection(left, right, "BOTH").polygon_ids
    assert sets.union(left, right, "ALL").polygon_ids == set("ABCD")


@pytest.mark.parametrize("fmt", ["gds", "oas"])
def test_hierarchy_graph_and_physical_repetitions(tmp_path, fmt):
    ly = k.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("TOP")
    leaf = ly.create_cell("UNIT")
    leaf.shapes(ly.layer(1, 0)).insert(k.Box(0, 0, 40, 50))
    for offset in (0, 100):
        top.insert(k.CellInstArray(leaf.cell_index(), k.Trans(0, offset)))
    path = tmp_path / ("hierarchy." + fmt)
    ly.write(str(path))
    tree = read_layout(path)
    hierarchy = LayoutHierarchy(tree.cells, tree.instances)
    paths = hierarchy.paths_to_cell("UNIT")
    assert paths and all(p[0] == "TOP" and p[-1] == "UNIT" for p in paths)
    with pytest.raises(FRCError, match="Cyclic"):
        LayoutHierarchy(tree.cells, (replace(tree.instances[0], referenced_cell="TOP"),))
    graph = build_layout_semantic_graph(tree)
    counts = build_layout_semantic_graph(tree, max_nodes=1)
    assert counts["node_count"] == len(graph["nodes"])
    assert counts["edge_count"] == len(graph["edges"])
    vertices = {n["node_id"] for n in graph["nodes"]}
    assert all({e["source"], e["target"]} <= vertices for e in graph["edges"])
    placed = read_layout(path, flatten=True, top_cell="TOP")
    a, b = placed.polygons
    assert vertical_gap_nm(a, b) == vertical_gap_nm(b, a) == 50


@pytest.mark.parametrize("op", ["AND", "OR", "DIFFERENCE", "XOR"])
def test_rectilinear_boolean_matches_unit_cells(op):
    rng = Random(1709)

    def operand():
        boxes = []
        cells = set()
        for _ in range(12):
            x, y = rng.randrange(-12, 10), rng.randrange(-12, 10)
            r, t = x + rng.randrange(1, 8), y + rng.randrange(1, 8)
            boxes.append((x, y, r, t))
            cells.update((i, j) for i in range(x, r) for j in range(y, t))
        return RectilinearRegion.from_rectangles("TOP", boxes), cells

    for _ in range(12):
        a, x = operand()
        b, y = operand()
        expected = {"AND": x & y, "OR": x | y, "DIFFERENCE": x - y, "XOR": x ^ y}[op]
        result = a.boolean(b, op)
        assert result.area_nm2 == len(expected)
        assert {
            (i, j)
            for left, d, r, t in result.rectangles()
            for i in range(left, r)
            for j in range(d, t)
        } == expected
        with pytest.raises(FRCError):
            a.boolean(b, op, WorkBudget(1))
