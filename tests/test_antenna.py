import copy

import klayout.db as k
import pytest

from frc_core.antenna import Rejected, check, compare_klayout


def ir(two=False):
    layers = {
        "POLY": {"gds": [1, 0], "kind": "gate_poly"},
        "ACTIVE": {"gds": [2, 0], "kind": "active"},
        "V0": {"gds": [3, 0], "kind": "via"},
        "M1": {"gds": [4, 0], "kind": "low_ohmic"},
    }
    first = {
        "stage_id": "M1_ETCH",
        "conductors": ["POLY", "V0", "M1"],
        "connections": [["POLY", "V0"], ["V0", "M1"]],
        "charge_layers": ["M1"],
        "metric": "area_ratio",
        "thickness_nm": "0",
        "limit": "10",
        "operator": ">",
        "diode_model": "none",
    }
    stages = [first]
    if two:
        layers.update(V1={"gds": [5, 0], "kind": "via"}, M2={"gds": [6, 0], "kind": "low_ohmic"})
        second = copy.deepcopy(first)
        second.update(
            stage_id="M2_CUMULATIVE_DECLARATION",
            conductors=first["conductors"] + ["V1", "M2"],
            charge_layers=["M1", "M2"],
            connections=first["connections"] + [["M1", "V1"], ["V1", "M2"]],
        )
        stages.append(second)
    return {
        "schema": "frc.antenna_research_ir.v1",
        "interpretation_id": "SYNTHETIC_PLANAR",
        "layers": layers,
        "gate_poly": "POLY",
        "gate_active": "ACTIVE",
        "gate_model": "planar_projected_intersection_area",
        "stages": stages,
        "unresolved": [],
        "max_shapes": 1000,
        "max_pair_operations": 10000,
    }


def layout(
    path,
    width=100,
    two=False,
    broken=False,
    hierarchy=False,
    labels=False,
    contact_edge_only=False,
    dbu=0.001,
):
    ly = k.Layout()
    ly.dbu = dbu
    top = ly.create_cell("ANT_TOP")
    target = ly.create_cell("ANT_UNIT") if hierarchy else top
    data = {
        1: k.Box(0, 0, 10, 100),
        2: k.Box(-10, 0, 20, 10),
        3: k.Box(10, 0, 20, 10) if contact_edge_only else k.Box(0, 0, 10, 10),
        4: k.Box(0, 0, width, 10),
    }
    if two:
        data.update(
            {
                5: k.Box(80000, 0, 80010, 10) if broken else k.Box(20, 0, 30, 10),
                6: k.Box(0, 0, 5000, 10),
            }
        )
    for number, shape in data.items():
        target.shapes(ly.layer(number, 0)).insert(shape)
    if labels:
        target.shapes(ly.layer(4, 0)).insert(
            k.Text("THIS_LABEL_DOES_NOT_MAKE_CONNECTION", k.Trans(0, 0))
        )
    if hierarchy:
        top.insert(k.CellInstArray(target.cell_index(), k.Trans(k.Trans.R90, 2000, 1000)))
    ly.write(str(path))
    return top.name


@pytest.mark.parametrize("fmt", ["gds", "oas"])
@pytest.mark.parametrize("width,violation", [(99, False), (100, False), (101, True)])
def test_actual_layout_area_ratio_boundary(tmp_path, fmt, width, violation):
    path = tmp_path / ("boundary." + fmt)
    top = layout(path, width)
    result = check(path, top, ir())
    net = result["stages"][0]["nets_with_gates"][0]
    assert net["gate_area_nm2"] == 100
    assert net["charge_area_nm2"] == width * 10
    assert net["violation"] is violation
    assert (
        result["execution_complete"]
        and not result["process_qualified"]
        and not result["whole_design_signoff"]
    )


def test_each_declared_stage_uses_actual_via_connectivity(tmp_path):
    path = tmp_path / "stages.gds"
    top = layout(path, two=True)
    result = check(path, top, ir(True))
    assert result["stages"][0]["violations"] == 0
    assert result["stages"][1]["violations"] == 1
    layout(path, two=True, broken=True)
    result = check(path, top, ir(True))
    assert result["stages"][1]["violations"] == 0
    assert result["stages"][1]["non_gate_clusters"] == 2


def test_boundary_only_via_touch_is_not_positive_area_contact(tmp_path):
    path = tmp_path / "edge.gds"
    top = layout(path, width=101, contact_edge_only=True)
    result = check(path, top, ir())
    assert result["violations"] == 0
    assert result["stages"][0]["nets_with_gates"][0]["charge_area_nm2"] == 0


def test_hierarchy_preserves_top_coordinates_and_dimensioned_sidewall(tmp_path):
    path = tmp_path / "hierarchy.oas"
    top = layout(path, hierarchy=True)
    rule = ir()
    rule["stages"][0].update(metric="sidewall_ratio", thickness_nm="5", limit="11")
    result = check(path, top, rule)
    net = result["stages"][0]["nets_with_gates"][0]
    assert net["charge_perimeter_nm"] == 220
    assert net["ratio_exact"] == {"numerator": 11, "denominator": 1}
    assert not net["violation"]
    assert all(point[0] >= 1900 for obj in net["objects"] for point in obj["geometry"]["hull"])


def test_text_labels_never_make_geometry_or_connections(tmp_path):
    path = tmp_path / "labels.gds"
    top = layout(path, labels=True)
    result = check(path, top, ir())
    assert result["ignored_text_labels"] == 1
    assert result["stages"][0]["nets_with_gates"][0]["charge_area_nm2"] == 1000


@pytest.mark.parametrize(
    "damage",
    [
        "unknown",
        "fin",
        "diode",
        "well",
        "no_via",
        "off_layer",
        "budget",
        "shape_budget",
        "boolean_limit",
        "nan",
        "inf",
        "duplicate_stage",
        "unknown_key",
        "layer_alias",
        "duplicate_connection",
        "wrong_top",
        "wrong_dbu",
    ],
)
def test_unsupported_or_incomplete_context_fails_closed(tmp_path, damage):
    path = tmp_path / "bad.gds"
    top = layout(path)
    rule = ir()
    if damage == "unknown":
        rule["unresolved"] = ["UNKNOWN_FOOTNOTE"]
    if damage == "fin":
        rule["gate_model"] = "unapproved_fin_effective_area"
    if damage == "diode":
        rule["stages"][0]["diode_model"] = "arbitrary_credit"
    if damage == "well":
        rule["layers"]["M1"]["kind"] = "body_high_ohmic"
    if damage == "no_via":
        rule["stages"][0]["connections"] = [["POLY", "M1"]]
    if damage == "off_layer":
        rule["layers"]["M1"]["gds"] = [999, 0]
    if damage == "budget":
        rule["max_pair_operations"] = 1
    if damage == "shape_budget":
        rule["max_shapes"] = 1
    if damage == "boolean_limit":
        rule["stages"][0]["limit"] = True
    if damage == "nan":
        rule["stages"][0]["limit"] = "NaN"
    if damage == "inf":
        rule["stages"][0]["limit"] = "Infinity"
    if damage == "duplicate_stage":
        rule["stages"].append(copy.deepcopy(rule["stages"][0]))
    if damage == "unknown_key":
        rule["assume_qualified"] = True
    if damage == "layer_alias":
        rule["layers"]["M1"]["gds"] = [3, 0]
    if damage == "duplicate_connection":
        rule["stages"][0]["connections"].append(["V0", "POLY"])
    if damage == "wrong_top":
        top = "NOT_SUBMITTED_TOP"
    if damage == "wrong_dbu":
        layout(path, dbu=0.002)
    with pytest.raises(Rejected):
        check(path, top, rule)


@pytest.mark.parametrize("fmt", ["gds", "oas"])
@pytest.mark.parametrize("width", [99, 100, 101])
def test_native_primitive_compares_marker_geometry_not_counts(tmp_path, fmt, width):
    path = tmp_path / ("comparison." + fmt)
    top = layout(path, width)
    result = compare_klayout(path, top, ir())
    assert result["marker_geometry_equal"]
    assert result["native_marker_area_nm2"] == (width * 10 if width > 100 else 0)
    assert not result["matching_foundry_reference"] and not result["whole_design_signoff"]


@pytest.mark.parametrize("damage", ["sidewall", "multiple_stages", "fractional_limit"])
def test_native_comparison_rejects_other_profiles(tmp_path, damage):
    path = tmp_path / "native_scope.gds"
    top = layout(path, two=damage == "multiple_stages")
    rule = ir(damage == "multiple_stages")
    if damage == "sidewall":
        rule["stages"][0].update(metric="sidewall_ratio", thickness_nm="5")
    if damage == "fractional_limit":
        rule["stages"][0]["limit"] = "10.1"
    with pytest.raises(Rejected):
        compare_klayout(path, top, rule)
