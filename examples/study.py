"""Compare spacing edits by exact partition, direct enumeration and physical replay."""

import argparse
import csv
from pathlib import Path

from frc_core.io import fresh_directory, write_json
from frc_core.spacing_diff import compare_spacing

# Each triple is (minimum gap, PRL operator, PRL threshold), in nm.
BASE = (60, None, 0)
MID = (120, ">=", 200)
LONG = (150, ">", 350)
REFERENCE = (BASE, MID, LONG)
MAX_GAP, MAX_PRL = 250, 500
FIXED = ((119, 199), (119, 200), (120, 200), (121, 201))
VARIANTS = {
    "strict_mid": (BASE, (120, ">", 200), LONG),
    "early_mid": (BASE, (120, ">=", 199), LONG),
    "raise_mid": (BASE, (121, ">=", 200), LONG),
    "lower_mid": (BASE, (119, ">=", 200), LONG),
    "omit_long": (BASE, MID),
    "unconditional_mid": (BASE, (120, None, 0), LONG),
    "raise_base": ((61, None, 0), MID, LONG),
    "mixed": (BASE, (121, ">", 200), LONG),
    "same_endpoint": (BASE, (120, ">", 199), LONG),
    "shadowed": (*REFERENCE, (100, ">=", 240)),
    "reordered": (LONG, MID, BASE),
    "outside_domain": (*REFERENCE, (170, ">=", 501)),
}


def deck(clauses):
    rules = []
    for i, (gap, op, prl) in enumerate(clauses):
        conditions = [dict(quantity="PRL", operator=op, value=str(prl), unit="nm")] if op else []
        text = f"Spacing >= {gap} nm" + (f" when PRL {op} {prl} nm" if op else "")
        rules.append(
            dict(
                rule_id=f"DEMO.S.{i}",
                occurrence_id="study",
                quantity="spacing",
                targets=["FILM"],
                constraint=dict(operator=">=", value=str(gap), unit="nm"),
                conditions=conditions,
                exceptions=[],
                unknown=[],
                source=dict(kind="synthetic", text=text),
            )
        )
    return {"schema": "frc.core.rules.v1", "rules": rules}


def verdict(clauses, gap, prl):
    # Evaluate each original comparator directly. No compiler or breakpoint logic.
    for minimum, op, endpoint in clauses:
        if gap < minimum and (op is None or (prl >= endpoint if op == ">=" else prl > endpoint)):
            return True
    return False


def enumerate_grid(clauses):
    counts = [0, 0, 0, 0]
    for prl in range(1, MAX_PRL + 1):
        for gap in range(1, MAX_GAP + 1):
            index = 2 * verdict(REFERENCE, gap, prl) + verdict(clauses, gap, prl)
            counts[index] += 1
    return dict(zip(("both_clear", "extra", "missed", "both_flag"), counts, strict=True))


def run(output):
    root = fresh_directory(output)
    rows = []
    for name, clauses in VARIANTS.items():
        request = dict(
            reference=deck(REFERENCE),
            candidate=deck(clauses),
            max_gap_nm=MAX_GAP,
            max_prl_nm=MAX_PRL,
        )
        write_json(root / f"{name}.json", request)
        result = compare_spacing(request, root, root / name)
        counts = enumerate_grid(clauses)
        if counts != result["counts"]:
            raise AssertionError(f"{name}: enumeration disagrees with partition")
        fixed = any(verdict(REFERENCE, *point) != verdict(clauses, *point) for point in FIXED)
        differing = counts["missed"] + counts["extra"]
        probes = len(result["bands"])
        # Uniform draws with replacement. An orientation or format replay of the
        # same point does not supply an independent sample of gap and PRL.
        random_hit = 1 - (1 - differing / (MAX_GAP * MAX_PRL)) ** probes
        rows.append(
            dict(
                variant=name,
                missed=counts["missed"],
                extra=counts["extra"],
                fixed_detected=int(fixed),
                probes=probes,
                uniform_hit_probability=f"{random_hit:.8f}",
                layouts=result["layouts_replayed"],
            )
        )
    with (root / "results.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New experiment directory")
    args = parser.parse_args()
    run(args.out)
    print((args.out / "results.csv").read_text(encoding="utf8"), end="")
