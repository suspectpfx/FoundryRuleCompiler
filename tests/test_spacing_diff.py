"""Review the partition independently, including the limits of its claim."""

import json
from pathlib import Path
from random import Random

import pytest

from examples.study import REFERENCE, VARIANTS, deck, run, verdict
from frc_core import spacing_diff
from frc_core.cli import dispatch, main
from frc_core.io import read_json, sha256
from frc_core.spacing_diff import Step, compare_spacing, partition

ROOT = Path(__file__).resolve().parents[1]


def request():
    return dict(
        reference=deck(REFERENCE), candidate=deck(VARIANTS["mixed"]), max_gap_nm=250, max_prl_nm=500
    )


def test_study_matches_published_results(tmp_path):
    rows = run(tmp_path / "study")
    assert (tmp_path / "study/results.csv").read_bytes() == (ROOT / "docs/results.csv").read_bytes()
    assert sum(bool(r["missed"] + r["extra"]) for r in rows) == 8
    assert sum(r["layouts"] for r in rows) == 160
    assert sum(r["fixed_detected"] for r in rows) == 6


def test_compare_cli_and_generated_layout_digests(tmp_path, capsys, monkeypatch):
    source = ROOT / "examples/compare.synthetic.json"
    monkeypatch.chdir(tmp_path)
    args = ["compare-spacing", "--request", str(source), "--out", "first"]
    assert main(args) == 1
    record = json.loads(capsys.readouterr().out)
    assert record == read_json(tmp_path / "first/comparison.json")
    assert record["counts"] == dict(both_flag=35700, missed=119, extra=0, both_clear=89181)
    assert record["native_projection_matched"] and not record["same_verdict_on_grid"]
    band = record["bands"][1]
    assert band["prl_nm"] == [200, 200] and band["differing_gaps_nm"] == [1, 119]
    assert len(band["probe"]["layouts"]) == 4
    for file, row in band["probe"]["layouts"].items():
        assert sha256(tmp_path / "first" / file) == row["sha256"]
        assert row["rule_indices"] == dict(reference=[0], candidate=[])
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


def test_equivalent_units_and_operators(tmp_path):
    data = request()
    data["candidate"] = deck(VARIANTS["same_endpoint"])
    middle = data["candidate"]["rules"][1]
    middle["constraint"].update(value="0.120", unit="um")
    middle["conditions"][0].update(value="1.99e-1", unit="um")
    answer = dispatch(dict(action="compare_spacing", input=data, output="run"), tmp_path)
    assert answer["same_verdict_on_grid"]
    assert answer["status"] == "completed"
    assert sum(answer["counts"].values()) == 125000


def test_singleton_domain_and_large_thresholds(tmp_path):
    data = dict(
        max_gap_nm=1,
        max_prl_nm=1,
        reference=deck([(10**12, ">=", 0)]),
        candidate=deck([(1, None, 0), (2, ">", 1)]),
    )
    result = compare_spacing(data, tmp_path, tmp_path / "first")
    assert result["counts"] == dict(both_clear=0, both_flag=0, missed=1, extra=0)
    assert result["layouts_replayed"] == 4


@pytest.mark.parametrize(
    "key,value",
    [
        ("max_gap_nm", False),
        ("max_prl_nm", 0),
        ("max_prl_nm", 1000001),
        ("unexpected", True),
        ("reference", deck([])),
        ("candidate", deck([(100, None, 0)] * 33)),
        ("candidate", dict(schema="frc.core.programs.v1", programs=[])),
    ],
)
def test_bad_input_does_not_create_output(tmp_path, key, value):
    data = request()
    data[key] = value
    with pytest.raises(ValueError):
        compare_spacing(data, tmp_path, tmp_path / "output")
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("fault", ["wrong_layer", "derived", "unresolved", "area", "two_layers"])
def test_no_implicit_projection_of_unsupported_inputs(tmp_path, fault):
    data = request()
    rule = data["candidate"]["rules"][0]
    if fault == "wrong_layer":
        rule["targets"] = ["OTHER"]
    if fault == "derived":
        for name in ("reference", "candidate"):
            for r in data[name]["rules"]:
                r["targets"] = ["IO_FILM"]
    if fault == "unresolved":
        rule["unknown"] = ["scope"]
    if fault == "area":
        rule["quantity"] = "area"
        rule["constraint"]["unit"] = "nm2"
    if fault == "two_layers":
        rule["targets"].append("OTHER")
    with pytest.raises(ValueError):
        compare_spacing(data, tmp_path, tmp_path / "output")


def test_native_disagreement_cannot_publish_success(tmp_path, monkeypatch):
    monkeypatch.setattr(spacing_diff, "_native_hits", lambda *args: {})
    with pytest.raises(AssertionError, match="KLayout"):
        compare_spacing(request(), tmp_path, tmp_path / "run")
    assert not (tmp_path / "run/comparison.json").exists()


def test_random_decks_against_every_grid_point():
    rng = Random(90210)
    for _ in range(250):
        g, p = rng.randint(1, 20), rng.randint(1, 20)
        a, b = (
            [
                (rng.randint(1, 24), rng.choice([">", ">=", None]), rng.randint(0, 24))
                for _ in range(rng.randint(1, 6))
            ]
            for _ in range(2)
        )

        def steps(deck):
            return [Step(1 if not op else max(1, n + (op == ">")), limit) for limit, op, n in deck]

        bands, counts = partition(steps(a), steps(b), g, p)
        grid = {}
        for band in bands:
            start, end = band["prl_nm"]
            for y in range(start, end + 1):
                assert y not in grid
                grid[y] = band
        assert set(grid) == set(range(1, p + 1))
        actual = dict.fromkeys(counts, 0)
        for y, band in grid.items():
            for x in range(1, g + 1):
                flags = verdict(a, x, y), verdict(b, x, y)
                label = ("both_clear", "extra", "missed", "both_flag")[2 * flags[0] + flags[1]]
                actual[label] += 1
                interval = band["differing_gaps_nm"]
                differs = bool(interval and interval[0] <= x <= interval[1])
                assert differs == (flags[0] != flags[1])
                if differs:
                    assert band["difference"] == label
        assert actual == counts
