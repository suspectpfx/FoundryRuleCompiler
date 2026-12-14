"""Exact verdict differences for two sets of conditional minimum-spacing rules."""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .geometry_runtime import DERIVED_TARGETS, check_programs, digest
from .io import fresh_directory, read_json, resolve, sha256, write_json
from .rules import compile_rules

MAX_RULES = 32
MAX_EXTENT = 1_000_000


@dataclass(frozen=True)
class Step:
    """First positive integer PRL at which this minimum gap applies."""

    onset: int
    minimum: int


def _nm(field):
    # Independent of the compiler's Decimal scaling and strict-PRL lowering.
    value = Fraction(field["value"]) * {"nm": 1, "um": 1000}[field["unit"]]
    if value.denominator != 1:
        raise ValueError("Nonintegral spacing dimension")
    return int(value)


def _step(rule):
    onset = 1
    if rule["conditions"]:
        guard = rule["conditions"][0]
        onset = max(1, _nm(guard) + int(guard["operator"] == ">"))
    return Step(onset, _nm(rule["constraint"]))


def _load(value, base):
    doc = read_json(resolve(value, base)) if isinstance(value, str) else value
    if (
        not isinstance(doc, dict)
        or doc.get("schema") != "frc.core.rules.v1"
        or not isinstance(doc.get("rules"), list)
        or not 1 <= len(doc["rules"]) <= MAX_RULES
    ):
        raise ValueError("Expected 1 to 32 explicit spacing rules per side")
    plan = compile_rules(doc)
    if not plan["all_declared_requirements_compiled"]:
        raise ValueError(
            "Uncompiled spacing rules. Run FoundryRuleCompiler compile to identify the blocked rules"
        )
    steps = []
    for rule, program in zip(doc["rules"], plan["programs"], strict=True):
        if rule["quantity"] != "spacing" or len(rule["targets"]) != 1:
            raise ValueError("Only single-layer minimum spacing is supported")
        step = _step(rule)
        if step != Step(max(1, program["prl_gt_nm"] + 1), program["threshold"]):
            raise AssertionError("Compiled endpoints differ from the reviewed fields")
        steps.append(step)
    return digest(doc), steps, plan["programs"]


def partition(reference: list[Step], candidate: list[Step], max_gap: int, max_prl: int):
    """Partition [1,max_prl] where either effective spacing minimum can change."""
    cuts = {1, max_prl + 1}
    cuts.update(s.onset for s in reference + candidate if 1 < s.onset <= max_prl)
    ordered = sorted(cuts)
    bands = []
    totals = dict(both_flag=0, missed=0, extra=0, both_clear=0)
    for start, stop in zip(ordered, ordered[1:]):
        # A deck flags a pair if any active rule flags it. Its failing gaps form
        # a prefix of the positive integers, even when several rules overlap.
        limits = [
            max((s.minimum for s in steps if s.onset <= start), default=0)
            for steps in (reference, candidate)
        ]
        a, b = (min(max_gap, max(0, n - 1)) for n in limits)
        low, high = sorted((a, b))
        height = stop - start
        totals["both_flag"] += low * height
        totals["both_clear"] += (max_gap - high) * height
        kind = "missed" if a > b else "extra" if b > a else "agree"
        if kind != "agree":
            totals[kind] += (high - low) * height
        bands.append(
            {
                "prl_nm": [start, stop - 1],
                "minimum_nm": dict(reference=limits[0], candidate=limits[1]),
                "difference": kind,
                "differing_gaps_nm": [low + 1, high] if low != high else None,
            }
        )
    if sum(totals.values()) != max_gap * max_prl:
        raise AssertionError("Incomplete partition")
    return bands, totals


def _draw(path, gap, prl, axis):
    import klayout.db as k

    ly = k.Layout()
    ly.dbu = 0.001
    top, pair = ly.create_cell("TOP"), ly.create_cell("PAIR")
    shapes = pair.shapes(ly.layer(1, 0))
    shapes.insert(k.Box(0, 0, 40, prl + 10))
    shapes.insert(k.Box(40 + gap, 10, 80 + gap, prl + 20))
    rotation = k.Trans.R0 if axis == "X" else k.Trans.R90
    top.insert(k.CellInstArray(pair.cell_index(), k.Trans(rotation, -50, 70)))
    options = k.SaveLayoutOptions()
    options.set_format_from_filename(str(path))
    options.gds2_write_timestamps = False
    ly.write(str(path), options)


def _native_hits(path, sides):
    """Read the hierarchy independently and use KLayout's projected spacing check."""
    import klayout.db as k

    layout = k.Layout()
    layout.read(str(path))
    layer = layout.find_layer(1, 0)
    if layout.dbu != 0.001 or layer is None or layout.top_cell().name != "TOP":
        raise AssertionError(f"{path.name}: unexpected layout identity")
    material = k.Region(layout.top_cell().begin_shapes_rec(layer))
    if material.merged().size() != 2:
        raise AssertionError(f"{path.name}: expected two separate components")
    results = {}
    for name, (_, steps, _) in sides.items():
        indices = []
        for i, step in enumerate(steps):
            # Values above the largest possible probe coordinate are equivalent
            # on this grid. Keep the native distance arguments in range.
            pairs = material.isolated_check(
                min(MAX_EXTENT + 1, step.minimum),
                True,
                k.Region.Projection,
                90,
                min(MAX_EXTENT + 1, step.onset),
                None,
                False,
            )
            if pairs.size() > 1:
                raise AssertionError(f"{path.name}: multiple native edge pairs")
            if pairs.size():
                indices.append(i)
        results[name] = indices
    return results


def _measure(path, target, side, gap, prl, axis):
    _, steps, programs = side
    result = check_programs(path, "TOP", {target: [1, 0]}, programs)
    if result["programs_completed"] != len(programs):
        raise RuntimeError(f"Incomplete replay on {path.name}")
    hits = []
    for index, (step, run) in enumerate(zip(steps, result["executions"], strict=True)):
        expected = prl >= step.onset and gap < step.minimum
        rows = run["results"]
        if len(rows) != int(expected) or run["candidate_violation_count"] != len(rows):
            raise AssertionError(f"{path.name}: unexpected verdict for rule {index}")
        if expected:
            row = rows[0]
            obs = row["measurement"]
            measured = row["axis"], int(obs["normal_spacing_nm"]), int(obs["signed_prl_nm"])
            if measured != (axis, gap, prl):
                raise AssertionError(f"{path.name}: unexpected measurement {measured}")
            hits.append(index)
    return hits


def compare_spacing(request: dict, base: Path, output: Path) -> dict:
    """Compare aggregate verdicts. Replay one point per band on both axes and formats."""
    keys = {"reference", "candidate", "max_gap_nm", "max_prl_nm"}
    if not isinstance(request, dict) or set(request) != keys:
        raise ValueError("Expected reference, candidate, max_gap_nm and max_prl_nm")
    g, p = request["max_gap_nm"], request["max_prl_nm"]
    if any(type(x) is not int or not 1 <= x <= MAX_EXTENT for x in (g, p)):
        raise ValueError("Bounds must be positive integers up to 1000000 nm")
    sides = {name: _load(request[name], base) for name in ("reference", "candidate")}
    targets = {prog["targets"][0] for _, _, programs in sides.values() for prog in programs}
    if len(targets) != 1 or targets & DERIVED_TARGETS:
        raise ValueError("Both decks must use the same single physical layer")
    target = targets.pop()
    bands, totals = partition(sides["reference"][1], sides["candidate"][1], g, p)
    out = fresh_directory(output)
    for index, band in enumerate(bands):
        prl = band["prl_nm"][0]
        # Probe the last gap flagged by either side, or 1 nm for an empty prefix.
        gap = min(g, max(1, max(band["minimum_nm"].values()) - 1))
        layouts = {}
        for axis in "XY":
            for fmt in ("gds", "oas"):
                path = out / f"band-{index:02d}-{axis}.{fmt}"
                _draw(path, gap, prl, axis)
                hits = {
                    name: _measure(path, target, side, gap, prl, axis)
                    for name, side in sides.items()
                }
                if hits != _native_hits(path, sides):
                    raise AssertionError(f"{path.name}: KLayout projected spacing disagrees")
                a, b = bool(hits["reference"]), bool(hits["candidate"])
                kind = "agree" if a == b else "missed" if a else "extra"
                if kind != band["difference"]:
                    raise AssertionError(f"{path.name}: replay disagrees with partition")
                layouts[path.name] = dict(sha256=sha256(path), rule_indices=hits)
        band["probe"] = dict(gap_nm=gap, prl_nm=prl, layouts=layouts)
    different = totals["missed"] + totals["extra"]
    summary = {
        "schema": "frc.spacing_difference.v1",
        "status": "completed_with_findings" if different else "completed",
        "same_verdict_on_grid": different == 0,
        "target": target,
        "layer_mapping": {target: [1, 0]},
        "top_cell": "TOP",
        "rules_sha256": {name: side[0] for name, side in sides.items()},
        "domain": {"gap_nm": [1, g], "prl_nm": [1, p], "pairs": g * p},
        "counts": totals,
        "bands": bands,
        "native_projection_matched": True,
        "layouts_replayed": 4 * len(bands),
        "process_qualified": False,
        "whole_design_signoff": False,
    }
    write_json(out / "comparison.json", summary)
    return summary
