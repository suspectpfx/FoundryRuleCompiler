# FoundryRuleCompiler Core

**AI-assisted design rule review and geometric verification** · Python 3.12 · GDSII and OASIS · [中文使用说明](docs/guide-zh.md)

A spacing rule can mention two distances. One tells you **when** the rule applies. The other tells you **what** to measure. This toolkit keeps those decisions separate, from the source quotation to the pair of edges marked in a layout.

An optional language model proposes an interpretation of a manual page. A reviewer supplies explicit rule fields. Python checks those fields, converts units and builds a measurement plan. KLayout and an independent integer-grid calculation provide geometric evidence for selected checks.

**Start with [the rule compiler](frc_core/rules.py) and [the geometry executor](frc_core/backends/semantic_program.py).** The [end-to-end example](examples/spacing.py) follows one rule through both.

## Reproduce a boundary case

Use Python 3.12 and run these commands from the repository root. Installation downloads the dependencies. All examples and tests then run locally without a model account, PDK or external data.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements-py312.txt '.[test]'
python -m examples.spacing
python -m pytest -q
```

The example generates a one-page PDF and checks a hand-written model response against the extracted page. It uses a separate reviewed rule fixture to measure four layouts in both formats. **No model is called during this replay.**

The synthetic rule requires a gap of at least 120 nm when parallel run length (PRL) reaches 200 nm. PRL is the shared projection of the facing edges.

| Gap (nm) | PRL (nm) | Findings per format | Reason |
| ---: | ---: | ---: | --- |
| 119 | 199 | 0 | The condition is inactive. |
| 119 | 200 | 1 | The condition is active and the gap is too small. |
| 120 | 200 | 0 | The gap is exactly at the minimum. |
| 121 | 201 | 0 | Both limits are exceeded. |

To inspect the failing pair, run `python -m examples.spacing --out runs/spacing` and open `runs/spacing/gds-119-200/report.html`. The corresponding `result.json` includes the edge coordinates, source page and instance paths. Use a new output directory on each run.

## Two more experiments

```bash
frc-core demo --out runs/voids
frc-core selftest --out runs/selftest
python -m examples.inverter --out runs/inverter
python -m examples.inverter --disconnect --out runs/open-tap
```

- **Individual voids.** Two enclosed 200 × 500 nm spaces each fall below the synthetic minimum of 200,000 nm². Summing the areas would hide both findings. The [independent oracle](frc_core/backends/void_reference.py) checks the area, verdict and bounding box of each void. Open `runs/voids/findings/report.html`.
- **Physical connectivity.** The first inverter has two matching devices. The last command breaks a substrate contact while preserving its label. It reports a body-terminal mismatch and an isolated tap, then deliberately exits with code 1.

## Implementation map

| Question | Implementation | Evidence |
| --- | --- | --- |
| Does the proposal quote the supplied page? | [PDF preparation](frc_core/pdf_source.py) · [response validation](frc_core/provider.py) | [Offline provider tests](tests/test_provider.py) |
| Can the entire declared rule set run? | [Compilation](frc_core/rules.py) · [program validation](frc_core/geometry_runtime.py) | [Rules and endpoints](tests/test_rules.py) |
| Which placed objects fail? | [Hierarchy](foundry_rule_compiler/layout/flatten.py) · [measurement kernels](frc_core/backends/) · [reports](frc_core/reports.py) | [Rotation, reflection and negative controls](tests/test_public_workflows.py) |
| Which conductors reach a gate at this etch stage? | [Antenna checks](frc_core/antenna.py) | [Native marker comparison](tests/test_antenna.py) |
| Do devices, taps and voltages agree? | [Assembly](frc_core/adapters/) · [electrical comparisons](frc_core/electrical.py) | [Device and scenario tests](tests/test_electrical.py) |

The [technical guide](docs/implementation.md) covers the 22 geometry operations, custom submissions, the model interface, packaging and limitations.

## Scope and provenance

`@suspectpfx` independently developed the original FoundryRuleCompiler Core modules. This public edition, `0.5.0+synthetic.1`, uses invented rule profiles, layer assignments and circuit fixtures. Release preparation used Codex for sanitisation, formatting, validation fixes, the teaching adapter, example runners, documentation and additional regression tests. The commits record preparation of this edition. Earlier development history is outside this repository.

All examples are synthetic. The test suite checks software behaviour and geometry. Live model accuracy, foundry equivalence and production signoff remain unassessed. See [NOTICE.txt](NOTICE.txt) for rights and scope.
