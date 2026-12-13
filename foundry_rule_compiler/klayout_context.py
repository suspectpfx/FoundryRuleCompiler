"""Bounded native merged-polygon violation search, with explicit candidate semantics.

This is a KLayout diagnostic backend, not the foundry reference flow. Database
units are integer nm. Only simple orthogonal inputs and positive parallel
projection between DIFFERENT merged components are in the declared domain.
"""

from collections import defaultdict
from math import ceil

from .conditional import evaluate, number
from .core import FRCError, canonical_json, sha256_bytes
from .layout.bbox_tree import BoundingBoxTree
from .layout.rectilinear import WorkBudget

BACKEND = "klayout_merged_isolated_prl_region_v1"
ENGINE_VERSION = "0.30.2"


def threshold(program):
    expr = program["predicate"]["requirement"]
    if (
        set(expr) != {"compare", "field", "unit", "value"}
        or expr["compare"] != "gte"
        or expr["field"] != "spacing"
        or expr["unit"] != "nm"
    ):
        raise FRCError("Native violation search requires exactly spacing >= threshold in nm")
    value = number(expr["value"])
    if not 0 < value <= 10000000:
        raise FRCError("Native spacing threshold outside bounded positive domain")
    return value


def validate_options(program):
    if program.get("geometry_options") != {"material": "merged", "shielded": True} and program.get(
        "geometry_options"
    ) != {"material": "merged", "shielded": False}:
        raise FRCError("Explicit merged material and boolean shielding options required")
    if type(program["geometry_options"]["shielded"]) is not bool:
        raise FRCError("Shielding must be boolean")
    threshold(program)


def _simple_orthogonal(points, budget):
    n = len(points)
    if n < 4 or len(set(points)) != n:
        raise FRCError("Native input must be a simple nondegenerate orthogonal polygon")
    if any(type(v) is not int or abs(v) > 2**30 - 1 for p in points for v in p):
        raise FRCError("Native coordinates outside bounded integer-nm domain")
    edges = list(zip(points, points[1:] + points[:1]))
    for a, b in edges:
        if (a[0] == b[0]) == (a[1] == b[1]):
            raise FRCError("Diagonal or degenerate native input edge unsupported")
    for i, (a, b) in enumerate(edges):
        for j in range(i + 1, n):
            budget.spend(1)
            c, d = edges[j]
            if j == i + 1 or (i == 0 and j == n - 1):
                # Adjacent collinear reversal overlaps; harmless redundant vertices
                # in a straight segment are accepted.
                if a[0] == b[0] == c[0] == d[0] or a[1] == b[1] == c[1] == d[1]:
                    axis = 1 if a[0] == b[0] else 0
                    if min(max(a[axis], b[axis]), max(c[axis], d[axis])) > max(
                        min(a[axis], b[axis]), min(c[axis], d[axis])
                    ):
                        raise FRCError("Overlapping adjacent native polygon edges")
                continue
            if max(min(a[0], b[0]), min(c[0], d[0])) <= min(
                max(a[0], b[0]), max(c[0], d[0])
            ) and max(min(a[1], b[1]), min(c[1], d[1])) <= min(max(a[1], b[1]), max(c[1], d[1])):
                raise FRCError("Self-intersection or nonadjacent contact in native polygon")
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in edges) == 0:
        raise FRCError("Native polygon has zero area")


def _points(edge):
    return [[edge.p1.x, edge.p1.y], [edge.p2.x, edge.p2.y]]


def _line(edge):
    a, b = _points(edge)
    if a[0] == b[0]:
        return ("X", a[0], min(a[1], b[1]), max(a[1], b[1]))
    if a[1] == b[1]:
        return ("Y", a[1], min(a[0], b[0]), max(a[0], b[0]))
    raise FRCError("Native engine produced an unsupported diagonal edge")


def _cycle(points):
    """Canonical cyclic serialization independent of start vertex and winding."""
    seq = [list(p) for p in points]
    index = min(range(len(seq)), key=lambda i: seq[i])
    forward = seq[index:] + seq[:index]
    rev = list(reversed(seq))
    index = min(range(len(rev)), key=lambda i: rev[i])
    return min(forward, rev[index:] + rev[:index])


def execute_native(layout, program, layer_map, *, max_pairs=100000, work_limit=2000000):
    # Caller has already validated the complete program and layer declarations.
    from .context_geometry import layer

    try:
        import klayout.db as k
    except ImportError as exc:
        raise FRCError("Pinned KLayout physical backend is not installed") from exc
    if k.__version__ != ENGINE_VERSION:
        raise FRCError("KLayout version differs from qualified software-test pin: " + k.__version__)
    if layout.manifest.get("geometry_view") != "selected_top_flattened":
        raise FRCError("Native check requires one explicitly placed top")
    if type(max_pairs) is not int or not 1 <= max_pairs <= 1000000:
        raise FRCError("Invalid native result-pair limit")
    needed = {program["target_layer"]} | {b["layer"] for b in program["regions"].values()}
    if not isinstance(layer_map, dict) or not needed <= set(layer_map):
        raise FRCError("Missing native target/region mapping")
    mapped = {name: layer(layer_map[name]) for name in needed}
    if len(set(mapped.values())) != len(mapped):
        raise FRCError("Native logical layers are aliased")
    budget = WorkBudget(work_limit)
    source = {}
    regions = {}
    for name in sorted(needed):
        source[name] = []
        r = k.Region()
        for p in layout.polygons:
            if (p.layer, p.datatype) != mapped[name]:
                continue
            _simple_orthogonal(p.points_nm, budget)
            native = k.Polygon([k.Point(x, y) for x, y in p.points_nm])
            r.insert(native)
            source[name].append((p, native))
        regions[name] = r.merged()
    targets = source[program["target_layer"]]
    if not targets:
        raise FRCError("Native target empty; mapping or applicability requires review")
    missing = sorted(name for name in needed - {program["target_layer"]} if not source[name])
    components = {}
    edge_index = defaultdict(list)
    target_index = BoundingBoxTree([p for p, _ in targets])
    native_by_id = {p.polygon_id: native for p, native in targets}
    for poly in regions[program["target_layer"]].each():
        shape = {
            "hull_nm": _cycle([(p.x, p.y) for p in poly.each_point_hull()]),
            "holes_nm": sorted(
                _cycle([(p.x, p.y) for p in poly.each_point_hole(i)]) for i in range(poly.holes())
            ),
        }
        ident = "merged-" + sha256_bytes(canonical_json(shape).encode())[:32]
        part = k.Region(poly)
        originals = []
        bounds = poly.bbox()
        for p in target_index.query((bounds.left, bounds.bottom, bounds.right, bounds.top)):
            budget.spend(1)
            # Use bounds only to reject noninteracting candidates, then exact area.
            if (
                p.xmax_nm <= poly.bbox().left
                or p.xmin_nm >= poly.bbox().right
                or p.ymax_nm <= poly.bbox().bottom
                or p.ymin_nm >= poly.bbox().top
            ):
                continue
            if not (part & k.Region(native_by_id[p.polygon_id])).is_empty():
                originals.append(p.to_dict())
        originals.sort(key=lambda p: p["polygon_id"])
        membership = {
            field: None
            if binding["layer"] in missing
            else (part - regions[binding["layer"]]).is_empty()
            for field, binding in program["regions"].items()
        }
        components[ident] = {
            "component_id": ident,
            **shape,
            "source_objects": originals,
            "region_membership": membership,
            "area_nm2": str(poly.area()),
        }
        for edge in poly.each_edge():
            axis, normal, lo, hi = _line(edge)
            edge_index[(axis, normal)].append((lo, hi, ident))

    def locate(edge):
        axis, normal, lo, hi = _line(edge)
        ids = {ident for a, b, ident in edge_index[(axis, normal)] if a <= lo and hi <= b}
        if len(ids) != 1:
            raise FRCError("Native pair edge lacks unique merged-component provenance")
        return next(iter(ids))

    limit = threshold(program)
    search_distance = ceil(limit)
    # This enumerates all native isolated spacing violations below ceil(threshold).
    # Integer axial gaps imply gap<threshold iff gap<ceil(threshold), so this is
    # a complete violation superset. No all-pairs table or implicit pass is used.
    pairs = regions[program["target_layer"]].isolated_check(
        search_distance,
        True,
        k.Region.Projection,
        90,
        0,
        None,
        program["geometry_options"]["shielded"],
    )
    rows = []
    native_count = pairs.size()
    filtered = 0
    if native_count > max_pairs:
        raise FRCError("Native result-pair limit exceeded; no partial pass")
    for pair in pairs.each():
        a, b = pair.first, pair.second
        la, lb = _line(a), _line(b)
        if la[0] != program["normal_axis"] or lb[0] != program["normal_axis"]:
            filtered += 1
            continue
        prl = min(la[3], lb[3]) - max(la[2], lb[2])
        if prl <= 0:
            filtered += 1
            continue
        ca, cb = locate(a), locate(b)
        if ca == cb:
            raise FRCError("Native isolated check unexpectedly produced an intra-component pair")
        ids = sorted([ca, cb])
        edge_pair = sorted([_points(a), _points(b)])
        observations = {
            "prl": {"value": str(prl), "unit": "nm"},
            "spacing": {"value": str(abs(la[1] - lb[1])), "unit": "nm"},
        }
        for field in program["regions"]:
            va, vb = (
                components[ca]["region_membership"][field],
                components[cb]["region_membership"][field],
            )
            observations[field] = (
                False if va is False or vb is False else None if va is None or vb is None else True
            )
        result = evaluate(program["predicate"], observations)
        rows.append(
            {
                "object_ids": ids,
                "objects": [components[i] for i in ids],
                "edge_pair_nm": edge_pair,
                "state": result["state"],
                "measurement": {
                    "normal_axis": program["normal_axis"],
                    "normal_clearance_nm": observations["spacing"]["value"],
                    "projected_overlap_length_nm": str(prl),
                    "projection_relation": "overlap",
                    "unit": "nm",
                    "whole_merged_boundary_edges": True,
                },
                "observations_from_layout": observations,
                "predicate_evaluation": result,
            }
        )
    rows.sort(key=lambda r: canonical_json({"ids": r["object_ids"], "edges": r["edge_pair_nm"]}))
    unknown = sum(r["state"] == "unknown" for r in rows)
    return {
        "schema": "frc.geometry_context_execution.v1",
        "backend": BACKEND,
        "engine": {"name": "KLayout", "version": k.__version__, "dbu_nm": 1},
        "occurrence_id": program["occurrence_id"],
        "rule_id": program["rule_id"],
        "normal_axis": program["normal_axis"],
        "geometry_options": program["geometry_options"],
        "target_object_count": len(targets),
        "merged_component_count": len(components),
        "nonrectangular_input_count": sum(not p.is_axis_aligned_rectangle for p, _ in targets),
        "candidate_search_contract": "all isolated merged-component projection spacing errors below ceil(required_spacing); positive axial PRL only",
        "native_spacing_error_count": native_count,
        "outside_declared_axis_or_prl_count": filtered,
        "accounted_native_error_count": len(rows) + filtered,
        "evaluated_context_pair_count": len(rows),
        "search_distance_nm": search_distance,
        "required_spacing_nm": str(limit),
        "empty_region_layers": missing,
        "empty_region_semantics": "unknown, never coerced to false",
        "blocked_pair_count": unknown,
        "candidate_violation_count": sum(r["state"] == "violates_candidate" for r in rows),
        "geometry_execution_complete": not unknown,
        "observations_source": "placed_layout_geometry_only",
        "merged_components": list(components.values()),
        "results": rows,
        "process_authorized": False,
        "whole_design_signoff": False,
        "claim_boundary": "Candidate isolated spacing on simple orthogonal merged material; excludes notch, diagonal/EOL, devices and foundry qualification.",
    }
