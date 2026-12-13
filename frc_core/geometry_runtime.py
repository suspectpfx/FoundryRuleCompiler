"""Validate and execute geometry programs on placed GDSII and OASIS shapes."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

from .backends import contracts
from .backends import gap_flow as shared
from .backends import region_rules as regional
from .backends import semantic_program as basic
from .backends import source_backend as context

BACKENDS = {
    "frc_source_batch_geometry_v1": ("width", "spacing", "area", "void_area", "interaction"),
    "frc_shared_dependency_geometry_v2": (
        "vertical_edge_lattice",
        "vertical_rectangle",
        "conditional_max_width",
        "conditional_max_spacing",
        "local_masked_spacing",
    ),
    "frc_local_region_geometry_v3": (
        "local_min_width",
        "regional_min_width",
        "regional_min_spacing",
        "local_masked_spacing",
    ),
    "frc_conditional_masked_max_spacing_v1": ("conditional_masked_max_spacing",),
    "frc_source_context_v1": (
        "direction_spacing",
        "euclidean_spacing",
        "signed_cut_spacing",
        "euclidean_cut_spacing",
        "expanded_cut_spacing",
        "enclosure",
        "expanded_enclosure",
        "different_net_spacing",
    ),
}
# These names denote Boolean expressions, never physical input layers.
DERIVED_TARGETS = frozenset(
    {
        "Core_FILM",
        "IO_FILM",
        "Core_FIELD",
        "IO_FIELD",
        "FILM_OR_BASE",
        "FILM_OR_WINDOW",
        "FRAME_OR_MARK_A",
    }
)
SUPPORTED_OPERATIONS = tuple(sorted({op for ops in BACKENDS.values() for op in ops}))


def supported_operations():
    return list(SUPPORTED_OPERATIONS)


def default_scope(operation=None, *, backend=None):
    """Return explicit research hypotheses, not an approved process interpretation."""
    if backend is not None:
        if operation not in BACKENDS.get(backend, ()):
            raise ValueError("Unknown operation for selected backend")
        if backend == "frc_local_region_geometry_v3":
            return regional.scope()
    if operation is None:
        return deepcopy(context.scope())
    if operation not in SUPPORTED_OPERATIONS:
        raise ValueError("Unknown operation; no implicit pass")
    if operation in BACKENDS["frc_source_batch_geometry_v1"]:
        return basic.hypothesis()
    if operation in BACKENDS["frc_shared_dependency_geometry_v2"]:
        return shared.scope()
    if (
        operation in BACKENDS["frc_local_region_geometry_v3"]
        or operation == "conditional_masked_max_spacing"
    ):
        return regional.scope()
    return context.scope()


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


def _integer(value, name, minimum=0, maximum=10**12):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Explicit bounded integer required: " + name)


def validate_program(program):
    if not isinstance(program, dict):
        raise ValueError("Checking program must be an object")
    p = deepcopy(program)
    accepted = {
        "rule_id",
        "occurrence_id",
        "backend",
        "operation",
        "targets",
        "target",
        "a",
        "b",
        "threshold",
        "threshold_operator",
        "threshold_nm",
        "prl_gt_nm",
        "axes",
        "scope",
        "scope_sha256",
        "condition_endpoint_nm",
        "condition_endpoint_transform",
        "source",
        "source_evidence",
        "compilation_scope",
        "unknown",
        "process_qualified",
        "whole_design_signoff",
        "full_semantics_approved",
    }
    if set(p) - accepted:
        raise ValueError(
            "Unknown checking-program field; unimplemented conditions cannot be ignored"
        )
    if p.get("unknown", []) != []:
        raise ValueError("Unresolved program fields block geometry execution")
    for key in ("rule_id", "occurrence_id", "backend", "operation"):
        if not isinstance(p.get(key), str) or not p[key].strip():
            raise ValueError("Exact checking identity required: " + key)
    backend = p["backend"]
    op = p["operation"]
    if backend not in BACKENDS or op not in BACKENDS[backend]:
        raise ValueError("Unsupported backend/operation pair")
    basic_backend = backend == "frc_source_batch_geometry_v1"
    context_backend = backend == "frc_source_context_v1"
    guarded = {
        "local_masked_spacing",
        "conditional_max_width",
        "conditional_max_spacing",
        "conditional_masked_max_spacing",
        "regional_min_spacing",
    }
    if basic_backend:
        if {"a", "b", "target", "condition_endpoint_nm", "threshold_nm"} & p.keys():
            raise ValueError("Conflicting fields for the basic backend")
        if op != "spacing" and (
            "condition_endpoint_transform" in p
            or type(p.get("prl_gt_nm", 0)) is not int
            or p.get("prl_gt_nm", 0) != 0
        ):
            raise ValueError("PRL is only implemented for spacing")
        if "scope" in p:
            raise ValueError("Basic geometry has a fixed documented scope; use its digest only")
        targets = p.get("targets")
        if (
            not isinstance(targets, list)
            or not 1 <= len(targets) <= 2
            or any(not isinstance(x, str) or not x for x in targets)
        ):
            raise ValueError("Explicit measured target layers required")
        if len(set(targets)) != len(targets):
            raise ValueError("Duplicate target layer")
        if op in ("area", "void_area", "width") and len(targets) != 1:
            raise ValueError("Single material target required")
        if op == "interaction" and (
            len(targets) != 2
            or p.get("threshold_operator") != "forbid"
            or p.get("threshold") is not None
        ):
            raise ValueError("Explicit cross-material prohibition required")
        if op != "interaction":
            _integer(p.get("threshold"), "threshold", 1)
            if p.get("threshold_operator") != ">=":
                raise ValueError("Basic profile implements only inclusive minimum comparison")
        if op == "spacing":
            _integer(p.get("prl_gt_nm"), "prl_gt_nm", -(10**9), 10**9)
            if "condition_endpoint_transform" in p:
                endpoint = p["prl_gt_nm"]
                expected = {
                    "source_operator": ">=",
                    "source_endpoint_nm": endpoint + 1,
                    "execution_operator": ">",
                    "execution_endpoint_nm": endpoint,
                    "identity": "integer_PRL_ge_T_iff_PRL_gt_T_minus_1",
                    "required_coordinate_grid_nm": 1,
                }
                if digest(p["condition_endpoint_transform"]) != digest(expected):
                    raise ValueError("PRL transform differs from execution endpoint")
        if p.get("scope_sha256") is not None and p["scope_sha256"] != digest(basic.hypothesis()):
            raise ValueError("Basic geometry scope digest mismatch")
    else:
        invalid = {
            "targets",
            "threshold",
            "threshold_operator",
            "prl_gt_nm",
            "condition_endpoint_transform",
        }
        invalid.update({"target"} if context_backend else {"a", "b"})
        if op not in guarded:
            invalid.add("condition_endpoint_nm")
        if op in ("vertical_edge_lattice", "vertical_rectangle"):
            invalid.add("threshold_nm")
        if invalid.intersection(p):
            raise ValueError("Field has no meaning for this operation")
        h = p.get("scope")
        if "scope_sha256" in p and p["scope_sha256"] != digest(h):
            raise ValueError("Scope digest mismatch")
        if backend == "frc_source_context_v1":
            context.validate_scope(h, contracts)
            if ("enclosure" in op or "cut_spacing" in op) and p.get("a") == p.get("b"):
                raise ValueError("Cross-layer operations need distinct material targets")
            for key in ("a", "b"):
                if not isinstance(p.get(key), str) or not p[key]:
                    raise ValueError("Explicit cross-layer targets required")
        elif backend in ("frc_local_region_geometry_v3", "frc_conditional_masked_max_spacing_v1"):
            regional.validate_scope(h, contracts)
        else:
            shared.validate_scope(h, contracts)
        if backend != "frc_source_context_v1" and (
            not isinstance(p.get("target"), str) or not p["target"]
        ):
            raise ValueError("Explicit measured target required")
        if op not in ("vertical_edge_lattice", "vertical_rectangle"):
            _integer(p.get("threshold_nm"), "threshold_nm", 1)
        if op in guarded:
            _integer(p.get("condition_endpoint_nm"), "condition_endpoint_nm", 1)
        if op == "signed_cut_spacing" and p["rule_id"] not in ("SYN.CUT.X", "SYN.CUT.Y"):
            raise ValueError(
                "Signed CUT profile requires an explicitly supported directional rule identity"
            )
        if op == "different_net_spacing" and p["rule_id"] not in (
            "SYN.NET",
            "SYN.ZONE.NET",
            "SYN.LONG",
            "SYN.ZONE.LONG",
            "SYN.ALL",
            "SYN.GLOBAL",
        ):
            raise ValueError("Unknown different-net regional/PRL policy")
    if "axes" in p:
        axes = p["axes"]
        if op not in guarded and op != "spacing" and axes != ["X", "Y"]:
            raise ValueError("This profile has fixed measurement axes")
        if (
            not isinstance(axes, list)
            or not axes
            or len(set(axes)) != len(axes)
            or not set(axes) <= {"X", "Y"}
        ):
            raise ValueError("Explicit unique orthogonal axes required")
    elif op in guarded or op == "spacing":
        raise ValueError("Missing measurement axes")
    if any(
        p.get(x) is not False and p.get(x) is not None
        for x in ("process_qualified", "whole_design_signoff", "full_semantics_approved")
    ):
        raise ValueError("Caller cannot establish process or production qualification")
    if p["rule_id"] == "SYN.VOID" and (
        op != "void_area" or p.get("targets") != ["FILM"] or p.get("threshold") != 200000
    ):
        raise ValueError("Reserved synthetic void profile has incompatible fields")
    return p


def _synthetic_void_domain(layout, mapping, p):
    """Preserve the confirmed single-connected material profile, including no islands."""
    if p["rule_id"] != "SYN.VOID":
        return None
    if (
        p["operation"] != "void_area"
        or p.get("targets") != ["FILM"]
        or p.get("threshold") != 200000
    ):
        raise ValueError("SYN.VOID requires the individual 200000 nm2 void-area profile")
    import klayout.db as k

    from .backends.void_reference import integer_grid_reference

    region = k.Region()
    rectangles = []
    for polygon in layout.polygons:
        if [polygon.layer, polygon.datatype] == mapping.get("FILM"):
            if not polygon.is_axis_aligned_rectangle:
                raise ValueError(
                    "SYN.VOID confirmed profile requires axis-aligned input rectangles"
                )
            region.insert(k.Polygon([k.Point(*v) for v in polygon.points_nm]))
            rectangles.append([polygon.xmin_nm, polygon.ymin_nm, polygon.xmax_nm, polygon.ymax_nm])
    if region.merged(True, 1).size() != 1:
        raise ValueError(
            "SYN.VOID requires one connected FILM material component; islands need separate interpretation"
        )
    reference = integer_grid_reference(rectangles)
    if reference["material_components"] != 1:
        raise ValueError("Independent calculation rejected disconnected FILM material")
    return reference


def _verify_void_reference(result, reference):
    actual = []
    for row in result["results"]:
        if len(row.get("objects", [])) != 1 or row["measurement"].get("unit") != "nm2":
            raise ValueError("Individual void object and explicit area required")
        points = row["objects"][0]["hull_nm"]
        xs, ys = zip(*points)
        actual.append(
            (int(row["measurement"]["value"]), row["state"], (min(xs), min(ys), max(xs), max(ys)))
        )
    expected = [
        (
            v["area_nm2"],
            "violates_candidate" if v["state"] == "violation" else "satisfies_candidate",
            tuple(v["bbox_nm"]),
        )
        for v in reference["voids"]
    ]
    if sorted(actual) != sorted(expected):
        raise ValueError(
            "Native void area, verdict or position differs from independent integer-cell calculation"
        )
    result["independent_void_comparison"] = {
        "profile": "single_connected_rectilinear_FILM_no_material_islands",
        "individual_voids_compared": len(expected),
        "area_verdict_bbox_comparison_passed": True,
        "process_qualified": False,
    }


def check_programs(
    layout_path,
    top,
    mapping,
    programs,
    *,
    work_limit=10000000,
    output_limit=100000,
    max_polygons=250000,
):
    """Measure all programs. A failed operation blocks the submission."""
    _integer(work_limit, "work_limit", 1, 100000000)
    _integer(output_limit, "output_limit", 1, 1000000)
    _integer(max_polygons, "max_polygons", 1, 250000)
    if not isinstance(top, str) or not top.strip():
        raise ValueError("Exact selected TOP required")
    if (
        not isinstance(mapping, dict)
        or not mapping
        or any(not isinstance(k, str) or not k.strip() or k != k.strip() for k in mapping)
    ):
        raise ValueError("Layer names must be nonempty and trimmed")
    reserved = DERIVED_TARGETS.intersection(mapping)
    if reserved:
        raise ValueError("Physical mapping shadows a derived layer: " + ", ".join(sorted(reserved)))
    if not isinstance(programs, list) or not 1 <= len(programs) <= 10000:
        raise ValueError("Nonempty bounded program set required")
    programs = [validate_program(p) for p in programs]
    keys = [(p["rule_id"], p["occurrence_id"]) for p in programs]
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate checking program")
    scopes = {digest(p["scope"]) for p in programs if p["operation"] == "different_net_spacing"}
    if len(scopes) > 1:
        raise ValueError("One explicit DRC connectivity interpretation required per submission")
    path = Path(layout_path)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Absolute regular layout input required")
    from .io import sha256

    before = sha256(path)
    import klayout.db as k

    if k.__version__ != "0.30.2":
        raise ValueError("KLayout 0.30.2 required for this pinned software profile")
    from foundry_rule_compiler.layout import read_layout

    layout = read_layout(path, flatten=True, top_cell=top, max_polygons=max_polygons)
    geo = context.Geometry(layout, mapping, k, work_limit=work_limit, output_limit=output_limit)
    executions = []
    for index, p in enumerate(programs):
        try:
            reference = _synthetic_void_domain(layout, mapping, p)
            result = geo.run(p)
            if reference is not None:
                _verify_void_reference(result, reference)
            if result.get("geometry_execution_complete") is not True:
                raise ValueError("Incomplete native geometry response")
            result["state"] = "completed_research_geometry"
        except Exception as exc:
            result = {
                "state": "failed",
                "rule_id": p["rule_id"],
                "occurrence_id": p["occurrence_id"],
                "operation": p["operation"],
                "program_sha256": digest(p),
                "geometry_execution_complete": False,
                "error": str(exc),
                "process_qualified": False,
                "whole_design_signoff": False,
            }
        result["program_index"] = index
        executions.append(result)
    if sha256(path) != before:
        raise ValueError("Layout changed during computation")
    failed = sum(x["state"] == "failed" for x in executions)
    findings = sum(x.get("candidate_violation_count", 0) for x in executions)
    return {
        "schema": "frc.portable_geometry_result.v1",
        "status": "blocked"
        if failed
        else "research_findings"
        if findings
        else "research_selected_checks_no_findings",
        "layout_identity": layout.manifest,
        "programs_sha256": digest(programs),
        "executions": executions,
        "programs_completed": len(executions) - failed,
        "programs_failed": failed,
        "candidate_violation_count": findings,
        "actual_geometry_recomputed": True,
        "source_semantics_validated_by_this_call": False,
        "process_qualified": False,
        "whole_design_signoff": False,
    }


def example_program():
    return {
        "backend": "frc_source_batch_geometry_v1",
        "rule_id": "DEMO.A.1",
        "occurrence_id": "synthetic-area-example",
        "operation": "area",
        "targets": ["FILM"],
        "threshold": 200000,
        "threshold_operator": ">=",
        "prl_gt_nm": 0,
        "axes": ["X", "Y"],
        "source": {
            "kind": "synthetic",
            "text": "Synthetic minimum component area >= 200000 nm2 on layer FILM; not a process rule.",
        },
        "scope_sha256": digest(basic.hypothesis()),
    }


def selftest(output_dir):
    """Create and check fresh synthetic layouts, with no PDK or external service."""
    import klayout.db as k

    out = Path(output_dir)
    if out.exists():
        raise ValueError("Selftest needs a new output directory")
    out.mkdir(parents=True)
    cases = []
    for ext in ("gds", "oas"):
        for area, findings in ((199999, 1), (200000, 0), (200001, 0)):
            ly = k.Layout()
            ly.dbu = 0.001
            top = ly.create_cell("TOP")
            leaf = ly.create_cell("AREA")
            leaf.shapes(ly.layer(1, 0)).insert(k.Box(0, 0, 1, area))
            top.insert(k.CellInstArray(leaf.cell_index(), k.Trans(5000, -7000)))
            path = out / f"area-{area}.{ext}"
            ly.write(str(path))
            result = check_programs(path, "TOP", {"FILM": [1, 0]}, [example_program()])
            if not (
                result["programs_failed"] == 0 and result["candidate_violation_count"] == findings
            ):
                raise AssertionError("Unexpected self-test result, see generated fixture")
            row = result["executions"][0]["results"][0]
            if not (int(row["measurement"]["value"]) == area):
                raise AssertionError("Unexpected self-test result, see generated fixture")
            if not (row["objects"][0]["source_objects"][0]["hierarchy_path"][0] == "TOP"):
                raise AssertionError("Unexpected self-test result, see generated fixture")
            cases.append({"format": ext, "area_nm2": area, "findings": findings})
    for label, kwargs in (
        ("wrong_top", {"top": "MISSING"}),
        ("unknown_operation", {"programs": [dict(example_program(), operation="not_implemented")]}),
    ):
        args = {
            "layout_path": path,
            "top": "TOP",
            "mapping": {"FILM": [1, 0]},
            "programs": [example_program()],
        }
        args.update(kwargs)
        try:
            check_programs(**args)
        except Exception:
            cases.append({"negative_case": label, "rejected": True})
        else:
            raise AssertionError("Invalid input accepted: " + label)
    for island in (False, True):
        ly = k.Layout()
        ly.dbu = 0.001
        top = ly.create_cell("TOP")
        for coords in (
            (0, 0, 1300, 100),
            (0, 600, 1300, 700),
            (0, 100, 300, 600),
            (500, 100, 900, 600),
            (1100, 100, 1300, 600),
        ):
            top.shapes(ly.layer(1, 0)).insert(k.Box(*coords))
        if island:
            top.shapes(ly.layer(1, 0)).insert(k.Box(400, 400, 420, 420))
        path = out / ("void-island-blocked.gds" if island else "two-individual-voids.gds")
        ly.write(str(path))
        program = dict(
            example_program(),
            rule_id="SYN.VOID",
            operation="void_area",
            source={
                "kind": "synthetic",
                "text": "Each enclosed void in FILM must have area >= 200000 nm2.",
            },
            occurrence_id="synthetic-individual-voids",
        )
        result = check_programs(path, "TOP", {"FILM": [1, 0]}, [program])
        if island:
            if not (result["programs_failed"] == 1 and result["status"] == "blocked"):
                raise AssertionError("Unexpected self-test result, see generated fixture")
            cases.append({"negative_case": "unconfirmed_material_island", "rejected": True})
        else:
            if not (result["programs_failed"] == 0 and result["candidate_violation_count"] == 2):
                raise AssertionError("Unexpected self-test result, see generated fixture")
            if not (
                result["executions"][0]["independent_void_comparison"]["individual_voids_compared"]
                == 2
            ):
                raise AssertionError("Unexpected self-test result, see generated fixture")
            cases.append(
                {
                    "case": "individual_voids_not_summed",
                    "areas_nm2": [100000, 100000],
                    "findings": 2,
                    "independent_area_verdict_bbox_comparison": True,
                }
            )
    return {
        "passed": True,
        "cases": cases,
        "scope": "software and synthetic actual-layout checks",
        "process_qualified": False,
        "whole_design_signoff": False,
    }
