# Technical reference

[Quick start](../README.md) · [CLI](../frc_core/cli.py) · [Test suite](../tests/)

## Layout checks

Create a movable project with the installed CLI. Each run requires a new output directory. The CLI resolves layout and rule paths relative to the submission file.

```bash
frc-core init --out project
frc-core compile --rules project/examples/rules.synthetic.json
frc-core check --submission project/submission.json --out runs/first
```

The sample check returns one finding and exits with code 1. Replace the layout, root cell, layer map and reviewed rules to check another design. Update or remove the optional layout digest when changing files.

```json
{
  "schema": "frc.core.submission.v1",
  "layout": {"path": "pair.gds"},
  "top_cell": "TOP",
  "layer_mapping": {"FILM": [1, 0]},
  "rules_path": "examples/rules.synthetic.json"
}
```

- Use unique `[layer, datatype]` pairs and a physical root cell. Use orthogonal polygons on a 1 nm grid. Placed coordinates must lie within ±1,000,000,000 nm on each axis. The polygon reader rejects paths, off-grid placements and non-orthogonal rotations.
- Supply either `rules_path` or an inline `rules` document. Each rule needs a unique combination of `rule_id` and `occurrence_id`.
- Write thresholds as decimal strings in `nm`, `um`, `nm2` or `um2`. The compiler rejects off-grid values, unresolved fields and unsupported exceptions.
- Optional `limits` default to 250,000 polygons, 10,000,000 work units and 100,000 output rows per program. The keys are `max_polygons`, `work_limit` and `output_limit`. Exceeding a limit blocks the check.

### Results

| Exit | Meaning |
| ---: | --- |
| 0 | Completed without findings or matched the expected demonstration result |
| 1 | Found a violation or comparison mismatch |
| 2 | Rejected input, blocked plan or execution failure |

Read `checking-plan.json` for rule coverage and `result.json` for input digests, execution status, coordinates and measurements. Completed checks also produce `layout.svg`, `report.html` and `findings.lyrdb` for KLayout. An inactive condition or empty domain can yield zero findings.

## Rule compilation

[Basic rules](../examples/rules.synthetic.json) support rectangular width, facing-edge spacing, merged area, individual void area and prohibited overlap. The remaining operations require explicit programs. [Dispatch tests](../tests/test_geometry_profiles.py) show how to construct them.

| Family | Operations |
| --- | --- |
| Basic | `width`, `spacing`, `area`, `void_area`, `interaction` |
| Orientation and limits | `vertical_edge_lattice`, `vertical_rectangle`, `conditional_max_width`, `conditional_max_spacing` |
| Local and regional | `local_min_width`, `regional_min_width`, `regional_min_spacing`, `local_masked_spacing`, `conditional_masked_max_spacing` |
| Context | `direction_spacing`, `euclidean_spacing`, `signed_cut_spacing`, `euclidean_cut_spacing`, `expanded_cut_spacing`, `enclosure`, `expanded_enclosure`, `different_net_spacing` |

Use `frc-core capabilities` to inspect `backend_scopes`. Two backends implement `local_masked_spacing`. Select the scope by backend and operation. The vertical lattice uses a 20 nm step. Signed cuts and net spacing require supported profile identifiers.

### Spacing

```bash
python -m examples.spacing --out runs/spacing
frc-core verify
```

The [example](../examples/spacing.py) compares a saved response with a generated PDF and a separately defined rule. The compiler converts parallel run length (PRL) ≥ 200 nm to PRL > 199 nm on the integer grid. The geometry engine indexes facing edges, measures their common projection and tests the gap.

| Gap (nm) | PRL (nm) | Findings per format | Reason |
| ---: | ---: | ---: | --- |
| 119 | 199 | 0 | Condition inactive |
| 119 | 200 | 1 | Gap below minimum |
| 120 | 200 | 0 | Gap at minimum |
| 121 | 201 | 0 | Gap above minimum |

Inspect `runs/spacing/gds-119-200/report.html`. The [independent sweep](../frc_core/verification.py) uses a 73 nm gap limit, a 137 nm PRL threshold, five values per dimension, two operators, eight transforms and two formats. It expects 160 violations and 640 clear cases.

The [index check](../frc_core/index_check.py) places 256 rectangles on a jittered lattice with a fixed seed. It checks both normal axes. Exhaustive search considers 2 × 256² directed edge pairs. The tree filters by normal distance and possible overlap before measuring PRL. A separate calculation enumerates unordered rectangle pairs from the input coordinates and compares the complete set of object bounds, axes, gaps and projections. Counts describe this fixture only. Dense layouts can still require quadratic work.

### Compare two spacing rule sets

```bash
frc-core compare-spacing --request examples/compare.synthetic.json --out runs/diff
```

Expect exit code 1 and 119 missed pairs. Inspect `runs/diff/comparison.json` and `runs/diff/band-01-X.gds`. Exit code 0 indicates equal aggregate verdicts within the requested grid. Exit code 2 rejects the comparison.

Supply `reference` and `candidate` as rule documents or paths relative to the request. Each accepts 1–32 minimum-spacing rules on the same physical layer. Use positive integer bounds `max_gap_nm` and `max_prl_nm` up to 1,000,000. The [experiment](experiment.md) defines the domain, counting method and replay checks. The JSON action is `compare_spacing`.

Physical mappings cannot use the derived names `Core_FILM`, `IO_FILM`, `Core_FIELD`, `IO_FIELD`, `FILM_OR_BASE`, `FILM_OR_WINDOW` or `FRAME_OR_MARK_A`.

### Regional spacing

The [regional kernel](../frc_core/backends/region_rules.py) selects fragments using either or both measuring edges. Set `scope.predecessor.local_PRL_context` to choose the interval used by the PRL condition.

| Mode | 200 nm full projection, 80 nm selected, 200 nm trigger |
| --- | --- |
| `measure_full_facing_projection_before_mask` | Test the gap on the selected fragment |
| `remeasure_each_surviving_fragment_after_mask` | Skip the fragment |

Disconnected intervals remain separate. [Regression tests](../tests/test_region_spacing.py) check both axes, both formats and equality at the trigger.

### Enclosed voids

```bash
frc-core demo --out runs/voids
frc-core selftest --out runs/boundaries
```

The demo locates two 100,000 nm² voids below a 200,000 nm² minimum. It compares both layout formats. A separate [integer-grid calculation](../frc_core/backends/void_reference.py) uses coordinate compression, prefix sums and four-neighbour connectivity to check each area, bounding box and verdict. The reserved `SYN.VOID` profile requires a single connected film of rectangles and permits up to 100,000 grid cells.

## Electrical checks

```bash
frc-core antenna --request project/antenna.json
frc-core antenna-compare --request project/antenna.json
frc-core compare-devices --request project/examples/device-comparison.synthetic.json
frc-core compare-voltages --request project/examples/electrical.template.json
python -m examples.inverter --out runs/connected
python -m examples.inverter --disconnect --out runs/open
```

- **Antenna.** At the selected etch stage, 1,010 nm² of metal connects to a 100 nm² planar gate. The ratio exceeds 10, so the first command exits with 1. The second compares marker geometry with KLayout and exits with 0 on agreement. Native comparison supports one stage, one charge layer and an integer area-ratio limit.
- **Devices.** Match by instance path and object ID. Compare terminal nets, model, dimensions and counts under the supplied source/drain policy.
- **Voltages.** Compare absolute net differences within each declared scenario. Inputs supply the voltages and limits.
- **Inverter.** The [synthetic adapter](../frc_core/adapters/) extracts two devices on twelve layers. Removing a substrate contact preserves the labels but changes the NMOS body connection. The disconnected case exits with 1. The adapter supports this circuit profile only.

## Source review

### Reconcile a saved response

Run the spacing example first, then replay its source checks independently.

```bash
frc-core reconcile --request runs/spacing/review-request.json --out runs/review
frc-core compile --rules runs/review/rules.json
```

For new inputs, create a request file. Resolve paths relative to that file.

```json
{
  "pdf": "manual.pdf",
  "pages": [1],
  "response": "response.json",
  "rules": "reviewed.json"
}
```

Supply [response content](../examples/response.synthetic.json) or a saved reader result and an independently reviewed [rule document](../examples/rules.synthetic.json). Use one rule ID per proposal and one literal page quotation per rule. Condition strings use the form `PRL >= 200 nm`. The command checks measurements, targets, units, operators and conditions. It rejects unresolved references, exceptions and visual evidence. A pre-existing page binding must match the selected PDF.

Successful reconciliation writes `review.json`, `proposal.json`, extracted pages and `rules.json`. The measured fields come from the reviewed document. No layout executes during reconciliation. The bound rules retain the absolute PDF path and digest. Keep the PDF in place or reconcile again after moving it. Compilation extracts the cited physical page again and compares it with the registered text. Only this check sets `pdf_page_text_verified`. A digest and supplied text alone do not verify the page.

### Extract pages

```bash
frc-core prepare-pdf --pdf manual.pdf --pages 1,2 --out runs/pages
```

Page numbers are one-based physical indices. Extract up to 32 pages per batch. The [reader](../frc_core/provider.py) checks response structure, page references and literal quotations. Review figures, footnotes, exceptions and layer assignments before compiling a rule.

Use a unique quotation with its full conditions. The lexical checks can reject ambiguous wording and cannot resolve implied exceptions. For text evidence, quote the quantity, comparator, value and unit together, such as `spacing >= 120 nm`. Use `width`, `spacing`, `gap`, `area`, `void area`, `hole area` or `window area`. Evidence flags distinguish a matched quotation, registered page text and verified document bytes.

Remote reading is optional. Copy the [request template](../examples/provider.template.json) outside the repository. Set the endpoint, model and credential environment variable. Review the selected text and optional images before setting `allow_external_source_upload` to `true`. Only then run `frc-core read-pages --request request.json --out proposal.json`. The JSON stdin interface rejects remote reading. Keep source extracts, layout coordinates and run directories private.

## Automation and builds

```bash
printf '%s' '{"action":"capabilities"}' | frc-core agent
python -m pip wheel --no-deps . -w dist
python -m pytest -q
```

The JSON interface reads one request from stdin and returns one object on stdout. Use `input` for the command payload and `output` for a new run directory. Request paths resolve from the working directory.

The [distribution manifest](../MANIFEST.in) lists the files eligible for packaging. Keep it in sync when adding modules, tests or examples. The [wheel](../build_backend.py) includes both runtime packages and the sample files used by `init`. The [distribution tests](../tests/test_distribution.py) verify clean imports, repeatable builds and project relocation. The reference environment uses CPython 3.12, KLayout 0.30.2 and gdstk 0.9.61 on macOS arm64. Live extraction accuracy and foundry equivalence remain unmeasured.
