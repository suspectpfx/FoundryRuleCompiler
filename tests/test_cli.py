import json
import subprocess
import sys

import pytest

from frc_core.cli import check, demo, dispatch
from frc_core.io import loads, read_json
from frc_core.reports import measurement_rows


@pytest.mark.parametrize("raw", ['{"a":1,"a":2}', '{"a":NaN}', '{"a":1e999}', "[]"])
def test_strict_json(raw):
    with pytest.raises(ValueError):
        loads(raw)


def test_unknown_action():
    with pytest.raises(ValueError):
        dispatch({"action": "approve_everything"})


def test_unknown_result_state_rejected():
    with pytest.raises(ValueError):
        measurement_rows(
            {
                "executions": [
                    {"state": "completed_research_geometry", "results": [{"state": "failed"}]}
                ]
            }
        )


def test_real_demo_and_markers(tmp_path):
    answer = demo(tmp_path / "demo")
    result = read_json(tmp_path / "demo/findings/result.json")
    assert answer["findings"] == 2 and result["programs_completed"] == 1
    assert result["executions"][0]["independent_void_comparison"]["individual_voids_compared"] == 2
    assert (tmp_path / "demo/findings/findings.lyrdb").is_file()
    assert not result["whole_design_signoff"]
    s = read_json(tmp_path / "demo/submission.json")
    s["top_cell"] = "WRONG"
    with pytest.raises(Exception):
        check(s, tmp_path / "demo", tmp_path / "wrong-top")


def test_whole_submission_blocked_not_partial(tmp_path):
    demo(tmp_path / "demo")
    s = read_json(tmp_path / "demo/submission.json")
    d = read_json(tmp_path / "demo/rules.json")
    d["programs"][0]["operation"] = "unimplemented"
    s.pop("rules_path")
    s["rules"] = d
    result = check(s, tmp_path / "demo", tmp_path / "blocked")
    assert result["status"] == "blocked" and not result["actual_geometry_recomputed"]


def test_cli_reject_exit_code(tmp_path):
    p = subprocess.run(
        [sys.executable, "-m", "frc_core", "agent"],
        input='{"action":"nonexistent"}',
        text=True,
        capture_output=True,
    )
    assert p.returncode == 2 and json.loads(p.stdout)["status"] == "blocked"


def test_output_no_overwrite(tmp_path):
    demo(tmp_path / "demo")
    with pytest.raises(ValueError):
        demo(tmp_path / "demo")
