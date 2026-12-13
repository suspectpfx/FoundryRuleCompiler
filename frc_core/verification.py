"""Check placed spacing against an independent rectangular reference."""

from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

import klayout.db as k

from .geometry_runtime import check_programs
from .index_check import compare_index
from .rules import compile_rules


def make_plan(operator):
    rule = dict(
        rule_id="CHECK.GAP",
        occurrence_id="separate-control",
        quantity="spacing",
        targets=["PLATE"],
        constraint=dict(operator=">=", value="73", unit="nm"),
        conditions=[dict(quantity="PRL", operator=operator, value="137", unit="nm")],
        exceptions=[],
        unknown=[],
        source=dict(kind="synthetic", text=f"Gap >= 73 nm when PRL {operator} 137 nm."),
    )
    doc = {"schema": "frc.core.rules.v1", "rules": [rule]}
    plan = compile_rules(doc)
    if not plan["all_declared_requirements_compiled"]:
        raise RuntimeError(plan["coverage"])
    return plan["programs"]


def verify():
    operations = {op: make_plan(op) for op in [">=", ">"]}
    rotations = (
        k.Trans.R0,
        k.Trans.R90,
        k.Trans.R180,
        k.Trans.R270,
        k.Trans.M0,
        k.Trans.M45,
        k.Trans.M90,
        k.Trans.M135,
    )
    total = hits = 0
    with TemporaryDirectory() as folder:
        for i, gap, prl in product(range(8), range(71, 76), range(135, 140)):
            layout = k.Layout()
            layout.dbu = 0.001
            top = layout.create_cell("MAIN")
            leaf = layout.create_cell("UNIT")
            plates = leaf.shapes(layout.layer(7, 1))
            plates.insert(k.Box(0, 0, 91, 250))
            plates.insert(k.Box(91 + gap, 250 - prl, 158 + gap, 550 - prl))
            top.insert(k.CellInstArray(leaf.cell_index(), k.Trans(rotations[i], -567, 321)))
            for fmt in ("gds", "oas"):
                path = (Path(folder) / ("probe." + fmt)).resolve()
                layout.write(str(path))
                for op, programs in operations.items():
                    result = check_programs(path, "MAIN", {"PLATE": [7, 1]}, programs)
                    expected = int(gap < 73 and (prl >= 137 if op == ">=" else prl > 137))
                    if (
                        result["programs_completed"] != 1
                        or result["candidate_violation_count"] != expected
                    ):
                        raise AssertionError(
                            f"transform={i}, gap={gap}, PRL={prl}, format={fmt}, op={op}: "
                            f"expected {expected}, got {result['candidate_violation_count']} "
                            f"({result['status']})"
                        )
                    if expected:
                        row = result["executions"][0]["results"][0]
                        obs = row["measurement"]
                        found = (
                            row["axis"],
                            int(obs["normal_spacing_nm"]),
                            int(obs["signed_prl_nm"]),
                        )
                        if found != ("XY"[i % 2], gap, prl):
                            raise AssertionError((i, gap, prl, fmt, op, found))
                    total += 1
                    hits += expected
    return {
        "schema": "frc.spacing_verification.v1",
        "passed": True,
        "cases": total,
        "expected_findings": hits,
        "expected_clear": total - hits,
        "formats": ["GDSII", "OASIS"],
        "transforms": len(rotations),
        "operators": list(operations),
        "index_check": compare_index(operations[">="][0]),
        "process_qualified": False,
        "whole_design_signoff": False,
    }
