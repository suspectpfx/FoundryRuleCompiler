"""Check source bindings independently of any external model service."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from examples.spacing import synthetic_page
from frc_core.cli import main
from frc_core.io import read_json, sha256, write_json
from frc_core.review import reconcile
from frc_core.rules import compile_rules

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def fixture(tmp_path):
    (tmp_path / "page.pdf").write_bytes(synthetic_page())
    for name in ("rules", "response"):
        (tmp_path / f"{name}.json").write_bytes((EXAMPLES / f"{name}.synthetic.json").read_bytes())
    request = dict(pdf="page.pdf", pages=[1], rules="rules.json", response="response.json")
    write_json(tmp_path / "request.json", request)
    return request


def test_local_reconciliation_and_replay(tmp_path, fixture, capsys, monkeypatch):
    monkeypatch.setattr("urllib.request.build_opener", lambda *_: pytest.fail("network call"))
    run = tmp_path / "run"
    assert main(["reconcile", "--request", str(tmp_path / "request.json"), "--out", str(run)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["matched_rules"] == 1 and not result["automatic_execution_authorized"]
    assert result["pdf_sha256"] == sha256(tmp_path / "page.pdf")
    doc = read_json(run / "rules.json")
    plan = compile_rules(doc)
    p = plan["programs"][0]
    assert p["threshold"] == 120 and p["prl_gt_nm"] == 199
    assert (
        p["source_evidence"]["quote_verified"] and p["source_evidence"]["document_bytes_verified"]
    )
    assert not p["source_evidence"]["formal_approval"]
    replay = reconcile(dict(fixture, response="run/proposal.json"), tmp_path, tmp_path / "replay")
    assert replay["rules_sha256"] == result["rules_sha256"]
    (tmp_path / "page.pdf").write_bytes(b"changed")
    assert compile_rules(doc)["status"] == "blocked"


@pytest.mark.parametrize(
    "key,value",
    [
        ("objects", ["OTHER"]),
        ("value", "121"),
        ("measurement", "width"),
        ("operator", ">"),
        ("unit", "um"),
        ("conditions", ["PRL > 200 nm"]),
        ("exceptions", ["window"]),
        ("references", ["footnote 2"]),
        ("table_description", "separate unit column"),
        ("figure_description", "unresolved arrow"),
    ],
)
def test_proposal_cannot_change_fields(tmp_path, fixture, key, value):
    path = tmp_path / "response.json"
    data = read_json(path)
    data["proposals"][0]["interpretation"][key] = value
    write_json(path, data)
    out = tmp_path / "run"
    with pytest.raises(ValueError):
        reconcile(fixture, tmp_path, out)
    assert not (out / "rules.json").exists()


@pytest.mark.parametrize(
    "fault", ["missing", "extra", "unknown", "wrong_tag", "unverified", "stale_text"]
)
def test_incomplete_or_stale_response(tmp_path, fixture, fault, capsys):
    data = read_json(tmp_path / "response.json")
    item = data["proposals"][0]
    if fault == "missing":
        data["proposals"] = []
    if fault == "extra":
        data["proposals"].append(dict(deepcopy(item), rule_id="EXTRA"))
    if fault == "unknown":
        data["unknown"] = ["table continuation"]
    if fault == "wrong_tag":
        item["rule_id"] = "UNRELATED"
    if fault == "unverified":
        item["source_quotes"][0]["quote"] = "spacing >= 121 nm"
    if fault == "stale_text":
        reconcile(fixture, tmp_path, tmp_path / "first")
        data = read_json(tmp_path / "first/proposal.json")
        data["source_documents"][0]["text_sha256"] = "f" * 64
    write_json(tmp_path / "response.json", data)
    out = tmp_path / "run"
    assert main(["reconcile", "--request", str(tmp_path / "request.json"), "--out", str(out)]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    assert not (out / "rules.json").exists()


@pytest.mark.parametrize(
    "guard", ["PRL >= 200 nm", "prl > 200 nm", "PRL ≥ 200 nm", "PRL >= 200 nm or PRL > 100 nm"]
)
def test_missing_trigger_blocks_compilation(guard):
    doc = read_json(EXAMPLES / "rules.synthetic.json")
    quote = "Spacing >= 120 nm when " + guard
    doc["rules"][0].update(
        conditions=[],
        source=dict(kind="page_text", text=quote, quote=quote, page=1, document_sha256="a" * 64),
    )
    assert compile_rules(doc)["status"] == "blocked"


@pytest.mark.parametrize("token", ["1_20", " 120", "120 ", "１２０"])
def test_manufacturing_values_require_decimal_syntax(token):
    doc = read_json(EXAMPLES / "rules.synthetic.json")
    doc["rules"][0]["constraint"]["value"] = token
    assert compile_rules(doc)["status"] == "blocked"
