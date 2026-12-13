"""Retained operation dispatch on actual geometry, not process qualification."""

import klayout.db as k
import pytest

from frc_core import geometry_runtime as g


@pytest.fixture
def input_layout(tmp_path):
    ly = k.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("TOP")
    child = ly.create_cell("INPUT")
    names = [
        "FILM",
        "WINDOW",
        "DOMAIN",
        "SUBSTRATE",
        "AA",
        "MASK",
        "BASE",
        "ZONE",
        "FRAME",
        "MARK_A",
        "AR",
        "INNER",
        "GATE",
        "MARK_B",
        "EXCLUSION",
        "RESISTOR",
        "KEEP",
        "OUTER",
        "TAP_A",
        "TAP_B",
        "GATE_CUT",
        "LOCAL",
        "TRIM",
        "BRIDGE",
        "DIFF",
        "VIA",
        "ROUTE",
    ]
    mapping = {name: [i + 1, 0] for i, name in enumerate(names)}
    for name in names:
        ly.layer(*mapping[name])
    for name, coords in [
        ("FILM", (0, 0, 1000, 1000)),
        ("FILM", (1200, 0, 2200, 1000)),
        ("DOMAIN", (-1000, -1000, 5000, 5000)),
        ("INNER", (300, 300, 500, 500)),
        ("GATE", (200, 200, 400, 600)),
        ("OUTER", (3000, 0, 3100, 100)),
        ("MASK", (3000, 340, 3100, 440)),
    ]:
        child.shapes(ly.layer(*mapping[name])).insert(k.Box(*coords))
    top.insert(k.CellInstArray(child.cell_index(), k.Trans(5000, -7000)))
    path = tmp_path / "profile-input.gds"
    ly.write(str(path))
    return path, mapping


@pytest.mark.parametrize("op", g.SUPPORTED_OPERATIONS)
def test_actual_geometry_profile_dispatch(input_layout, op):
    path, mapping = input_layout
    backend = next(name for name, ops in g.BACKENDS.items() if op in ops)
    p = {
        "backend": backend,
        "operation": op,
        "rule_id": "DEMO." + op,
        "occurrence_id": "synthetic-" + op,
        "source": {
            "kind": "synthetic",
            "text": "Synthetic software dispatch input, not an approved process rule.",
        },
        "axes": ["X", "Y"],
    }
    if backend == "frc_source_batch_geometry_v1":
        p.update(
            targets=["FILM"],
            threshold=200000 if op in ("area", "void_area") else 120,
            threshold_operator=">=",
            prl_gt_nm=0,
        )
        if op == "interaction":
            p.update(targets=["FILM", "INNER"], threshold=None, threshold_operator="forbid")
    else:
        p.update(
            scope=g.default_scope(op), threshold_nm=120, condition_endpoint_nm=200, target="FILM"
        )
        if backend == "frc_source_context_v1":
            p.update(a="OUTER", b="MASK")
        if op == "different_net_spacing":
            p.update(rule_id="SYN.NET", a="FILM", b="FILM", threshold_nm=250)
        if op in (
            "conditional_max_width",
            "conditional_max_spacing",
            "conditional_masked_max_spacing",
        ):
            p.update(threshold_nm=300, condition_endpoint_nm=150)
        if "enclosure" in op:
            p.update(
                rule_id="SYN.ENC.EXT" if op.startswith("expanded") else "SYN.ENC",
                a="INNER",
                b="FILM",
                threshold_nm=40 if op.startswith("expanded") else 20,
            )
        if op in ("euclidean_cut_spacing", "expanded_cut_spacing"):
            p.update(
                rule_id="SYN.EXTEND" if op.startswith("expanded") else "SYN.CUT",
                a="INNER",
                b="FILM",
                threshold_nm=40 if op.startswith("expanded") else 20,
            )
        if op == "signed_cut_spacing":
            p.update(rule_id="SYN.CUT.Y", threshold_nm=60)
    if backend != "frc_source_batch_geometry_v1":
        if backend == "frc_source_context_v1":
            p.pop("target")
        if op in ("vertical_edge_lattice", "vertical_rectangle"):
            p.pop("threshold_nm")
        if op not in (
            "conditional_max_width",
            "conditional_max_spacing",
            "conditional_masked_max_spacing",
            "regional_min_spacing",
            "local_masked_spacing",
        ):
            p.pop("condition_endpoint_nm")
    result = g.check_programs(path, "TOP", mapping, [p])
    assert result["programs_failed"] == 0, result["executions"][0]
    assert result["actual_geometry_recomputed"] and not result["process_qualified"]


@pytest.mark.parametrize(
    "damage",
    [
        {"conditions": ["unimplemented_voltage"]},
        {"exceptions": ["unknown_region"]},
        {"unknown": ["unresolved"]},
        {"scope_sha256": "0" * 64},
    ],
)
def test_ignored_semantic_fields_rejected(damage):
    p = dict(g.example_program(), **damage)
    with pytest.raises(ValueError):
        g.validate_program(p)
