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


def material(layout, spec, **limits):
    program = dict(
        **IDENTITY,
        backend="klayout_material_checks_v1",
        target_layer="A",
        semantic_scope="unconditional_candidate",
        spec=spec,
    )
    return execute_context(layout, program, MAPPING, **limits)


@pytest.mark.parametrize(
    "kind,threshold,count",
    [("minimum", 2400, 0), ("minimum", 2401, 1), ("maximum", 8000, 0), ("maximum", 7999, 1)],
)
def test_component_limits(tmp_path, kind, threshold, count):
    spec = dict(
        operation=kind + "_component_area",
        threshold_nm2=threshold,
        material_basis="minimum_coherence_merged_net_area",
    )
    layout = placed(tmp_path, offset=0)
    result = material(layout, spec)
    assert sorted(int(row["measurement"]["area_nm2"]) for row in result["results"]) == [2400, 8000]
    assert result["candidate_violation_count"] == count
    with pytest.raises(FRCError, match="limit"):
        material(layout, spec, max_pairs=1)


def test_density_uses_clipped_area_and_exact_endpoints(tmp_path):
    layout = placed(tmp_path)
    spec = dict(
        operation="clipped_window_density",
        domain_layer="B",
        window_nm=[100, 100],
        step_nm=[100, 100],
        origin_nm=[30, 0],
        minimum="5/8",
        maximum="0.625",
        denominator="clipped_domain_area",
    )
    result = material(layout, spec)
    rows = sorted(result["results"], key=lambda r: r["objects"][0]["bbox_nm"])
    assert [r["measurement"]["ratio_exact"] for r in rows] == ["5/8", "0"]
    assert [r["measurement"]["domain_area_nm2"] for r in rows] == ["3200", "400"]
    assert [r["state"] for r in rows] == ["satisfies_candidate", "violates_candidate"]
    for options in (
        dict(minimum="2/3"),
        dict(step_nm=[101, 100]),
        dict(minimum="1/0"),
        dict(window_nm=[True, 100]),
        dict(denominator="window_area"),
    ):
        with pytest.raises(FRCError):
            material(layout, dict(spec, **options))
    with pytest.raises(FRCError, match="Window limit"):
        material(layout, spec, max_pairs=1)


@pytest.mark.parametrize("margin,expected", [(0, 0), (10, 0), (11, 404)])
def test_square_margin_reports_uncovered_area(tmp_path, margin, expected):
    ly = k.Layout()
    ly.dbu = 0.001
    cell = ly.create_cell("TOP")
    cell.shapes(ly.layer(1, 0)).insert(k.Box(10, 10, 90, 90))
    cell.shapes(ly.layer(2, 0)).insert(k.Box(0, 0, 100, 100))
    path = tmp_path / "enclosure.oas"
    ly.write(str(path))
    spec = dict(
        operation="all_sides_square_enclosure",
        outer_layer="B",
        margin_nm=margin,
        metric="square_all_sides",
    )
    result = material(read_layout(path, flatten=True, top_cell="TOP"), spec)
    (row,) = result["results"]
    assert int(row["measurement"]["uncovered_required_area_nm2"]) == expected
    assert int(row["measurement"]["uncovered_original_area_nm2"]) == 0
    assert result["candidate_violation_count"] == int(expected > 0)


@pytest.mark.parametrize("endpoint,violations", [(959, 0), (960, 0), (961, 1)])
def test_void_subtracts_nested_island(tmp_path, endpoint, violations):
    ly = k.Layout()
    ly.dbu = 0.001
    shapes = ly.create_cell("TOP").shapes(ly.layer(1, 0))
    for box in [(0, 0, 40, 2), (0, 32, 40, 34), (0, 2, 3, 32), (37, 2, 40, 32), (10, 10, 16, 20)]:
        shapes.insert(k.Box(*box))
    path = tmp_path / "island.gds"
    ly.write(str(path))
    spec = dict(
        operation="minimum_enclosed_void_area",
        threshold_nm2=endpoint,
        material_basis="bounded_complement_void_net_area",
    )
    result = material(read_layout(path, flatten=True, top_cell="TOP"), spec)
    (row,) = result["results"]
    assert row["measurement"]["area_nm2"] == "960" and row["measurement"]["hole_count"] == 1
    assert len(row["adjacent_material_objects"]) == 5
    assert result["candidate_violation_count"] == violations


@pytest.mark.parametrize(
    "backend",
    [
        "rect_facing_prl_region_v1",
        "rect_signed_projection_context_v1",
        "klayout_merged_isolated_prl_region_v1",
    ],
)
@pytest.mark.parametrize("prl", [29, 30, 31])
def test_native_and_rectangular_context_at_endpoint(tmp_path, backend, prl):
    predicate = dict(
        schema="frc.conditional_candidate.v1",
        fields={"spacing": "nm", "prl": "nm"},
        applicability=dict(field="prl", compare="gte", value="30", unit="nm"),
        requirement=dict(field="spacing", compare="gte", value="31", unit="nm"),
    )
    p = dict(
        **IDENTITY,
        backend=backend,
        target_layer="A",
        normal_axis="X",
        regions={},
        predicate=predicate,
    )
    if backend.startswith("klayout"):
        p["geometry_options"] = dict(material="merged", shielded=False)
    layout = placed(tmp_path, offset=80 - prl)
    result = execute_context(layout, p, MAPPING)
    (row,) = result["results"]
    assert row["state"] == ("violates_candidate" if prl >= 30 else "not_applicable")
    assert int(row["observations_from_layout"]["prl"]["value"]) == prl
    assert result["geometry_execution_complete"]
    predicate["fields"]["inside"] = "bool"
    predicate["applicability"] = {"all": [predicate["applicability"], dict(bool_field="inside")]}
    p["regions"]["inside"] = dict(
        layer="B",
        relation="both_whole_merged_components_covered_by_union"
        if backend.startswith("klayout")
        else "both_whole_polygons_covered_by_union",
    )
    assert execute_context(layout, p, MAPPING)["candidate_violation_count"] == 0
    with pytest.raises(FRCError):
        execute_context(layout, p, dict(A=[1, 0], B=[1, 0]))
    if backend.startswith("klayout") and prl >= 30:
        unknown = execute_context(layout, p, dict(A=[1, 0], B=[3, 0]))
        assert not unknown["geometry_execution_complete"] and unknown["blocked_pair_count"] == 1
