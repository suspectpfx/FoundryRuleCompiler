# When do two spacing rules disagree?

A change from `PRL >= 200 nm` to `PRL > 200 nm` affects a single row of the gap–PRL grid. Other requirements can hide part or all of that difference. This experiment measures the change in the **aggregate verdict** for one pair of disjoint rectangles.

## Reproduce

From the [installed checkout](../README.md), run the following commands in fresh directories.

```bash
python -m examples.study --out study
cmp docs/results.csv study/results.csv
```

Each variant has an input JSON file, a comparison record and paired GDSII and OASIS layouts. The [reference CSV](results.csv) contains all 12 variants. Replaying an individual difference returns exit code 1.

```bash
frc-core compare-spacing --request study/strict_mid.json --out replay
```

Open `replay/band-01-X.gds` in KLayout. The 119 nm gap at 200 nm PRL violates the reference rule alone. In `replay/comparison.json`, `rule_indices` gives zero-based indices into the two input lists. A mismatch between predicted and measured verdicts stops the run with code 2.

## Method

The domain contains 125,000 integer pairs. Gap ranges from 1 to 250 nm and PRL from 1 to 500 nm. All ranges are inclusive. The reference requires 60 nm everywhere, 120 nm at PRL ≥ 200 nm and 150 nm at PRL > 350 nm.

1. Convert lengths to integral nanometres by rational arithmetic. Check the compiler's endpoints against the original comparisons.
2. Split the PRL axis at every activation point in either rule set. For integer PRL, a strict lower bound starts one nanometre above the endpoint.
3. Within a band the active sets are constant. A pair fails if its gap is below the largest active minimum. For maximum gap G and minimum M, exactly `min(G, max(0, M − 1))` gaps fail. Use zero for an empty active set.
4. The failing gaps in both sets are prefixes. Their difference is one interval or empty. Multiply its length by the band height to count missed or extra findings.
5. At the first PRL in each band, replay the greatest gap flagged by either side, or 1 nm when both prefixes are empty. Every nonempty difference contains that probe. Check all rule indices on both axes in both formats against KLayout's native projected spacing check.

With N rules there are at most N + 1 bands. The [implementation](../frc_core/spacing_diff.py) scans each rule list per band. Its arithmetic cost is quadratic in N and independent of grid area. The [control](../examples/study.py) evaluates the original inequalities at every point without using the compiler or partition.

## Results

| Change | Missed pairs | Extra pairs | Fixed examples detect it |
| --- | ---: | ---: | :---: |
| Make the middle trigger strict | 60 | 0 | Yes |
| Start the middle trigger 1 nm early | 0 | 60 | Yes |
| Raise the middle minimum by 1 nm | 0 | 151 | Yes |
| Lower the middle minimum by 1 nm | 151 | 0 | Yes |
| Drop the long-run rule | 4,500 | 0 | No |
| Apply the middle minimum everywhere | 0 | 11,940 | Yes |
| Raise the base minimum by 1 nm | 0 | 199 | No |
| Delay the middle trigger and raise its minimum | 60 | 150 | Yes |

All four controls preserved the grid verdict. They replace ≥ 200 with > 199, add a weaker overlapping rule, reorder the rules or add a trigger beyond 500 nm. The last control can differ outside the grid.

Direct enumeration agreed in all 1,500,000 variant–point comparisons. The 40 selected points produced 160 layout replays. Each replay checked both rule sets. The fixed baseline uses the four [quick-start cases](implementation.md) unchanged. They detect six of eight changed variants. They cover only the middle threshold.

The base rule explains why the strict edit misses 60 pairs. It still flags gaps 1–59 nm. Only gaps 60–119 nm at PRL 200 nm change. Four independent uniform draws with replacement detect this edit with probability `1 − (1 − 60/125000)^4`, about 0.19%. The CSV uses each variant's probe count for this analytical baseline.

## Scope and related work

The study uses hand-designed edits. The grid weights every dimension pair equally. Counts do not estimate failure rates on manufactured designs. Equal aggregate verdicts can conceal differences in rule identity or multiplicity. The argument excludes touching edges, notches, shielding, exceptions and multiple layers. Only the selected probes execute on layouts. The native check shares KLayout with the geometry engine.

[DRC-Coder](https://arxiv.org/abs/2412.05311) studies checker generation from design rules. [Rule2DRC](https://arxiv.org/abs/2605.15669) evaluates script synthesis by execution and generates tests to distinguish candidate scripts. This study compares explicit spacing fields on a finite domain. It uses no external benchmark layouts, model calls or foundry measurements.
