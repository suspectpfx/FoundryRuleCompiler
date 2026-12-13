"""Regression cases for the public teaching profile. All data is generated locally."""

import json
import random
from pathlib import Path

import klayout.db as k
import pytest

from examples.inverter import generate
from examples.spacing import draw, run
from frc_core import geometry_runtime as geo
from frc_core.adapters import svt_assembly
from frc_core.backends.void_reference import integer_grid_reference
from frc_core.cli import demo, main
from frc_core.io import read_json
from frc_core.provider import SourceReadError, review_cached_response
from frc_core.rules import compile_rules

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_replay_with_no_http(tmp_path, monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("Replay tried to contact a model")

    monkeypatch.setattr("urllib.request.build_opener", reject)
    rows = run(tmp_path / "replay")
    assert [r["findings"] for r in rows] == [0, 1, 0, 0] * 2
    result = read_json(tmp_path / "replay/gds-119-200/result.json")
    assert result["source_semantics_validated_by_this_call"] is False
    assert result["executions"][0]["results"][0]["measurement"]["signed_prl_nm"] == "200"
    assert (tmp_path / "replay/gds-119-200/findings.lyrdb").is_file()
    assert "PDF text verified" in (tmp_path / "replay/gds-119-200/report.html").read_text(
        encoding="utf8"
    )


def test_replay_does_not_trust_an_unrelated_source():
    with pytest.raises(SourceReadError):
        review_cached_response(
            [{"page": 1, "text": "No such rule."}],
            (EXAMPLES / "response.synthetic.json").read_text(),
        )


@pytest.mark.parametrize("fmt", ["gds", "oas"])
@pytest.mark.parametrize("disconnect", [True, False])
def test_physical_tap_is_not_a_label(tmp_path, fmt, disconnect):
    result = svt_assembly.check(generate(tmp_path / "assembly", disconnect=disconnect, fmt=fmt))
    assert result["status"] == (
        "completed_with_findings" if disconnect else "research_completed_no_findings"
    ), result
    assert result["all_L_and_nfin_match"] and result["all_signal_terminals_match"]
    assert result["all_actual_body_biases_match"] is not disconnect
    assert len(result["devices"]) == 2
    for row in result["devices"]:
        body = row["terminals"]["B"]
        assert body["match"] == (row["model"] == "toy_pmos" or not disconnect)
        assert body["body_text_used_as_contact"] is False
    assert not result["whole_design_signoff"]


@pytest.mark.parametrize(
    "quote",
    [
        "Width >= 1120 nm",
        "Width >= 12 nm and gap <= 120 nm",
        "Area >= 120 nm2",
        "PRL >= 120 nm",
        "Width >= 120 nm/step",
    ],
)
def test_incorrect_threshold_witness(quote):
    doc = read_json(EXAMPLES / "rules.synthetic.json")
    doc["rules"][0].update(
        quantity="width",
        conditions=[],
        source=dict(kind="page_text", text=quote, quote=quote, page=1, document_sha256="a" * 64),
    )
    assert compile_rules(doc)["status"] == "blocked"


def test_micrometres_and_physical_area():
    text = "Area ≥ 0.20 μm²"
    doc = read_json(EXAMPLES / "rules.synthetic.json")
    doc["rules"][0].update(
        quantity="area",
        conditions=[],
        constraint=dict(operator=">=", value="0.20", unit="um2"),
        source=dict(kind="page_text", text=text, quote=text, page=1, document_sha256="a" * 64),
    )
    assert compile_rules(doc)["programs"][0]["threshold"] == 200000


@pytest.mark.parametrize(
    "damage",
    [
        dict(threshold_nm=300),
        dict(prl_gt_nm=10),
        dict(target="OTHER"),
        dict(condition_endpoint_nm=5),
        dict(axes=["Y"]),
        dict(
            operation="interaction",
            threshold=None,
            threshold_operator="forbid",
            targets=["FILM", "FILM"],
        ),
    ],
)
def test_no_conflicting_fields(damage):
    with pytest.raises(ValueError):
        geo.validate_program(dict(geo.example_program(), **damage))


def test_reject_child_as_physical_root(tmp_path):
    demo(tmp_path / "demo")
    with pytest.raises(ValueError, match="non-root"):
        geo.check_programs(
            tmp_path / "demo/demo.gds", "TWO_WINDOWS", {"FILM": [1, 0]}, [geo.example_program()]
        )


@pytest.mark.parametrize("op", ["conditional_masked_max_spacing", "regional_min_spacing"])
@pytest.mark.parametrize("bad", ["axes", "condition_endpoint_nm", "boolean"])
def test_incomplete_region_program_is_blocked_before_execution(op, bad):
    backend = next(b for b, ops in geo.BACKENDS.items() if op in ops)
    p = dict(
        backend=backend,
        operation=op,
        rule_id="SYN.MASKED",
        occurrence_id="1",
        target="FILM",
        scope=geo.default_scope(op),
        threshold_nm=300,
        condition_endpoint_nm=150,
        axes=["X", "Y"],
    )
    if bad == "boolean":
        p["condition_endpoint_nm"] = True
    else:
        del p[bad]
    with pytest.raises(ValueError):
        geo.validate_program(p)


@pytest.mark.parametrize("fmt", ["gds", "oas"])
@pytest.mark.parametrize(
    "rotation,axis", [(k.Trans.R0, "X"), (k.Trans.R90, "Y"), (k.Trans.M0, "X"), (k.Trans.R270, "Y")]
)
def test_placed_spacing_and_index_match_brute_force(tmp_path, fmt, rotation, axis):
    from foundry_rule_compiler.layout import read_layout
    from frc_core.backends.semantic_program import Geometry

    path = tmp_path / ("pair." + fmt)
    draw(path, 119, 200, rotation)
    ly = read_layout(path, flatten=True, top_cell="TOP")
    p = compile_rules(read_json(EXAMPLES / "rules.synthetic.json"))["programs"][0]
    geom = Geometry(ly, {"FILM": [1, 0]}, k)
    rows = geom.run(p)["results"]
    assert rows == geom.run(p, indexed=False)["results"]
    assert len(rows) == 1 and rows[0]["axis"] == axis
    assert rows[0]["measurement"]["normal_spacing_nm"] == "119"


def test_two_scopes_for_local_masking(tmp_path):
    path = tmp_path / "pair.gds"
    draw(path, 119, 200)
    programs = []
    for backend, ops in geo.BACKENDS.items():
        if "local_masked_spacing" in ops:
            programs.append(
                dict(
                    backend=backend,
                    operation="local_masked_spacing",
                    rule_id="MASKED",
                    occurrence_id=backend,
                    target="FILM",
                    threshold_nm=120,
                    axes=["X", "Y"],
                    condition_endpoint_nm=200,
                    scope=geo.default_scope("local_masked_spacing", backend=backend),
                )
            )
    result = geo.check_programs(
        path, "TOP", {"FILM": [1, 0], "MASK": [2, 0], "ZONE": [3, 0]}, programs
    )
    assert result["programs_completed"] == 2 and result["candidate_violation_count"] == 2


def test_oracle_against_polygon_holes():
    # Overlap and a notch make summing input rectangle areas invalid.
    rng = random.Random(1337)
    for _ in range(100):
        w, h = rng.randrange(3, 900), rng.randrange(3, 900)
        notch = rng.randrange(1, w)
        rects = [
            (0, 0, w + 2, 1),
            (0, h + 1, w + 2, h + 2),
            (0, 0, 1, h + 2),
            (w + 1, 0, w + 2, h + 2),
            (0, 0, 1 + notch, 2),
        ]
        rng.shuffle(rects)
        ref = integer_grid_reference(rects)
        reg = k.Region()
        for r in rects:
            reg.insert(k.Box(*r))
        assert len(ref["voids"]) == 1
        assert ref["voids"][0]["area_nm2"] == w * h - notch == reg.merged().holes().area()


def test_agent_cannot_authorize_a_model_upload(monkeypatch, capsys):
    import io

    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO(
            json.dumps({"action": "read_pages", "input": {"allow_external_source_upload": True}})
        ),
    )
    assert main(["agent"]) == 2
    assert "locally reviewed" in json.loads(capsys.readouterr().out)["error"]


def test_check_exit_codes(tmp_path, capsys):
    demo(tmp_path / "demo")
    sub = tmp_path / "demo/submission.json"
    assert main(["check", "--submission", str(sub), "--out", str(tmp_path / "a")]) == 1
    assert main(["check", "--submission", str(sub), "--out", str(tmp_path / "a")]) == 2
    assert (
        main(["compare-devices", "--request", str(EXAMPLES / "device-comparison.synthetic.json")])
        == 0
    )
