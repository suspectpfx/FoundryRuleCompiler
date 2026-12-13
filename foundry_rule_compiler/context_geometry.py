"""Execute an explicit rectangular edge/region predicate on placed layout geometry.

This computes observations, not foundry approval. Legacy region predicates
require BOTH whole polygons covered; the signed backend additionally offers
explicit overlap/either/whole-facing-edge contracts, never implicit local edges.
"""

from itertools import combinations

from .conditional import evaluate, validate
from .core import FRCError
from .layout.edge_pair import RectangleSide, measure_facing_edges
from .layout.rectilinear import RectilinearRegion, WorkBudget, _merge

SIGNED_REGION_RELATIONS = {
    "both_whole_polygons_covered_by_union",
    "either_whole_polygon_covered_by_union",
    "both_polygons_positive_area_overlap_union",
    "either_polygon_positive_area_overlap_union",
    "both_whole_facing_edges_covered_by_closed_union",
}


def _whole_edge_covered(side, region, budget):
    intervals = []
    for lo, hi, ys in region.slabs:
        budget.spend(1)
        if side.tangent_axis == "Y":
            if lo <= side.position <= hi:
                intervals.extend(ys)
        elif any(a <= side.position <= b for a, b in ys):
            intervals.append((lo, hi))
    a, b = side.interval
    return any(lo <= a and hi >= b for lo, hi in _merge(intervals))


def layer(value):
    if (
        not isinstance(value, list)
        or len(value) != 2
        or any(type(v) is not int or not 0 <= v <= 65535 for v in value)
    ):
        raise FRCError("Layer requires explicit [layer, datatype] unsigned integers")
    return tuple(value)


def validate_program(program):
    if isinstance(program, dict) and program.get("backend") == "rect_interlayer_context_v1":
        from .interlayer_checks import validate_program as interlayer_program

        interlayer_program(program)
        return
    if isinstance(program, dict) and program.get("backend") == "klayout_derived_area_v1":
        from .derived_material import validate_program as derived_program

        derived_program(program)
        return
    if isinstance(program, dict) and program.get("backend") == "klayout_material_checks_v1":
        from .material_checks import validate_program as material_program

        material_program(program)
        return
    keys = {
        "occurrence_id",
        "rule_id",
        "backend",
        "target_layer",
        "normal_axis",
        "regions",
        "predicate",
        "context_pages",
    }
    native = (
        isinstance(program, dict)
        and program.get("backend") == "klayout_merged_isolated_prl_region_v1"
    )
    signed_native = (
        isinstance(program, dict) and program.get("backend") == "klayout_signed_boundary_context_v1"
    )
    if native or signed_native:
        keys = keys | {"geometry_options"}
    if not isinstance(program, dict) or set(program) != keys:
        raise FRCError("Unknown or missing context-program fields")
    for key in ("occurrence_id", "rule_id", "target_layer"):
        if not isinstance(program[key], str) or not program[key].strip():
            raise FRCError("Missing program identity")
    if program["backend"] not in (
        "rect_facing_prl_region_v1",
        "rect_signed_projection_context_v1",
        "klayout_merged_isolated_prl_region_v1",
        "klayout_signed_boundary_context_v1",
    ) or program["normal_axis"] not in ("X", "Y"):
        raise FRCError("Unsupported backend or direction; no automatic fallback")
    if not isinstance(program["regions"], dict) or len(program["regions"]) > 8:
        raise FRCError("Region declarations must be a bounded mapping")
    for field, binding in program["regions"].items():
        allowed = (
            SIGNED_REGION_RELATIONS
            if program["backend"] == "rect_signed_projection_context_v1"
            else {
                (
                    "both_whole_merged_components_covered_by_union"
                    if native
                    else "both_whole_polygons_covered_by_union"
                )
            }
        )
        if signed_native:
            from .signed_native import REGIONS

            allowed = REGIONS
        if (
            not isinstance(binding, dict)
            or set(binding) != {"layer", "relation"}
            or not isinstance(binding["layer"], str)
            or not binding["layer"].strip()
            or binding["relation"] not in allowed
        ):
            raise FRCError("Unsupported region relation; local edge/partial semantics not inferred")
    fields = validate(program["predicate"])
    expected = {"prl": "nm", "spacing": "nm", **{k: "bool" for k in program["regions"]}}
    if set(program["regions"]) & {"prl", "spacing"} or fields != expected:
        raise FRCError("Predicate observations must come only from declared geometry measurements")
    pages = program["context_pages"]
    if (
        not isinstance(pages, list)
        or not pages
        or any(type(p) is not int or p < 1 for p in pages)
        or len(pages) != len(set(pages))
    ):
        raise FRCError("Explicit unique context pages required")
    if native:
        from .klayout_context import validate_options

        validate_options(program)
    if signed_native:
        from .signed_native import validate_options

        validate_options(program)


def execute_context(layout, program, layer_map, *, max_pairs=100000, work_limit=2000000):
    validate_program(program)
    if program["backend"] == "rect_interlayer_context_v1":
        from .interlayer_checks import execute_interlayer

        return execute_interlayer(
            layout, program, layer_map, max_pairs=max_pairs, work_limit=work_limit
        )
    if program["backend"] == "klayout_derived_area_v1":
        from .derived_material import execute_derived

        return execute_derived(
            layout, program, layer_map, max_pairs=max_pairs, work_limit=work_limit
        )
    if program["backend"] == "klayout_signed_boundary_context_v1":
        from .signed_native import execute_signed_native

        return execute_signed_native(
            layout, program, layer_map, max_pairs=max_pairs, work_limit=work_limit
        )
    if program["backend"] == "klayout_material_checks_v1":
        from .material_checks import execute_material

        return execute_material(
            layout, program, layer_map, max_pairs=max_pairs, work_limit=work_limit
        )
    if program["backend"] == "klayout_merged_isolated_prl_region_v1":
        from .klayout_context import execute_native

        return execute_native(
            layout, program, layer_map, max_pairs=max_pairs, work_limit=work_limit
        )
    if layout.manifest.get("geometry_view") != "selected_top_flattened":
        raise FRCError("Context checks require one explicitly placed top")
    if type(max_pairs) is not int or not 1 <= max_pairs <= 1000000:
        raise FRCError("Invalid pair budget")
    if not isinstance(layer_map, dict):
        raise FRCError("Explicit process layer map required")
    needed = {program["target_layer"]} | {r["layer"] for r in program["regions"].values()}
    if not needed <= set(layer_map):
        raise FRCError("Missing target or region layer mapping")
    mapped = {name: layer(layer_map[name]) for name in needed}
    if len(set(mapped.values())) != len(mapped):
        raise FRCError("Aliased physical layers")
    selected = {
        name: [p for p in layout.polygons if (p.layer, p.datatype) == mapped[name]]
        for name in needed
    }
    targets = selected[program["target_layer"]]
    total_pairs = len(targets) * (len(targets) - 1) // 2
    blockers = []
    if total_pairs > max_pairs:
        blockers.append(f"Pair budget exceeded ({total_pairs}>{max_pairs}); no partial pass")
    if not targets:
        blockers.append("Target layer empty; mapping or applicability requires review")
    unsupported = {
        name: sum(not p.is_axis_aligned_rectangle for p in values)
        for name, values in selected.items()
    }
    if any(unsupported.values()):
        blockers.append(
            "Nonrectangular target/region unsupported; no bbox substitution: " + str(unsupported)
        )
    missing = sorted({b["layer"] for b in program["regions"].values() if not selected[b["layer"]]})
    if missing:
        blockers.append("Region marker layer empty; absence not approved: " + ",".join(missing))
    if blockers:
        raise FRCError("; ".join(blockers))
    budget = WorkBudget(work_limit)
    top = layout.manifest["selected_top_cell"]

    def bbox(p):
        return p.xmin_nm, p.ymin_nm, p.xmax_nm, p.ymax_nm

    regions = {
        name: RectilinearRegion.from_rectangles(
            top, [bbox(p) for p in selected[binding["layer"]]], budget
        )
        for name, binding in program["regions"].items()
    }
    memberships = {}
    interactions = {}
    for p in targets:
        region = RectilinearRegion.from_rectangles(top, [bbox(p)], budget)
        memberships[p.polygon_id] = {
            name: region.boolean(r, "AND", budget).area_nm2 == region.area_nm2
            for name, r in regions.items()
        }
        interactions[p.polygon_id] = {
            name: region.boolean(r, "AND", budget).area_nm2 > 0 for name, r in regions.items()
        }
    rows = []
    for a, b in combinations(targets, 2):
        budget.spend(1)
        identity = {
            "object_ids": [a.polygon_id, b.polygon_id],
            "objects": [a.to_dict(), b.to_dict()],
        }
        if program["normal_axis"] == "X":
            if b.xmax_nm <= a.xmin_nm:
                a, b = b, a
            separated = a.xmax_nm <= b.xmin_nm
            sides = ("RIGHT", "LEFT")
        else:
            if b.ymax_nm <= a.ymin_nm:
                a, b = b, a
            separated = a.ymax_nm <= b.ymin_nm
            sides = ("TOP", "BOTTOM")
        if not separated:
            # Could be same connected material or need notch/merged-region rules.
            rows.append(
                {
                    **identity,
                    "state": "blocked",
                    "reason": "normal_interiors_overlap_requires_other_geometry_contract",
                }
            )
            continue
        measurement = measure_facing_edges(RectangleSide(a, sides[0]), RectangleSide(b, sides[1]))
        signed = program["backend"] == "rect_signed_projection_context_v1"
        observations = {
            "prl": {
                "value": measurement["signed_projected_overlap_nm"]
                if signed
                else measurement["projected_overlap_length_nm"],
                "unit": "nm",
            },
            "spacing": {"value": measurement["normal_clearance_nm"], "unit": "nm"},
        }
        for name, r in regions.items():
            relation = program["regions"][name]["relation"]
            ma, mb = memberships[a.polygon_id][name], memberships[b.polygon_id][name]
            ia, ib = interactions[a.polygon_id][name], interactions[b.polygon_id][name]
            if relation == "either_whole_polygon_covered_by_union":
                value = ma or mb
            elif relation == "both_polygons_positive_area_overlap_union":
                value = ia and ib
            elif relation == "either_polygon_positive_area_overlap_union":
                value = ia or ib
            elif relation == "both_whole_facing_edges_covered_by_closed_union":
                value = _whole_edge_covered(
                    RectangleSide(a, sides[0]), r, budget
                ) and _whole_edge_covered(RectangleSide(b, sides[1]), r, budget)
            else:
                value = ma and mb
            observations[name] = value
        if not signed and measurement["projection_relation"] != "overlap":
            rows.append(
                {
                    **identity,
                    "state": "outside_declared_pair_domain",
                    "reason": "contract_requires_positive_parallel_projection",
                    "measurement": measurement,
                }
            )
            continue
        result = evaluate(program["predicate"], observations)
        rows.append(
            {
                **identity,
                "state": result["state"],
                "measurement": measurement,
                "observations_from_layout": observations,
                "individual_region_membership": {
                    a.polygon_id: memberships[a.polygon_id],
                    b.polygon_id: memberships[b.polygon_id],
                },
                "predicate_evaluation": result,
            }
        )
    return {
        "schema": "frc.geometry_context_execution.v1",
        "backend": program["backend"],
        "occurrence_id": program["occurrence_id"],
        "rule_id": program["rule_id"],
        "normal_axis": program["normal_axis"],
        "target_object_count": len(targets),
        "total_pair_count": total_pairs,
        "accounted_pair_count": len(rows),
        "blocked_pair_count": sum(r["state"] == "blocked" for r in rows),
        "candidate_violation_count": sum(r["state"] == "violates_candidate" for r in rows),
        "geometry_execution_complete": not any(r["state"] == "blocked" for r in rows),
        "observations_source": "placed_layout_geometry_only",
        "results": rows,
        "process_authorized": False,
        "whole_design_signoff": False,
        "claim_boundary": "Explicit disjoint rectangular facing edges; signed PRL and explicit supported region relations only when selected by backend identity. Whole facing-edge coverage is not local edge-fragment checking. No net/device/merged-edge or foundry qualification.",
    }
