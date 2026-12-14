# FoundryRuleCompiler

FoundryRuleCompiler compiles design rules into geometric checks for hierarchical GDSII and OASIS layouts. Each finding links a measured feature to its rule, instance path and, when available, the original PDF citation.

[Technical reference](docs/implementation.md) · [Spacing study](docs/experiment.md) · [Test suite](tests/) · [Attribution](NOTICE.txt)

## Quick start

Run from the project root on Linux or macOS with Python 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements-py312.txt '.[test]'
python -m examples.spacing --out run
```

Open `run/gds-119-200/report.html` to inspect the measured edges and source text. The example checks four layouts per format. Each format produces one finding. Use a new output directory for each run.

## Conditional spacing

A rule requires **120 nm of clearance** when the parallel run length (PRL) reaches **200 nm**. At a gap of 119 nm, increasing the PRL from 199 to 200 nm activates the rule. Increasing the gap to 120 nm satisfies it.

![Three pairs of facing edges. Only the middle pair violates the rule, with a 119 nm gap and 200 nm PRL.](docs/spacing.svg)

The [compiler](frc_core/rules.py) converts `PRL ≥ 200 nm` to `PRL > 199 nm` on a 1 nm grid. The [geometry engine](frc_core/backends/semantic_program.py) measures the common projection of facing edges after [hierarchy placement](foundry_rule_compiler/layout/flatten.py).

## Check a layout

```bash
FoundryRuleCompiler init --out project
FoundryRuleCompiler check --submission project/submission.json --out results
```

The sample contains one spacing violation, so the second command exits with code **1**. Open `results/report.html` or load `results/findings.lyrdb` in KLayout. To check another design, edit the layout path, top cell, layer map and rule file in `project/submission.json`.

## Verification

```bash
python -m pytest -q
FoundryRuleCompiler verify
python -m examples.study --out study
cmp docs/results.csv study/results.csv
```

| Check | Reference result |
| --- | --- |
| [Spacing boundaries](frc_core/verification.py) | 160 violations and 640 clear cases across eight transforms and two formats |
| [Spatial index](frc_core/index_check.py) | 164 identical findings with 187 indexed versus 131,072 exhaustive comparisons per format |
| [Rule changes](docs/experiment.md) | Eight of twelve edits change the verdict. Four fixed examples detect six of those eight. |

The examples run offline with synthetic layouts and a saved model response. [Source review](frc_core/review.py) checks citations and field agreement. The study measures rule behaviour on a bounded grid. It does not establish model accuracy or foundry signoff.
