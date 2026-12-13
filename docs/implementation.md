# From a source page to a layout marker

[Quick start](../README.md) · [Chinese guide](guide-zh.md)

## Follow a rule through the system

1. **Select evidence.** `prepare_pdf` renders up to 32 physical pages per batch and records SHA-256 digests for the PDF, page images and extracted text. A printed page number may differ from the physical page index.
2. **Check a proposal.** `provider._ground` validates the answer schema and looks up quotations on the specified pages. Image labels remain visual proposals. A literal match establishes where a phrase appears. A human still has to check its meaning, omitted conditions and exceptions.
3. **Declare the rule.** In [the spacing replay](../examples/spacing.py) a synthetic response and a separately written rule fixture are compared. This handoff is deliberately specific to one example. For new inputs a reviewer must supply the fields in [the rule document](../examples/rules.synthetic.json). Unresolved requirements block the submitted plan.
4. **Compile the boundary.** `rules._compile_one` accepts exact decimal strings, checks the dimension, and converts to integer nm or nm². At 1 nm resolution, integer PRL ≥ 200 is equivalent to PRL > 199. The gap remains subject to its own inclusive minimum. Fractional grid values are rejected.
5. **Place the geometry.** The [reader](../foundry_rule_compiler/layout/reader.py) loads GDSII or OASIS via gdstk. The [flattener](../foundry_rule_compiler/layout/flatten.py) composes orthogonal transforms using rational arithmetic, tracking each instance and repetition. It rejects cyclic hierarchies, off-grid vertices, unsupported paths and excessive expansion.
6. **Measure.** The basic spacing kernel sorts opposing edges by normal position and uses a [bounding-box tree](../foundry_rule_compiler/layout/bbox_tree.py) to find possible violations. It computes exact gap and signed projection for each candidate. The tests compare this search with exhaustive pairing on rotated and reflected layouts.
7. **Report.** The result binds the selected top, mapping, layout and rules to the run. Each item has execution status and can retain original polygon identifiers. Inspect the measurements in JSON and use the HTML, SVG and KLayout report database for navigation. A failed or blocked check is inconclusive.

## Use a new layout

Work in a separate directory. Copy [the submission template](../examples/submission.template.json) and [rule template](../examples/rules.synthetic.json) there. Change the layout path, root cell and layer/datatype pair. Adjust the rule, source and condition together. The template's synthetic source should only be used for invented rules. Layout and rule paths are relative to the submission file. A supplied layout digest must match.

```bash
frc-core capabilities
frc-core compile --rules path/to/rules.synthetic.json
frc-core check --submission path/to/submission.json --out runs/check-01
printf '%s' '{"action":"capabilities"}' | frc-core agent
```

For a runnable submission without preparing a layout, run `frc-core demo --out runs/demo` followed by `frc-core check --submission runs/demo/submission.json --out runs/recheck`. Expect two candidate findings and exit code 1 on the second command.

| Output | Interpretation |
| --- | --- |
| `checking-plan.json` | Declared requirements, locally compiled programs, unresolved items and blockers |
| `result.json` | Detailed results and input binding for executed checks |
| `layout.svg`, `report.html` | Coordinates, candidate outlines and measurement records |
| `findings.lyrdb` | KLayout markers for completed geometry runs |

Checks exit with 0 for completion without reported findings, 1 for findings, and 2 for a rejected, failed or blocked request. The demo and self-test return 0 on expected results, including deliberately injected violations. A zero count can indicate an inactive condition or an empty domain. Inspect each operation's output contract. Basic spacing records violations only.

## Supported operations

Five quantities have a high-level field compiler. The other operations require explicit programs. [The dispatch tests](../tests/test_geometry_profiles.py) show construction of every operation and layer mapping. Dispatch tests check reachability. They do not establish that every process interpretation is correct.

| Family | Operations | Scope |
| --- | --- | --- |
| Basic (5) | `width`, `spacing`, `area`, `void_area`, `interaction` | Rectangular width, opposing boundary edges, merged components, bounded holes and positive overlap |
| Orientation and limits (4) | `vertical_edge_lattice`, `vertical_rectangle`, `conditional_max_width`, `conditional_max_spacing` | Vertical grid uses a 20 nm teaching step. Conditional checks take an explicit maximum and triggering dimension. |
| Local and regional (5) | `local_min_width`, `regional_min_width`, `regional_min_spacing`, `local_masked_spacing`, `conditional_masked_max_spacing` | Explicit mask and zone layers, projected fragments, declared evaluation order |
| Context (8) | `direction_spacing`, `euclidean_spacing`, `signed_cut_spacing`, `euclidean_cut_spacing`, `expanded_cut_spacing`, `enclosure`, `expanded_enclosure`, `different_net_spacing` | Rectangles, declared axes, gate association, selected teaching policies and geometric networks |

For the two implementations of `local_masked_spacing`, use `default_scope(operation, backend=backend)`. For other operations the default scope can be obtained by operation name. The reserved `SYN.VOID` profile requires one connected film built from rectangles and a 200,000 nm² minimum. For other thresholds use your own identifier with the generic void operation. The independent comparison applies to the reserved profile only.

The [oracle](../frc_core/backends/void_reference.py) partitions rectangles at unique x and y coordinates. A grid of corner updates and a two-dimensional prefix sum recover material occupancy. Four-neighbour flood fill separates exterior background from holes. Each bounded component sums its own cell areas. Occupancy work after coordinate sorting scales with rectangle count plus grid size. The grid is capped at 100,000 cells.

## Source reading and data handling

`python -m examples.spacing` uses [a hand-written response](../examples/response.synthetic.json). The live reader is optional. Model outputs never authorize execution. No model is trained or distributed here.

```bash
frc-core prepare-pdf --pdf path/to/authorised.pdf --pages 1,2 --out runs/pages
```

For a live request, review the [provider template](../examples/provider.template.json) locally. Copy only authorised entries from the generated `pages` array. Choose the endpoint and model, set the named environment variable outside the repository, and explicitly allow the upload only after verifying its content. The reader posts the selected text and optional images to that endpoint. Use `frc-core read-pages --request path/to/reviewed-request.json --out runs/proposal.json`. The stdin agent rejects this network action. Run only trusted requests. Paths, page extracts, quotes and layout geometry may appear in generated files. Keep them private.

## Electrical and device experiments

- [Antenna](../frc_core/antenna.py) builds per-stage conductive components from positive-area via overlap. Ratios use exact fractions and planar gate area. [The tests](../tests/test_antenna.py) compare marker geometry by symmetric difference with KLayout for one area-charge layer, one stage and a bounded integer limit.
- [Device comparison](../frc_core/electrical.py) indexes devices by instance path and object ID. It checks model, terminal networks, units, counts and explicit source/drain policy. Voltage deltas use simultaneous voltages within one scenario. Run `frc-core compare-devices --request examples/device-comparison.synthetic.json` and `frc-core compare-voltages --request examples/electrical.template.json`.
- [The teaching inverter](../examples/inverter.py) builds one synthetic cell, a two-device reference and a fixed profile token. The token identifies a demonstration configuration. The adapter's historical `deck_path` field points to this token. Synthetic layers 1 through 12 are defined in [the device extractor](../frc_core/adapters/_svt_device.py). Direct contact layers replace process-specific material derivations. Disconnect the substrate tap to test body bias separately from gate, drain and source. General extraction, automatic voltage propagation and process-specific isolation models remain outside scope.

## Reproducibility

The reference run used CPython 3.12 on macOS arm64 with [pinned package versions](../requirements-py312.txt). It passed 218 tests and the 10 cases in `frc-core selftest`. The original runtime has two package namespaces. `frc_core` owns this distribution's version. The lower-level reader retains its own version.

When comparing runs, use measurements, placements, marker geometry and verdicts. Timestamps in generated layouts, file digests, elapsed times and absolute paths may differ. Retain the entire run folder locally for inspection. The code is designed for bounded, trusted research inputs. Very dense pair searches can reach resource limits. No production layout, vendor rules, model credentials, historic outputs or reference signoff runs are part of this release.
