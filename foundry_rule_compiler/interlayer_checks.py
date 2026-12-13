"""Explicit two-layer rectangular overlap/extension from placed geometry.

This contract measures every cross-layer pair with positive area intersection.
It is not foundry object association, merged-edge selection or exception logic.
"""

from .core import FRCError, canonical_json
from .material_checks import integer

BACKEND = "rect_interlayer_context_v1"
OPERATIONS = {"minimum_axis_overlap": "overlap", "minimum_two_end_extension": "extension"}


def validate_program(p):
    keys = {
        "backend",
        "occurrence_id",
        "rule_id",
        "target_layer",
        "other_layer",
        "context_pages",
        "semantic_scope",
        "spec",
    }
    if not isinstance(p, dict) or set(p) != keys or p["backend"] != BACKEND:
        raise FRCError("Unknown/missing interlayer program fields")
    if p["semantic_scope"] != "unconditional_candidate":
        raise FRCError("Conditional/exception/electrical interlayer scope unsupported")
    for name in ("occurrence_id", "rule_id", "target_layer", "other_layer"):
        if not isinstance(p[name], str) or not p[name].strip():
            raise FRCError("Explicit interlayer identity required")
    if p["target_layer"] == p["other_layer"]:
        raise FRCError("Distinct interlayer material names required")
    pages = p["context_pages"]
    if (
        not isinstance(pages, list)
        or not pages
        or any(type(n) is not int or n < 1 for n in pages)
        or len(set(pages)) != len(pages)
    ):
        raise FRCError("Explicit context pages required")
    spec = p["spec"]
    if (
        not isinstance(spec, dict)
        or set(spec) != {"operation", "axis", "threshold_nm", "pair_domain", "material_basis"}
        or spec["operation"] not in OPERATIONS
        or spec["axis"] not in {"X", "Y"}
        or spec["pair_domain"] != "positive_area_intersection"
        or spec["material_basis"] != "individual_rectangles_no_merging"
    ):
        raise FRCError(
            "Explicit axis/positive-area pair domain/individual rectangle basis required"
        )
    integer(spec["threshold_nm"], 0, 10000000)
    return OPERATIONS[spec["operation"]]


def execute_interlayer(layout, p, layer_map, *, max_pairs=100000, work_limit=2000000):
    from .context_geometry import layer

    family = validate_program(p)
    integer(max_pairs, 1, 1000000)
    integer(work_limit, 1, 100000000)
    if layout.manifest.get("geometry_view") != "selected_top_flattened":
        raise FRCError("Explicit placed top required")
    names = (p["target_layer"], p["other_layer"])
    if not isinstance(layer_map, dict) or not set(names) <= set(layer_map):
        raise FRCError("Missing interlayer map")
    mapped = {name: layer(layer_map[name]) for name in names}
    if mapped[names[0]] == mapped[names[1]]:
        raise FRCError("Interlayer inputs are aliased")
    if len(layout.polygons) > work_limit:
        raise FRCError("Interlayer scan exceeds work limit")
    selected = {
        name: [o for o in layout.polygons if (o.layer, o.datatype) == mapped[name]]
        for name in names
    }
    if any(not selected[name] for name in names):
        raise FRCError("Empty interlayer input; mapping/applicability unresolved")
    if any(not o.is_axis_aligned_rectangle for name in names for o in selected[name]):
        raise FRCError("Nonrectangular material unsupported; no bounding-box fallback")
    pairs = len(selected[names[0]]) * len(selected[names[1]])
    if pairs > max_pairs or pairs + len(layout.polygons) > work_limit:
        raise FRCError("Interlayer pair/work bound; no partial pass")
    rows = []
    active = 0
    spec = p["spec"]
    axis = spec["axis"]
    limit = spec["threshold_nm"]
    for target in selected[names[0]]:
        for other in selected[names[1]]:
            dx = min(target.xmax_nm, other.xmax_nm) - max(target.xmin_nm, other.xmin_nm)
            dy = min(target.ymax_nm, other.ymax_nm) - max(target.ymin_nm, other.ymin_nm)
            row = {
                "object_ids": [target.polygon_id, other.polygon_id],
                "objects": [target.to_dict(), other.to_dict()],
                "pair_roles": {"target": target.polygon_id, "other": other.polygon_id},
            }
            if dx <= 0 or dy <= 0:
                rows.append(
                    {
                        **row,
                        "state": "outside_declared_pair_domain",
                        "reason": "no_positive_area_intersection_not_approved_NA",
                        "measurement": {"signed_x_overlap_nm": dx, "signed_y_overlap_nm": dy},
                    }
                )
                continue
            active += 1
            lo, hi = ("xmin_nm", "xmax_nm") if axis == "X" else ("ymin_nm", "ymax_nm")
            if spec["operation"] == "minimum_axis_overlap":
                value = dx if axis == "X" else dy
                measurement = {"axis_overlap_nm": value, "overlap_area_nm2": str(dx * dy)}
            else:
                negative = getattr(other, lo) - getattr(target, lo)
                positive = getattr(target, hi) - getattr(other, hi)
                value = min(negative, positive)
                measurement = {
                    "negative_end_extension_nm": negative,
                    "positive_end_extension_nm": positive,
                    "minimum_two_end_extension_nm": value,
                }
            rows.append(
                {
                    **row,
                    "state": "satisfies_candidate" if value >= limit else "violates_candidate",
                    "measurement": {**measurement, "axis": axis, "threshold_nm": limit},
                }
            )
    rows.sort(key=lambda r: canonical_json(r["object_ids"]))
    return {
        "schema": "frc.geometry_context_execution.v1",
        "backend": BACKEND,
        "family": family,
        "occurrence_id": p["occurrence_id"],
        "rule_id": p["rule_id"],
        "spec": spec,
        "total_pair_count": pairs,
        "accounted_pair_count": len(rows),
        "evaluated_object_count": active,
        "candidate_violation_count": sum(r["state"] == "violates_candidate" for r in rows),
        "blocked_pair_count": 0,
        "geometry_execution_complete": True,
        "observations_source": "placed_layout_geometry_only",
        "empty_check_domain": active == 0,
        "applicability_resolved": False,
        "empty_check_domain_reason": "No positive-area pairs; not approved N/A"
        if active == 0
        else None,
        "results": rows,
        "process_authorized": False,
        "whole_design_signoff": False,
        "claim_boundary": "Declared individual rectangular cross-layer positive-intersection domain only. No missing-partner coverage, arbitrary/merged/hole material, process edge/object associations, regions/exceptions, nets/devices or foundry qualification.",
    }
