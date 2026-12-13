"""Actual merged orthogonal material checks with explicit, unqualified semantics.

No foundry meaning is inferred from a family name. Enclosure is square all-side
dilation containment, area is per minimum-coherence component with holes removed,
and density is clipped-domain exact area on a declared grid of windows.
"""

import re
from fractions import Fraction

from .core import FRCError, canonical_json, sha256_bytes
from .klayout_context import ENGINE_VERSION, _cycle, _simple_orthogonal
from .layout.rectilinear import WorkBudget

BACKEND = "klayout_material_checks_v1"
OPERATIONS = {
    "minimum_component_area": "area",
    "maximum_component_area": "area",
    "minimum_enclosed_void_area": "area",
    "maximum_enclosed_void_area": "area",
    "all_sides_square_enclosure": "enclosure",
    "clipped_window_density": "density",
}


def integer(v, minimum=0, maximum=1000000000):
    if type(v) is not int or not minimum <= v <= maximum:
        raise FRCError("Expected a bounded integer, not boolean/float")
    return v


def ratio(v):
    if (
        not isinstance(v, str)
        or len(v) > 64
        or not re.fullmatch(
            r"(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?)", v
        )
    ):
        raise FRCError("Density threshold must be an exact string fraction/decimal")
    try:
        r = Fraction(v)
    except (ValueError, ZeroDivisionError):
        raise FRCError("Invalid exact density threshold")
    if not 0 <= r <= 1:
        raise FRCError("Density fraction outside [0,1]")
    return r


def validate_program(p):
    keys = {
        "backend",
        "occurrence_id",
        "rule_id",
        "target_layer",
        "context_pages",
        "semantic_scope",
        "spec",
    }
    if not isinstance(p, dict) or set(p) != keys:
        raise FRCError("Unknown/missing material program field")
    if p["backend"] != BACKEND or p["semantic_scope"] != "unconditional_candidate":
        raise FRCError("Unsupported material backend or implicit applicability")
    for name in ("occurrence_id", "rule_id", "target_layer"):
        if not isinstance(p[name], str) or not p[name].strip():
            raise FRCError("Missing material identity/layer")
    pages = p["context_pages"]
    if (
        not isinstance(pages, list)
        or not pages
        or any(type(n) is not int or n < 1 for n in pages)
        or len(pages) != len(set(pages))
    ):
        raise FRCError("Explicit unique context pages required")
    s = p["spec"]
    if not isinstance(s, dict) or s.get("operation") not in OPERATIONS:
        raise FRCError("Unsupported material operation")
    op = s["operation"]
    if op.endswith("component_area") or op.endswith("enclosed_void_area"):
        basis = (
            "bounded_complement_void_net_area"
            if op.endswith("enclosed_void_area")
            else "minimum_coherence_merged_net_area"
        )
        if (
            set(s) != {"operation", "threshold_nm2", "material_basis"}
            or s["material_basis"] != basis
        ):
            raise FRCError("Area requires explicit merged net-area basis")
        integer(s["threshold_nm2"], 1, 10**18)
    elif op == "all_sides_square_enclosure":
        if (
            set(s) != {"operation", "outer_layer", "margin_nm", "metric"}
            or s["metric"] != "square_all_sides"
        ):
            raise FRCError(
                "Enclosure requires square all-sides semantics; no projection/Euclidean fallback"
            )
        if (
            not isinstance(s["outer_layer"], str)
            or not s["outer_layer"].strip()
            or s["outer_layer"] == p["target_layer"]
        ):
            raise FRCError("Distinct explicit outer layer required")
        integer(s["margin_nm"], 0, 10000000)
    else:
        if set(s) != {
            "operation",
            "domain_layer",
            "window_nm",
            "step_nm",
            "origin_nm",
            "minimum",
            "maximum",
            "denominator",
        }:
            raise FRCError("Explicit window/domain/origin/ratio/denominator required")
        if s["denominator"] != "clipped_domain_area":
            raise FRCError("Unsupported boundary denominator")
        if (
            not isinstance(s["domain_layer"], str)
            or not s["domain_layer"].strip()
            or s["domain_layer"] == p["target_layer"]
        ):
            raise FRCError("Distinct density domain layer required")
        for name in ("window_nm", "step_nm", "origin_nm"):
            if not isinstance(s[name], list) or len(s[name]) != 2:
                raise FRCError("Expected two grid dimensions")
            for v in s[name]:
                integer(v, -1000000000 if name == "origin_nm" else 1)
        if any(step > width for step, width in zip(s["step_nm"], s["window_nm"])):
            raise FRCError("Window steps would leave unchecked domain gaps")
        if ratio(s["minimum"]) > ratio(s["maximum"]):
            raise FRCError("Inverted density limits")
    return OPERATIONS[op]


def _shape(poly):
    return {
        "hull_nm": _cycle([(p.x, p.y) for p in poly.each_point_hull()]),
        "holes_nm": sorted(
            _cycle([(p.x, p.y) for p in poly.each_point_hole(i)]) for i in range(poly.holes())
        ),
    }


def execute_material(layout, p, layer_map, *, max_pairs=100000, work_limit=2000000):
    family = validate_program(p)
    from .context_geometry import layer

    try:
        import klayout.db as k
    except ImportError as exc:
        raise FRCError("Pinned KLayout backend unavailable") from exc
    if k.__version__ != ENGINE_VERSION:
        raise FRCError("Unexpected KLayout version")
    if layout.manifest.get("geometry_view") != "selected_top_flattened":
        raise FRCError("Explicit placed top required")
    integer(max_pairs, 1, 1000000)
    budget = WorkBudget(work_limit)
    spec = p["spec"]
    needed = {p["target_layer"]}
    other = spec.get("outer_layer", spec.get("domain_layer"))
    if other:
        needed.add(other)
    if not isinstance(layer_map, dict) or not needed <= set(layer_map):
        raise FRCError("Missing material layer map")
    mapped = {n: layer(layer_map[n]) for n in needed}
    if len(set(mapped.values())) != len(mapped):
        raise FRCError("Aliased logical material layers")
    regions = {}
    sources = {}
    for name in sorted(needed):
        r = k.Region()
        selected = []
        for poly in layout.polygons:
            if (poly.layer, poly.datatype) != mapped[name]:
                continue
            _simple_orthogonal(poly.points_nm, budget)
            native = k.Polygon([k.Point(x, y) for x, y in poly.points_nm])
            r.insert(native)
            selected.append((poly, native))
        if not selected:
            raise FRCError("Material input empty; mapping/applicability unresolved: " + name)
        # Point-touching components stay distinct; holes subtract from area.
        # Two arguments disambiguate KLayout's merged(int) overload: a lone
        # True is treated as min_wc=1 and does NOT select minimum coherence.
        regions[name] = r.merged(True, 1)
        sources[name] = selected
    target = regions[p["target_layer"]]
    rows = []
    enclosed_void = spec["operation"].endswith("enclosed_void_area")
    if enclosed_void:
        # Subtract ALL material, including islands nested in outer holes.
        target = (target.holes() - target).merged(True, 1)

    def attribution(part, name):
        objects = []
        bounds = part.bbox()
        for src, native in sources[name]:
            budget.spend(1)
            if (
                src.xmax_nm <= bounds.left
                or src.xmin_nm >= bounds.right
                or src.ymax_nm <= bounds.bottom
                or src.ymin_nm >= bounds.top
            ):
                continue
            if not (part & k.Region(native)).is_empty():
                objects.append(src.to_dict())
        return sorted(objects, key=lambda x: x["polygon_id"])

    def markers(r):
        if r.size() > max_pairs:
            raise FRCError("Marker output limit; no truncation/pass")
        return sorted([_shape(x) for x in r.each()], key=canonical_json)

    def component(poly):
        shape = _shape(poly)
        part = k.Region(poly)
        identity = "material-" + sha256_bytes(canonical_json(shape).encode())[:32]
        return part, {
            "component_id": identity,
            **shape,
            "source_objects": attribution(part, p["target_layer"]),
        }

    if family in ("area", "enclosure"):
        if target.size() > max_pairs:
            raise FRCError("Component limit; no partial pass")
        for poly in target.each():
            part, obj = component(poly)
            if family == "area":
                value = int(poly.area())
                limit = spec["threshold_nm2"]
                legal = (
                    value >= limit if spec["operation"].startswith("minimum_") else value <= limit
                )
                measurement = {
                    "area_nm2": str(value),
                    "threshold_nm2": str(limit),
                    "material_basis": spec["material_basis"],
                    "hole_count": poly.holes(),
                }
                extras = (
                    {
                        "enclosed_void_geometry": _shape(poly),
                        "adjacent_material_objects": attribution(
                            part.sized(1, 2), p["target_layer"]
                        ),
                    }
                    if enclosed_void
                    else {}
                )
            else:
                required = part.sized(spec["margin_nm"], 2).merged(True, 1)
                uncovered = (required - regions[other]).merged(True, 1)
                missing = (part - regions[other]).merged(True, 1)
                legal = uncovered.is_empty()
                measurement = {
                    "margin_nm": spec["margin_nm"],
                    "metric": "square_all_sides",
                    "uncovered_required_area_nm2": str(int(uncovered.area())),
                    "uncovered_original_area_nm2": str(int(missing.area())),
                }
                extras = {
                    "uncovered_required_geometry": markers(uncovered),
                    "outer_source_objects": attribution(required, other),
                }
            rows.append(
                {
                    "object_ids": [obj["component_id"]],
                    "objects": [obj],
                    "state": "satisfies_candidate" if legal else "violates_candidate",
                    "measurement": measurement,
                    **extras,
                }
            )
    else:
        domain = regions[other]
        b = domain.bbox()
        width, height = spec["window_nm"]
        sx, sy = spec["step_nm"]
        ox, oy = spec["origin_nm"]
        ix0 = (b.left - ox - width) // sx + 1
        ix1 = (b.right - ox - 1) // sx
        iy0 = (b.bottom - oy - height) // sy + 1
        iy1 = (b.top - oy - 1) // sy
        count = (ix1 - ix0 + 1) * (iy1 - iy0 + 1)
        if count > max_pairs:
            raise FRCError("Window limit; no partial pass")
        for ix in range(ix0, ix1 + 1):
            for iy in range(iy0, iy1 + 1):
                budget.spend(1)
                x, y = ox + ix * sx, oy + iy * sy
                if any(abs(v) > 2**30 - 1 for v in (x, y, x + width, y + height)):
                    raise FRCError("Window coordinates out of native range")
                clipped = (k.Region(k.Box(x, y, x + width, y + height)) & domain).merged(True, 1)
                denominator = int(clipped.area())
                if denominator == 0:
                    continue
                covered = (target & clipped).merged(True, 1)
                numerator = int(covered.area())
                value = Fraction(numerator, denominator)
                legal = ratio(spec["minimum"]) <= value <= ratio(spec["maximum"])
                box = [x, y, x + width, y + height]
                ident = "window-" + sha256_bytes(canonical_json(box).encode())[:32]
                rows.append(
                    {
                        "object_ids": [ident],
                        "objects": [
                            {
                                "window_id": ident,
                                "bbox_nm": box,
                                "source_objects": attribution(covered, p["target_layer"])
                                if numerator
                                else [],
                                "clipped_domain_geometry": markers(clipped),
                            }
                        ],
                        "state": "satisfies_candidate" if legal else "violates_candidate",
                        "measurement": {
                            "covered_area_nm2": str(numerator),
                            "domain_area_nm2": str(denominator),
                            "ratio_exact": str(value),
                            "minimum_exact": str(ratio(spec["minimum"])),
                            "maximum_exact": str(ratio(spec["maximum"])),
                            "denominator": "clipped_domain_area",
                        },
                    }
                )
        if not rows:
            raise FRCError("No positive-domain windows; applicability unresolved")
    rows.sort(key=lambda x: canonical_json(x["object_ids"]))
    return {
        "schema": "frc.geometry_context_execution.v1",
        "backend": BACKEND,
        "family": family,
        "engine": {"name": "KLayout", "version": k.__version__, "dbu_nm": 1},
        "occurrence_id": p["occurrence_id"],
        "rule_id": p["rule_id"],
        "evaluated_object_count": len(rows),
        "candidate_violation_count": sum(r["state"] == "violates_candidate" for r in rows),
        "blocked_pair_count": 0,
        "geometry_execution_complete": True,
        "observations_source": "placed_layout_geometry_only",
        "semantic_scope": p["semantic_scope"],
        "spec": spec,
        "results": rows,
        "empty_check_domain": not rows,
        "empty_check_domain_reason": "nonempty material has no bounded void"
        if enclosed_void and not rows
        else None,
        "process_authorized": False,
        "whole_design_signoff": False,
        "claim_boundary": "Explicit unconditional candidate material semantics; no exception, electrical or foundry authorization inferred.",
    }
