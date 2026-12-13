"""Evidence-linked filled-area Boolean expressions followed by actual area checks.

These are candidate mathematical semantics, not foundry-qualified definitions.
Complement is finite and explicit; neither the layout bbox nor global substrate
is silently used as its universe. No object-ID set substitution is permitted.
"""

from .core import FRCError, canonical_json, sha256_bytes
from .klayout_context import ENGINE_VERSION, _simple_orthogonal
from .layout.rectilinear import WorkBudget
from .material_checks import _shape, integer

BACKEND = "klayout_derived_area_v1"
OPS = {"union", "intersection", "difference", "xor", "complement"}


def validate_program(p):
    required = {
        "backend",
        "occurrence_id",
        "rule_id",
        "context_pages",
        "semantic_scope",
        "expression",
        "spec",
    }
    if not isinstance(p, dict) or set(p) != required or p["backend"] != BACKEND:
        raise FRCError("Unknown/missing derived-area program fields")
    if p["semantic_scope"] != "unconditional_candidate":
        raise FRCError("Derived area does not infer process authorization or exceptions")
    for key in ("occurrence_id", "rule_id"):
        if not isinstance(p[key], str) or not p[key].strip():
            raise FRCError("Explicit derived-area identity required")
    pages = p["context_pages"]
    if (
        not isinstance(pages, list)
        or not pages
        or any(type(n) is not int or n < 1 for n in pages)
        or len(set(pages)) != len(pages)
    ):
        raise FRCError("Explicit unique context pages required")
    s = p["spec"]
    if (
        not isinstance(s, dict)
        or set(s) != {"operation", "threshold_nm2", "material_basis"}
        or s["operation"] not in ("minimum_component_area", "maximum_component_area")
        or s["material_basis"] != "minimum_coherence_merged_net_area"
    ):
        raise FRCError("Unsupported derived-area check; no implicit measurement semantics")
    integer(s["threshold_nm2"], 1, 10**18)
    names = set()
    count = 0

    def visit(node, depth):
        nonlocal count
        count += 1
        if count > 128 or depth > 16:
            raise FRCError("Derived expression resource bound")
        if not isinstance(node, dict):
            raise FRCError("Derived expression must be an explicit AST")
        evidence = node.get("evidence_pages")
        if (
            not isinstance(evidence, list)
            or not evidence
            or any(type(n) is not int for n in evidence)
            or len(set(evidence)) != len(evidence)
            or not set(evidence) <= set(pages)
        ):
            raise FRCError("Each expression node requires in-context evidence pages")
        op = node.get("op")
        if op == "layer":
            if (
                set(node) != {"op", "name", "evidence_pages"}
                or not isinstance(node["name"], str)
                or not node["name"].strip()
            ):
                raise FRCError("Invalid leaf layer")
            names.add(node["name"])
        elif op in OPS:
            fields = ("universe", "operand") if op == "complement" else ("left", "right")
            if set(node) != {"op", "evidence_pages", *fields}:
                raise FRCError("Binary operations and finite complement require explicit operands")
            for field in fields:
                visit(node[field], depth + 1)
        else:
            raise FRCError("Unsupported derived operator; no text evaluation")

    visit(p["expression"], 0)
    return names


def execute_derived(layout, p, layer_map, *, max_pairs=100000, work_limit=2000000):
    names = validate_program(p)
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
    if not isinstance(layer_map, dict) or not names <= set(layer_map):
        raise FRCError("Missing derived-layer map")
    mapped = {name: layer(layer_map[name]) for name in names}
    if len(set(mapped.values())) != len(mapped):
        raise FRCError("Aliased derived input layers")
    regions, sources = {}, {}
    for name in sorted(names):
        region = k.Region()
        selected = []
        for poly in layout.polygons:
            budget.spend(1)
            if (poly.layer, poly.datatype) != mapped[name]:
                continue
            _simple_orthogonal(poly.points_nm, budget)
            region.insert(k.Polygon([k.Point(x, y) for x, y in poly.points_nm]))
            selected.append(poly.to_dict())
            if len(selected) > max_pairs:
                raise FRCError("Derived input object limit; no partial pass")
        if not selected:
            raise FRCError("Empty input layer; mapping/applicability unresolved: " + name)
        regions[name] = region.merged(True, 1)
        sources[name] = sorted(selected, key=lambda x: x["polygon_id"])
    trace = []

    def evaluate(node):
        op = node["op"]
        if op == "layer":
            result = regions[node["name"]]
        else:
            fields = ("universe", "operand") if op == "complement" else ("left", "right")
            a, b = (evaluate(node[field]) for field in fields)
            budget.spend((a.size() + 1) * (b.size() + 1))
            if op == "union":
                result = a | b
            elif op == "intersection":
                result = a & b
            elif op == "xor":
                result = a ^ b
            else:
                result = a - b
            result = result.merged(True, 1)
        if result.size() > max_pairs:
            raise FRCError("Derived component limit; no truncated success")
        trace.append(
            {
                "expression_sha256": sha256_bytes(canonical_json(node).encode()),
                "op": op,
                "evidence_pages": node["evidence_pages"],
                "area_nm2": str(int(result.area())),
                "components": result.size(),
            }
        )
        return result

    target = evaluate(p["expression"])
    expr_sha = sha256_bytes(canonical_json(p["expression"]).encode())
    rows = []
    for poly in target.each():
        shape = _shape(poly)
        ident = (
            "derived-"
            + sha256_bytes(canonical_json({"expression": expr_sha, "geometry": shape}).encode())[
                :32
            ]
        )
        value = int(poly.area())
        threshold = p["spec"]["threshold_nm2"]
        legal = (
            value >= threshold
            if p["spec"]["operation"].startswith("minimum")
            else value <= threshold
        )
        rows.append(
            {
                "object_ids": [ident],
                "objects": [
                    {
                        "component_id": ident,
                        **shape,
                        "expression_sha256": expr_sha,
                        "source_layers": sorted(names),
                    }
                ],
                "state": "satisfies_candidate" if legal else "violates_candidate",
                "measurement": {
                    "area_nm2": str(value),
                    "threshold_nm2": str(threshold),
                    "hole_count": poly.holes(),
                    "material_basis": p["spec"]["material_basis"],
                },
            }
        )
    rows.sort(key=lambda row: row["object_ids"])
    return {
        "schema": "frc.geometry_context_execution.v1",
        "backend": BACKEND,
        "family": "derived_area",
        "occurrence_id": p["occurrence_id"],
        "rule_id": p["rule_id"],
        "engine": {"name": "KLayout", "version": k.__version__, "dbu_nm": 1},
        "expression": p["expression"],
        "expression_sha256": expr_sha,
        "derivation_trace": trace,
        "input_source_objects": sources,
        "source_attribution_scope": "complete_expression_inputs_not_per_component_causality",
        "evaluated_object_count": len(rows),
        "candidate_violation_count": sum(row["state"] == "violates_candidate" for row in rows),
        "blocked_pair_count": 0,
        "geometry_execution_complete": True,
        "observations_source": "placed_layout_geometry_only",
        "results": rows,
        "empty_check_domain": not rows,
        "applicability_resolved": False,
        "empty_check_domain_reason": "Boolean expression produced empty material; not approved N/A"
        if not rows
        else None,
        "process_authorized": False,
        "whole_design_signoff": False,
        "claim_boundary": "Filled-area Boolean and net component area only; evidence links are not semantic approval, device recognition or local-edge exception logic.",
    }
