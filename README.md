# FoundryRuleCompiler

FoundryRuleCompiler checks reviewed design rules against hierarchical GDSII and OASIS layouts. It compares model proposals with quoted PDF text and independently supplied rule fields. The compiler converts those fields to integer geometry tests and reports the measured edges, source page and instance path.

## A one-nanometre boundary

Two facing edges require a **120 nm gap** when their parallel run length (PRL) reaches **200 nm**. The same 119 nm gap produces different results on either side of that boundary.

![Three measured cases. A 119 nm gap is inactive at 199 nm PRL and violates the rule at 200 nm. A 120 nm gap meets the minimum.](docs/spacing.svg)

## Run the example

Use Python 3.12 from the repository root. After installation, the example runs offline with a synthetic PDF and a fixed response.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements-py312.txt '.[test]'
python -m examples.spacing --out run
```

Expect **0, 1, 0, 0** findings in each format and exit code **0**. Open `run/gds-119-200/report.html` to inspect the flagged pair. Each run needs a fresh output directory.

## Read the code

1. [Reconcile source evidence](frc_core/review.py) with reviewed rules. Missing conditions and conflicting fields block compilation.
2. [Compile thresholds](frc_core/rules.py) on a 1 nm grid. Integer PRL ≥ 200 becomes PRL > 199.
3. [Place the hierarchy](foundry_rule_compiler/layout/flatten.py) and [measure facing edges](frc_core/backends/semantic_program.py) using a bounding-box index.

## Verify

```bash
python -m pytest -q
frc-core verify
```

The [boundary sweep](frc_core/verification.py) checks 800 combinations. On a separate [256-rectangle layout](frc_core/index_check.py), the index reduces candidate comparisons from 131,072 to 187 per format. Indexed search, exhaustive search and independent coordinate arithmetic agree on all 164 findings.

[Technical reference](docs/implementation.md) · [Tests](tests/) · [Attribution](NOTICE.txt)

This research edition uses synthetic data. It does not establish live extraction accuracy or production signoff.
