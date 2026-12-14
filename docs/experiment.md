# FoundryRuleCompiler

[Overview](../README.md) · [Technical reference](implementation.md) · [Reference data](results.csv)

## Sensitivity of spacing checks to rule changes

Changing a parallel run length (PRL) threshold from `≥ 200 nm` to `> 200 nm` affects only pairs at exactly 200 nm PRL. The number of missed violations depends on the other rules in force.

With a 120 nm spacing requirement alone, the change misses 119 positive integer gaps. A second rule requiring 60 nm at every PRL still flags gaps of 1–59 nm. The same edit now misses **60 pairs**, all at gaps of 60–119 nm. The study measures this interaction for twelve edits to a three-rule reference.

## Reproduction

Run from the project root after installation. The comparison succeeds silently when the generated CSV matches the reference.

```bash
python -m examples.study --out study
cmp docs/results.csv study/results.csv
```

Each variant produces a request, a comparison record and paired GDSII and OASIS layouts. The following command isolates the strict PRL comparison. Exit code 1 indicates a difference between the rule sets.

```bash
FoundryRuleCompiler compare-spacing --request study/strict_mid.json --out replay
```

Open `replay/band-01-X.gds` in KLayout. The 119 nm gap at 200 nm PRL violates the reference rule alone. In `replay/comparison.json`, `rule_indices` gives zero-based indices into the two input lists. A mismatch between predicted and measured verdicts stops the run with code 2.

## Method

The test domain consists of two disjoint rectangles on one layer. Integer gaps of 1–250 nm and PRLs of 1–500 nm define 125,000 dimension pairs. A pair fails if any active rule flags it.

| Reference rule | Activation | Minimum gap |
| --- | --- | ---: |
| Base | All pairs | 60 nm |
| Intermediate | PRL ≥ 200 nm | 120 nm |
| Long run | PRL > 350 nm | 150 nm |

### Exact comparison

1. Convert lengths to integral nanometres by rational arithmetic. Check the compiler's endpoints against the original comparisons.
2. Split the PRL axis at every activation point in either rule set. For integer PRL, a strict lower bound starts one nanometre above the endpoint.
3. Within a band the active sets are constant. A pair fails if its gap is below the largest active minimum. For maximum gap G and minimum M, exactly `min(G, max(0, M − 1))` gaps fail. Use zero for an empty active set.
4. The failing gaps in both sets are prefixes. Their difference is one interval or empty. Multiply its length by the band height to count missed or extra findings.
5. At the first PRL in each band, replay the greatest gap flagged by either side, or 1 nm when both prefixes are empty. Every nonempty difference contains that probe. Check all rule indices on both axes in both formats against KLayout's native projected spacing check.

With N rules there are at most N + 1 bands. The [implementation](../frc_core/spacing_diff.py) scans each rule list per band. Its arithmetic cost is quadratic in N and independent of grid area. The [control](../examples/study.py) evaluates the original inequalities at every point without using the compiler or partition.

## Results

Direct enumeration matched the partition counts for all 12 edits across 1,500,000 dimension pairs. Forty selected points produced 160 layout replays across two axes and two formats. Both rule sets agreed with KLayout on each replay.

The four [fixed examples](implementation.md) detected six of the eight edits that changed the verdict. They missed changes to the base and long-run rules because all four examples lie near the intermediate threshold.

| Edit | Missed pairs | Extra pairs | Fixed cases detected change |
| --- | ---: | ---: | :---: |
| Change ≥ 200 to > 200 nm | 60 | 0 | Yes |
| Lower the PRL threshold to 199 nm | 0 | 60 | Yes |
| Raise the intermediate minimum to 121 nm | 0 | 151 | Yes |
| Lower the intermediate minimum to 119 nm | 151 | 0 | Yes |
| Remove the long-run rule | 4,500 | 0 | No |
| Apply the 120 nm minimum at all PRLs | 0 | 11,940 | Yes |
| Raise the base minimum to 61 nm | 0 | 199 | No |
| Require 121 nm at PRL > 200 nm | 60 | 150 | Yes |

Four controls preserved every verdict on the grid. They used an equivalent endpoint (> 199 nm), added a weaker overlapping rule, reordered the rules or added a condition beyond 500 nm. The last control can produce different results outside the grid.

### Sampling baseline

For D differing pairs among N grid points, the probability that k independent uniform draws with replacement detect a difference is `1 − (1 − D/N)^k`. With 60 differing pairs, four draws give a detection probability of **0.19%**. The CSV reports this probability for each variant using its own probe count. Repeating a point in another orientation or format adds no independent sample.

## Scope and related work

The grid assigns equal weight to each dimension pair. Counts apply to these controlled edits and cannot predict manufacturing failure rates. Two rule sets can flag the same pair for different reasons. The comparison excludes touching edges, notches, shielding, exceptions and multiple layers. Only the selected probes run on physical layouts. The native check and geometry engine both use KLayout.

[DRC-Coder](https://arxiv.org/abs/2412.05311) studies checker generation from design rules. [Rule2DRC](https://arxiv.org/abs/2605.15669) evaluates script synthesis by execution and generates tests to distinguish candidate scripts. This study compares explicit spacing fields on a finite domain. It uses no external benchmark layouts, model calls or foundry measurements.
