"""The PRL endpoint applies to the interval selected by the declared scope."""

from pathlib import Path

import klayout.db as k
import pytest

from frc_core.geometry_runtime import check_programs, default_scope

FULL = "measure_full_facing_projection_before_mask"
LOCAL = "remeasure_each_surviving_fragment_after_mask"


def layout(path: Path, axis: str, ranges: list[tuple[int, int]], *, both: bool = True):
    ly = k.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("TOP")
    transform = k.Trans(k.Trans.R0 if axis == "X" else k.Trans.M45)
    for box in (k.Box(0, 0, 80, 300), k.Box(199, 100, 279, 400)):
        top.shapes(ly.layer(1, 0)).insert(box.transformed(transform))
    for lo, hi in ranges:
        box = k.Box(70, lo, 210 if both else 90, hi)
        top.shapes(ly.layer(2, 0)).insert(box.transformed(transform))
    ly.write(str(path))


def measure(path, axis, policy, threshold, *, either=False):
    op = "regional_min_spacing"
    scope = default_scope(op)
    scope["predecessor"]["local_PRL_context"] = policy
    if either:
        scope["regional_membership"] = "either_measuring_edge_inside_ZONE"
    program = dict(
        backend="frc_local_region_geometry_v3",
        operation=op,
        rule_id="REGION.S",
        occurrence_id="region",
        target="FILM",
        scope=scope,
        threshold_nm=120,
        condition_endpoint_nm=threshold,
        axes=[axis],
    )
    result = check_programs(path, "TOP", {"FILM": [1, 0], "ZONE": [2, 0]}, [program])
    assert result["programs_completed"] == 1, result["executions"]
    return result["executions"][0]["results"]


@pytest.mark.parametrize("fmt", ["gds", "oas"])
@pytest.mark.parametrize("axis", ["X", "Y"])
@pytest.mark.parametrize(
    "policy,endpoint,observed",
    [(FULL, 200, 200), (LOCAL, 200, None), (LOCAL, 80, 80), (LOCAL, 81, None), (FULL, 201, None)],
)
def test_clipped_prl(tmp_path, fmt, axis, policy, endpoint, observed):
    path = tmp_path / ("zone." + fmt)
    layout(path, axis, [(100, 180)])
    rows = measure(path, axis, policy, endpoint)
    assert len(rows) == int(observed is not None)
    if rows:
        m = rows[0]["measurement"]
        assert m["original_prl_nm"] == 200 and m["context_prl_nm"] == observed
        assert m["selected_fragment_nm"] == [100, 180]
        assert m["normal_spacing_nm"] == 119
        assert m["mask_context_contract"] == policy


def test_disjoint_fragments_are_not_summed(tmp_path):
    path = tmp_path / "split.gds"
    layout(path, "X", [(100, 180), (210, 300)])
    assert not measure(path, "X", LOCAL, 100)
    rows = measure(path, "X", LOCAL, 90)
    assert [r["measurement"]["selected_fragment_nm"] for r in rows] == [[210, 300]]
    assert len(measure(path, "X", FULL, 200)) == 2


def test_zone_membership_is_explicit(tmp_path):
    path = tmp_path / "one-edge.oas"
    layout(path, "Y", [(100, 180)], both=False)
    assert not measure(path, "Y", LOCAL, 80)
    assert len(measure(path, "Y", LOCAL, 80, either=True)) == 1


@pytest.mark.parametrize("axis", ["X", "Y"])
@pytest.mark.parametrize("threshold,endpoint,count", [(118, 80, 2), (119, 80, 0), (118, 79, 0)])
def test_masked_maximum_reports_only_surviving_edges(tmp_path, axis, threshold, endpoint, count):
    path = tmp_path / "masked.gds"
    layout(path, axis, [(140, 200)], both=False)
    op = "conditional_masked_max_spacing"
    program = dict(
        backend="frc_conditional_masked_max_spacing_v1",
        operation=op,
        rule_id="REGION.MAX",
        occurrence_id="outside",
        target="FILM",
        scope=default_scope(op),
        threshold_nm=threshold,
        condition_endpoint_nm=endpoint,
        axes=[axis],
    )
    result = check_programs(path, "TOP", {"FILM": [1, 0], "MASK": [2, 0]}, [program])
    assert result["programs_completed"] == 1
    rows = result["executions"][0]["results"]
    assert len(rows) == count
    if count:
        assert sorted(r["measurement"]["remaining_fragment_nm"] for r in rows) == [
            [100, 140],
            [200, 300],
        ]
        for row in rows:
            lo, hi = row["measurement"]["remaining_fragment_nm"]
            tangent = int(axis == "X")
            for edge in row["surviving_edge_pair_nm"]:
                assert sorted(p[tangent] for p in edge) == [lo, hi]
