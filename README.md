# FoundryRuleCompiler

Compile design rules into geometric checks for hierarchical GDSII and OASIS layouts. Each finding links the rule to its source, measured geometry and instance path.

## Quick start

Use Python 3.12 from the repository root. The examples run offline after installation.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements-py312.txt '.[test]'
frc-core init --out project
frc-core check --submission project/submission.json --out results
```

Open `results/report.html`. The sample produces **one finding** and exits with code **1**. The measured gap is 119 nm. At a parallel run length of 200 nm, the rule requires 120 nm.

## Verification

```bash
python -m pytest -q
frc-core verify
frc-core selftest --out selftest
```

The spacing sweep checks 800 combinations of dimensions, endpoint operators, placement transforms and file formats. The self-test covers enclosed voids and invalid inputs.

## Code

| Component | Entry point |
| --- | --- |
| Source review | [PDF extraction](frc_core/pdf_source.py) · [Citation validation](frc_core/provider.py) |
| Compilation | [Rule fields](frc_core/rules.py) · [Execution plan](frc_core/geometry_runtime.py) |
| Geometry | [Hierarchy](foundry_rule_compiler/layout/flatten.py) · [Measurements](frc_core/backends/semantic_program.py) · [Void reference](frc_core/backends/void_reference.py) |
| Electrical checks | [Antenna](frc_core/antenna.py) · [Devices and voltages](frc_core/electrical.py) |
| End-to-end examples | [Spacing](examples/spacing.py) · [Inverter](examples/inverter.py) |

[Technical reference](docs/implementation.md) · [Attribution and scope](NOTICE.txt)

This research edition uses synthetic layers, rules and circuits. Production signoff is outside its scope.
