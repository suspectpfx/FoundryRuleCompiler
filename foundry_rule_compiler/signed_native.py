"""Signed facing-edge measurements on actual merged orthogonal material.

Explicit unshielded inter-component boundary-pair contract. Not a foundry edge
selection, electrical model or local-exception implementation.
"""

from itertools import combinations

from .conditional import evaluate
from .context_geometry import layer
from .core import FRCError, canonical_json, sha256_bytes
from .klayout_context import ENGINE_VERSION, _cycle, _simple_orthogonal
from .layout.bbox_tree import BoundingBoxTree
from .layout.rectilinear import WorkBudget

BACKEND = "klayout_signed_boundary_context_v1"
REGIONS = {
    "both_whole_merged_components_covered_by_union",
    "either_whole_merged_component_covered_by_union",
    "both_merged_components_positive_area_overlap_union",
    "either_merged_component_positive_area_overlap_union",
}


def validate_options(program):
    if program["geometry_options"] != {
        "material": "merged_minimum_coherence",
        "shielding": "none",
        "pair_domain": "different_merged_components",
    }:
        raise FRCError(
            "Explicit merged, minimum-coherence, unshielded inter-component contract required"
        )


def _shape(p):
    return {
        "hull_nm": _cycle([(v.x, v.y) for v in p.each_point_hull()]),
        "holes_nm": sorted(
            _cycle([(v.x, v.y) for v in p.each_point_hole(i)]) for i in range(p.holes())
        ),
    }


def execute_signed_native(layout, program, mapping, *, max_pairs=100000, work_limit=2000000):
    try:
        import klayout.db as k
    except ImportError as exc:
        raise FRCError("Pinned KLayout required") from exc
    if k.__version__ != ENGINE_VERSION:
        raise FRCError("Signed native engine version mismatch")
    if layout.manifest.get("geometry_view") != "selected_top_flattened":
        raise FRCError("One placed top required")
    if type(max_pairs) is not int or not 1 <= max_pairs <= 1000000:
        raise FRCError("Invalid signed native pair limit")
    needed = {program["target_layer"]} | {r["layer"] for r in program["regions"].values()}
    if not isinstance(mapping, dict) or not needed <= set(mapping):
        raise FRCError("Missing signed native layer binding")
    mapped = {n: layer(mapping[n]) for n in needed}
    if len(set(mapped.values())) != len(mapped):
        raise FRCError("Signed native target/region layer alias unresolved")
    budget = WorkBudget(work_limit)
    regions = {}
    originals = {}
    native = {}
    for name in needed:
        values = [p for p in layout.polygons if (p.layer, p.datatype) == mapped[name]]
        if not values:
            raise FRCError(
                "Empty signed native target/marker requires applicability review: " + name
            )
        r = k.Region()
        native[name] = {}
        originals[name] = values
        for p in values:
            _simple_orthogonal(p.points_nm, budget)
            poly = k.Polygon([k.Point(x, y) for x, y in p.points_nm])
            r.insert(poly)
            native[name][p.polygon_id] = poly
        regions[name] = r.merged(True, 1)
    target = program["target_layer"]
    tree = BoundingBoxTree(originals[target])
    components = []
    for p in regions[target].each():
        budget.spend(1)
        shape = _shape(p)
        ident = "material-" + sha256_bytes(canonical_json(shape).encode())[:32]
        b = p.bbox()
        sources = []
        for src in tree.query((b.left, b.bottom, b.right, b.top)):
            budget.spend(1)
            if (k.Region(p) & k.Region(native[target][src.polygon_id])).area() > 0:
                sources.append(src.to_dict())
        memberships = {}
        overlaps = {}
        for field, binding in program["regions"].items():
            budget.spend(1)
            region = regions[binding["layer"]]
            memberships[field] = (k.Region(p) - region).is_empty()
            overlaps[field] = (k.Region(p) & region).area() > 0
        edges = []
        # KLayout standard polygon orientation is clockwise hull, counterclockwise
        # holes; material stays on the right. Hole edges therefore work directly.
        for e in p.each_edge():
            budget.spend(1)
            a, b = (e.p1.x, e.p1.y), (e.p2.x, e.p2.y)
            if a[0] == b[0]:
                normal = "X"
                position = a[0]
                lo, hi = sorted((a[1], b[1]))
                side = "LEFT" if b[1] > a[1] else "RIGHT"
            elif a[1] == b[1]:
                normal = "Y"
                position = a[1]
                lo, hi = sorted((a[0], b[0]))
                side = "TOP" if b[0] > a[0] else "BOTTOM"
            else:
                raise FRCError("Native produced diagonal edge; no bbox substitution")
            if normal == program["normal_axis"]:
                edges.append(
                    {
                        "normal_axis": normal,
                        "position_nm": position,
                        "interval_nm": [lo, hi],
                        "side": side,
                        "points_nm": [list(a), list(b)],
                    }
                )
        components.append(
            {
                "component_id": ident,
                **shape,
                "area_nm2": str(int(p.area())),
                "source_objects": sources,
                "memberships": memberships,
                "overlaps": overlaps,
                "edges": edges,
            }
        )
    components.sort(key=lambda c: c["component_id"])
    rows = []
    comparisons = 0
    for a, b in combinations(components, 2):
        for ea in a["edges"]:
            for eb in b["edges"]:
                budget.spend(1)
                comparisons += 1
                if comparisons > max_pairs:
                    raise FRCError("Signed native edge-pair budget exceeded; no partial pass")
                first, second = (a, ea), (b, eb)
                if ea["position_nm"] > eb["position_nm"]:
                    first, second = second, first
                ca, le = first
                cb, re = second
                if (le["side"], re["side"]) != (
                    ("RIGHT", "LEFT") if program["normal_axis"] == "X" else ("TOP", "BOTTOM")
                ):
                    continue
                prl = min(le["interval_nm"][1], re["interval_nm"][1]) - max(
                    le["interval_nm"][0], re["interval_nm"][0]
                )
                gap = re["position_nm"] - le["position_nm"]
                observations = {
                    "prl": {"value": str(prl), "unit": "nm"},
                    "spacing": {"value": str(gap), "unit": "nm"},
                }
                for field, binding in program["regions"].items():
                    relation = binding["relation"]
                    values = (
                        [ca["overlaps"][field], cb["overlaps"][field]]
                        if "overlap" in relation
                        else [ca["memberships"][field], cb["memberships"][field]]
                    )
                    observations[field] = (
                        any(values) if relation.startswith("either") else all(values)
                    )
                result = evaluate(program["predicate"], observations)
                rows.append(
                    {
                        "state": result["state"],
                        "object_ids": [ca["component_id"], cb["component_id"]],
                        "edge_pair_nm": [le["points_nm"], re["points_nm"]],
                        "edges": [le, re],
                        "observations_from_layout": observations,
                        "predicate_evaluation": result,
                        "measurement": {
                            "normal_clearance_nm": str(gap),
                            "signed_projected_overlap_nm": str(prl),
                        },
                    }
                )
    return {
        "schema": "frc.geometry_context_execution.v1",
        "backend": BACKEND,
        "rule_id": program["rule_id"],
        "occurrence_id": program["occurrence_id"],
        "normal_axis": program["normal_axis"],
        "engine": {"name": "KLayout", "version": ENGINE_VERSION, "dbu_nm": 1},
        "geometry_options": program["geometry_options"],
        "material_components": components,
        "target_object_count": len(components),
        "edge_pair_comparisons": comparisons,
        "evaluated_edge_pair_count": len(rows),
        "empty_check_domain": not rows,
        "empty_check_domain_reason": "no opposite boundary pairs between distinct merged components"
        if not rows
        else None,
        "candidate_violation_count": sum(r["state"] == "violates_candidate" for r in rows),
        "blocked_pair_count": 0,
        "geometry_execution_complete": True,
        "observations_source": "placed_layout_geometry_only",
        "results": rows,
        "process_authorized": False,
        "whole_design_signoff": False,
        "claim_boundary": "Explicit unshielded opposite boundary edges of distinct minimum-coherence orthogonal components. Signed projection including negative/zero; whole-component region policies only. No same-component notch, local edge fragment, shielding, voltage or foundry qualification.",
    }
