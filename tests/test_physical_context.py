"""Numeric controls for the lower-level material and context kernels."""

import klayout.db as k
import pytest

from foundry_rule_compiler.context_geometry import execute_context
from foundry_rule_compiler.core import FRCError
from foundry_rule_compiler.layout import read_layout

MAPPING = {"A": [1, 0], "B": [2, 0]}
IDENTITY = dict(rule_id="A.GEOMETRY", occurrence_id="fixture", context_pages=[1])


def placed(tmp_path, *, offset=None):
    layout = k.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("TOP")
    top.shapes(layout.layer(1, 0)).insert(k.Box(0, 0, 100, 80))
    top.shapes(layout.layer(2, 0)).insert(k.Box(50, 20, 140, 60))
    if offset is not None:
        top.shapes(layout.layer(1, 0)).insert(k.Box(130, offset, 160, offset + 80))
    path = tmp_path / "context.gds"
    layout.write(str(path))
    return read_layout(path, flatten=True, top_cell="TOP")


@pytest.mark.parametrize(
    "operation,area",
    [
        ("union", 9600),
        ("intersection", 2000),
        ("difference", 6000),
        ("complement", 6000),
        ("xor", 7600),
    ],
)
def test_derived_area_uses_material(tmp_path, operation, area):
    names = ("universe", "operand") if operation == "complement" else ("left", "right")
    expression = dict(op=operation, evidence_pages=[1])
    for name, layer in zip(names, "AB"):
        expression[name] = dict(op="layer", name=layer, evidence_pages=[1])
    program = dict(
        **IDENTITY,
        backend="klayout_derived_area_v1",
        semantic_scope="unconditional_candidate",
        expression=expression,
        spec=dict(
            operation="minimum_component_area",
            threshold_nm2=2000,
            material_basis="minimum_coherence_merged_net_area",
        ),
    )
    design = placed(tmp_path)
    result = execute_context(design, program, MAPPING)
    assert int(result["derivation_trace"][-1]["area_nm2"]) == area
    assert result["candidate_violation_count"] == int(operation == "xor")
    expression[names[1]]["evidence_pages"] = [2]
    with pytest.raises(FRCError):
        execute_context(design, program, MAPPING)


@pytest.mark.parametrize(
    "operation,axis,limit,expected",
    [
        ("minimum_axis_overlap", "X", 50, 0),
        ("minimum_axis_overlap", "X", 51, 1),
        ("minimum_two_end_extension", "Y", 20, 0),
        ("minimum_two_end_extension", "Y", 21, 1),
        ("minimum_two_end_extension", "X", 0, 1),
    ],
)
def test_axis_endpoints(tmp_path, operation, axis, limit, expected):
    spec = dict(
        operation=operation,
        axis=axis,
        threshold_nm=limit,
        pair_domain="positive_area_intersection",
        material_basis="individual_rectangles_no_merging",
    )
    program = dict(
        **IDENTITY,
        backend="rect_interlayer_context_v1",
        target_layer="A",
        other_layer="B",
        semantic_scope="unconditional_candidate",
        spec=spec,
    )
    result = execute_context(placed(tmp_path), program, MAPPING)
    assert result["total_pair_count"] == result["evaluated_object_count"] == 1
    assert result["candidate_violation_count"] == expected


@pytest.mark.parametrize(
    "offset,prl,state",
    [(90, -10, "not_applicable"), (80, 0, "not_applicable"), (79, 1, "violates_candidate")],
)
def test_signed_projection(tmp_path, offset, prl, state):
    predicate = dict(
        schema="frc.conditional_candidate.v1",
        fields={"prl": "nm", "spacing": "nm"},
        applicability=dict(field="prl", compare="gt", value="0", unit="nm"),
        requirement=dict(field="spacing", compare="gte", value="31", unit="nm"),
    )
    options = dict(
        material="merged_minimum_coherence",
        shielding="none",
        pair_domain="different_merged_components",
    )
    program = dict(
        **IDENTITY,
        backend="klayout_signed_boundary_context_v1",
        target_layer="A",
        normal_axis="X",
        regions={},
        geometry_options=options,
        predicate=predicate,
    )
    result = execute_context(placed(tmp_path, offset=offset), program, MAPPING)
    (row,) = result["results"]
    assert row["state"] == state
    assert row["measurement"] == {
        "normal_clearance_nm": "30",
        "signed_projected_overlap_nm": str(prl),
    }
