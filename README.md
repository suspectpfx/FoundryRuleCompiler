# FoundryRuleCompiler

FoundryRuleCompiler turns reviewed design rules into geometry checks for hierarchical GDSII and OASIS layouts. It checks model proposals against PDF quotations, compiles thresholds on a 1 nm grid and reports measured edges with their source page and instance path.

## A one-nanometre boundary

Two facing edges require a **120 nm gap** once their parallel run length (PRL) reaches **200 nm**. Changing ≥ to > misses every gap from 1 to 119 nm at exactly 200 nm PRL.

![A 119 nm gap is inactive at 199 nm PRL and violates the rule at 200 nm. A 120 nm gap meets the minimum.](docs/spacing.svg)

## Run locally

Use Python 3.12 from the repository root. Both examples run offline after installation.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements-py312.txt '.[test]'
python -m examples.spacing --out run
```

Expect **0, 1, 0, 0** findings per format and exit code 0. Open `run/gds-119-200/report.html` to inspect the flagged edges and PDF evidence. Use a fresh output directory for each run.

## Compare rule changes

```bash
python -m examples.study --out study
cmp docs/results.csv study/results.csv
```

The [experiment](docs/experiment.md) compares 12 edits to three overlapping spacing rules. The compiler partitions the gap–PRL grid, counts missed and extra findings, and generates layouts that reproduce each difference. Direct enumeration checks 1.5 million verdict pairs. KLayout's native spacing check tests 160 generated layouts.

## Inspect the implementation

- [Source review](frc_core/review.py) matches quoted text and independently reviewed fields.
- [Compilation](frc_core/rules.py) converts integer PRL ≥ 200 to PRL > 199.
- [Geometry](frc_core/backends/semantic_program.py) measures placed edges using a bounding-box index.
- [Rule comparison](frc_core/spacing_diff.py) identifies the dimensions where two rule sets disagree.

```bash
python -m pytest -q
frc-core verify
```

The [boundary sweep](frc_core/verification.py) checks 800 cases. On a separate [256-rectangle layout](frc_core/index_check.py), indexing reduces candidate comparisons from 131,072 to 187 per format. Three calculations agree on all 164 findings.

[Technical reference](docs/implementation.md) · [Experiment data](docs/results.csv) · [Tests](tests/) · [Attribution](NOTICE.txt)

This research edition uses synthetic data and a fixed model response. Live extraction accuracy and foundry signoff remain unverified.
