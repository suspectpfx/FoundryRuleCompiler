"""Regression cases for physical coordinates, numeric fields and source integrity."""

from pathlib import Path

import klayout.db as k
import pytest

from examples.spacing import synthetic_page
from foundry_rule_compiler.layout import read_layout
from frc_core.antenna import _fraction
from frc_core.electrical import compare_voltages, quantity
from frc_core.geometry_runtime import DERIVED_TARGETS, check_programs, example_program
from frc_core.io import read_json
from frc_core.review import reconcile
from frc_core.rules import compile_rules

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def bound_document(tmp_path):
    source = tmp_path / "page.pdf"
    source.write_bytes(synthetic_page())
    request = {
        "pdf": source.name,
        "pages": [1],
        "rules": str(EXAMPLES / "rules.synthetic.json"),
        "response": str(EXAMPLES / "response.synthetic.json"),
    }
    result = reconcile(request, tmp_path, tmp_path / "review")
    return read_json(result["rules"])


def test_transcript_is_checked_against_pdf_bytes(tmp_path):
    doc = bound_document(tmp_path)
    evidence = compile_rules(doc)["programs"][0]["source_evidence"]
    assert evidence["pdf_page_text_verified"]
    rule = doc["rules"][0]
    rule["constraint"]["value"] = "180"
    for field in ("text", "quote"):
        rule["source"][field] = rule["source"][field].replace("120", "180")
    record = next(iter(doc["source_documents"].values()))
    record["pages"][0]["text"] = rule["source"]["text"]
    assert compile_rules(doc)["status"] == "blocked"


@pytest.mark.parametrize("fault", ["absent", "corrupt", "truncated"])
def test_page_verification_fails_closed(tmp_path, fault):
    import hashlib

    doc = bound_document(tmp_path)
    source = doc["rules"][0]["source"]
    record = next(iter(doc["source_documents"].values()))
    if fault == "absent":
        source["page"] = record["pages"][0]["page"] = 2
    elif fault == "corrupt":
        Path(record["path"]).write_bytes(b"invalid")
        pin = hashlib.sha256(b"invalid").hexdigest()
        source["document_sha256"] = pin
        doc["source_documents"] = {pin: record}
    else:
        source["quote"] = "spacing >= 120 nm"
        doc["rules"][0]["conditions"] = []
    assert compile_rules(doc)["status"] == "blocked"


@pytest.mark.parametrize(
    "text,accepted",
    [
        ("When PRL >= 200 nm, spacing >= 120 nm.", False),
        ("spacing >= 120 nm\nwhen PRL > 199 nm.", False),
        ("spacing >= 120 nm except in a window.", False),
        ("spacing >= 120 nm².", False),
        ("spacing >= 120 nm/step.", False),
        ("spacing >= 120 nm. Again, spacing >= 120 nm.", False),
        ("spacing >= 120 nm. PRL > 20 nm applies elsewhere.", True),
    ],
)
def test_partial_quotation(text, accepted):
    doc = read_json(EXAMPLES / "rules.synthetic.json")
    doc["rules"][0].update(
        conditions=[],
        source=dict(
            kind="page_text", page=1, text=text, quote="spacing >= 120 nm", document_sha256="a" * 64
        ),
    )
    assert compile_rules(doc)["all_declared_requirements_compiled"] is accepted


@pytest.mark.parametrize("fmt", ["gds", "oas"])
@pytest.mark.parametrize("sign", [-1, 1])
def test_nested_placement_cannot_wrap_native_points(tmp_path, fmt, sign):
    layout = k.Layout()
    layout.dbu = 0.001
    root = layout.create_cell("TOP")
    leaf = layout.create_cell("CHILD")
    leaf.shapes(layout.layer(1, 0)).insert(k.Box(0, 0, 30, 80))
    for name in ("FIRST", "SECOND", "THIRD"):
        parent = layout.create_cell(name)
        parent.insert(k.CellInstArray(leaf.cell_index(), k.Trans(sign * 800_000_000, 0)))
        leaf = parent
    root.insert(k.CellInstArray(leaf.cell_index(), k.Trans()))
    path = tmp_path / ("bounds." + fmt)
    layout.write(str(path))
    with pytest.raises(ValueError, match="coordinate exceeds"):
        read_layout(path, flatten=True, top_cell="TOP")


@pytest.mark.parametrize("name", sorted(DERIVED_TARGETS))
def test_explicit_binding_cannot_be_ignored(name, tmp_path):
    with pytest.raises(ValueError, match="derived layer"):
        check_programs(tmp_path / "unused.gds", "TOP", {name: [7, 1]}, [example_program()])


@pytest.mark.parametrize("token", ["1_0", "１", " 1", "1 ", "0.2_0"])
def test_reject_ambiguous_electrical_quantities(token):
    with pytest.raises(ValueError):
        quantity(token)
    with pytest.raises(ValueError):
        _fraction(token, "stage ratio")


def test_exact_voltage_delta_can_be_longer_than_either_input():
    result = compare_voltages(
        [dict(scenario_id="S", voltage_V={"A": "1e100", "B": "1e-100"})],
        [dict(limit_id="L", nets=["A", "B"], limit_V="1e100", operator=">=", scenario_ids=["S"])],
    )
    assert result["violations"] == 0
    assert result["limits"][0]["same_scenario_max_delta_V"] == "9" * 100 + "." + "9" * 100


@pytest.mark.parametrize(
    "text",
    [
        "Spacing >= 120 nm if width >= 300 nm",
        "Spacing >= 120 nm only in region X",
        "Spacing >= 120 nm when drawn vertically",
        "Spacing >= 120 nm or gap >= 140 nm",
        "Spacing >= 120 nm when parallel run length is 1 um",
    ],
)
def test_unsupported_qualifier_never_becomes_unconditional(text):
    doc = read_json(EXAMPLES / "rules.synthetic.json")
    doc["rules"][0].update(
        conditions=[],
        source=dict(kind="page_text", page=1, text=text, quote=text, document_sha256="a" * 64),
    )
    assert compile_rules(doc)["status"] == "blocked"
