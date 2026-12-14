# FoundryRuleCompiler

[Overview](../README.md) · [Spacing study](experiment.md) · [Command-line interface](../frc_core/cli.py)

## Layout verification

Run the following commands from the project root after [installation](../README.md). Each output directory must be new.

```bash
FoundryRuleCompiler init --out project
FoundryRuleCompiler compile --rules project/examples/rules.synthetic.json
FoundryRuleCompiler check --submission project/submission.json --out runs/first
```

The sample has a 119 nm gap at a parallel run length (PRL) of 200 nm. The minimum gap is 120 nm. The check records one finding and returns **1**.

### Submission format

The CLI resolves input paths relative to the submission file. This minimal submission uses the layout and rules created by `init`.

```json
{
  "schema": "frc.core.submission.v1",
  "layout": {"path": "pair.gds"},
  "top_cell": "TOP",
  "layer_mapping": {"FILM": [1, 0]},
  "rules_path": "examples/rules.synthetic.json"
}
```

| Field | Contract |
| --- | --- |
| `layout` | GDSII or OASIS file. Update or remove the optional `sha256` field when replacing the file. |
| `top_cell` | Name of a root cell in the hierarchy. |
| `layer_mapping` | One unique `[layer, datatype]` pair per physical layer. |
| `rules_path` | Path to a rule document. Alternatively, supply an inline `rules` object. |
| `limits` | Optional limits on polygon count, work and output size. Exceeding a limit blocks the check. |

The reader accepts orthogonal polygons on a 1 nm grid. Placed coordinates must lie within ±1,000,000,000 nm on both axes. Paths, off-grid placements and non-orthogonal rotations are unsupported.

The default limits are 250,000 polygons (`max_polygons`), 10,000,000 work units (`work_limit`) and 100,000 output rows per program (`output_limit`). Work units are shared across programs in a submission.

The compiler reserves seven names for derived layers. Physical layer mappings must exclude `Core_FILM`, `IO_FILM`, `Core_FIELD`, `IO_FIELD`, `FILM_OR_BASE`, `FILM_OR_WINDOW` and `FRAME_OR_MARK_A`.

### Exit codes and output

| Code | Interpretation |
| ---: | --- |
| 0 | No findings, or the verification example matched its expected result |
| 1 | A rule violation or comparison difference |
| 2 | Invalid input, blocked compilation or execution failure |

Open `report.html` for measurements and source citations. Load `findings.lyrdb` in KLayout to inspect markers, or open `layout.svg` for an overview. For automated analysis, read `checking-plan.json` for rule coverage and `result.json` for execution status, input hashes and coordinates. Check coverage before interpreting a zero count. A rule can be inactive or have no eligible geometry.

## Rule semantics

Each [rule](../examples/rules.synthetic.json) has a unique `(rule_id, occurrence_id)` pair. Express thresholds as decimal strings with units of `nm`, `um`, `nm2` or `um2`. Unresolved fields, off-grid thresholds and unsupported exceptions block compilation of the submission.

The field compiler supports the five basic operations. Other operations require [explicit programs](../tests/test_geometry_profiles.py).

| Family | Operations |
| --- | --- |
| Basic | `width`, `spacing`, `area`, `void_area`, `interaction` |
| Orientation and limits | `vertical_edge_lattice`, `vertical_rectangle`, `conditional_max_width`, `conditional_max_spacing` |
| Local and regional | `local_min_width`, `regional_min_width`, `regional_min_spacing`, `local_masked_spacing`, `conditional_masked_max_spacing` |
| Context | `direction_spacing`, `euclidean_spacing`, `signed_cut_spacing`, `euclidean_cut_spacing`, `expanded_cut_spacing`, `enclosure`, `expanded_enclosure`, `different_net_spacing` |

Run `FoundryRuleCompiler capabilities` to inspect `backend_scopes`. Select the backend explicitly for `local_masked_spacing`, which has two implementations. The vertical lattice uses a 20 nm step. Signed cut and net spacing checks require a supported rule identifier.

### Conditional spacing

```bash
python -m examples.spacing --out runs/spacing
FoundryRuleCompiler verify
```

The [example](../examples/spacing.py) reconciles a saved response with a generated PDF and a reviewed rule. The engine measures the perpendicular gap and the common projection of two facing edges. Both formats produce the same results.

| Gap (nm) | PRL (nm) | Findings | Rule state |
| ---: | ---: | ---: | --- |
| 119 | 199 | 0 | Inactive |
| 119 | 200 | 1 | Below minimum |
| 120 | 200 | 0 | At minimum |
| 121 | 201 | 0 | Above minimum |

The [boundary sweep](../frc_core/verification.py) uses independent thresholds of 73 nm for gap and 137 nm for PRL. Five gap values, five PRL values, two operators, eight transforms and two formats yield 800 cases.

The [index test](../frc_core/index_check.py) places 256 rectangles using a fixed seed. It compares indexed search, exhaustive search and direct coordinate arithmetic by object bounds, axis, gap and projection. Candidate counts measure work on this layout. Dense configurations can still require quadratic search.

### Rule comparison

```bash
FoundryRuleCompiler compare-spacing --request examples/compare.synthetic.json --out runs/diff
```

The candidate changes `PRL >= 200 nm` to `PRL > 200 nm`. It misses 119 gap values at PRL 200 nm. The command returns **1**. Inspect `runs/diff/comparison.json` and open `runs/diff/band-01-X.gds` in KLayout.

The request accepts `reference` and `candidate` as inline rule documents or relative paths. Each set must contain 1–32 minimum-spacing rules on the same physical layer. Both `max_gap_nm` and `max_prl_nm` must be integers from 1 to 1,000,000. The [spacing study](experiment.md) defines the comparison domain and explains how overlapping rules affect the result.

### Regional spacing

The [regional kernel](../frc_core/backends/region_rules.py) selects intervals on one or both facing edges. The field `scope.predecessor.local_PRL_context` controls when it measures PRL. For a 200 nm projection, an 80 nm selected interval and a 200 nm activation threshold, the two settings produce different outcomes.

| Setting | Effective PRL | Outcome |
| --- | ---: | --- |
| `measure_full_facing_projection_before_mask` | 200 nm | Check the selected interval |
| `remeasure_each_surviving_fragment_after_mask` | 80 nm | Condition inactive |

The kernel evaluates disconnected intervals separately. [Regression tests](../tests/test_region_spacing.py) cover both axes, both formats and equality at the threshold.

### Enclosed voids

```bash
FoundryRuleCompiler demo --out runs/voids
FoundryRuleCompiler selftest --out runs/boundaries
```

Each of two 100,000 nm² voids violates a 200,000 nm² minimum. The [reference calculation](../frc_core/backends/void_reference.py) uses coordinate compression and four-neighbour connectivity to verify the area, bounding box and verdict for each void. The `SYN.VOID` check requires a single connected film of rectangles and supports up to 100,000 grid cells.

## PDF evidence

The spacing example generates a complete request for local reconciliation.

```bash
FoundryRuleCompiler reconcile --request runs/spacing/review-request.json --out runs/review
FoundryRuleCompiler compile --rules runs/review/rules.json
```

For another document, provide a PDF, one-based physical page numbers, a [saved response](../examples/response.synthetic.json) and [reviewed fields](../examples/rules.synthetic.json). Paths are relative to the request.

```json
{
  "pdf": "manual.pdf",
  "pages": [1],
  "response": "response.json",
  "rules": "reviewed.json"
}
```

Each proposal needs a unique rule ID and one verbatim quotation containing the measurement, comparison, value, unit and applicable conditions. For example, `spacing >= 120 nm when PRL >= 200 nm` includes both thresholds. Supported measurement labels include `width`, `spacing`, `gap`, `area`, `void area`, `hole area` and `window area`.

Reconciliation checks the targets and numeric fields against the proposal. It writes the extracted pages, `proposal.json`, `review.json` and `rules.json`. The reviewed fields determine the compiled rule. Review diagrams, footnotes, references and exceptions separately.

Compilation verifies the PDF digest and extracts the cited page again before setting `pdf_page_text_verified`. The rule file records the absolute PDF path. Repeat reconciliation after moving the PDF.

### Optional remote extraction

```bash
FoundryRuleCompiler prepare-pdf --pdf manual.pdf --pages 1,2 --out runs/pages
```

Extract up to 32 physical pages per batch. This step runs locally. To use an external endpoint, copy the [provider template](../examples/provider.template.json) outside the repository and configure the endpoint, model and credential environment variable. Review the text and images before setting `allow_external_source_upload` to `true`.

Run `FoundryRuleCompiler read-pages --request request.json --out proposal.json` only for approved material. The JSON stdin interface disables remote reading. Keep extracted pages, credentials and layout data private.

## Electrical verification

Use the project created by `init`. The antenna and disconnected inverter examples each report a finding and return **1**.

```bash
FoundryRuleCompiler antenna --request project/antenna.json
FoundryRuleCompiler antenna-compare --request project/antenna.json
FoundryRuleCompiler compare-devices --request project/examples/device-comparison.synthetic.json
FoundryRuleCompiler compare-voltages --request project/examples/electrical.template.json
python -m examples.inverter --out runs/connected
python -m examples.inverter --disconnect --out runs/open
```

| Check | Interpretation |
| --- | --- |
| Antenna | A metal area of 1,010 nm² over a 100 nm² planar gate gives a ratio of 10.1 against a limit of 10. |
| Native comparison | Compares marker geometry with KLayout for a single etch stage, one charge layer and an integer area-ratio limit. Matching markers return 0. |
| Devices | Matches instance paths and object IDs, then compares terminal nets, models, dimensions and counts under the supplied source/drain policy. |
| Voltages | Compares the absolute potential difference between two nets within each declared scenario. The input supplies voltages and limits. |
| Inverter | The [circuit adapter](../frc_core/adapters/) extracts two devices from twelve layers. Removing a substrate contact changes the NMOS body connection while preserving the labels. |

## Automation and distribution

```bash
printf '%s' '{"action":"capabilities"}' | FoundryRuleCompiler agent
python -m pip wheel --no-deps . -w build
python -m pytest -q
```

The JSON interface accepts one request on stdin and returns one object on stdout. Use `input` for the payload and `output` for the destination. Relative paths resolve from the working directory.

The [manifest](../MANIFEST.in) lists the files eligible for distribution. The [build backend](../build_backend.py) packages the runtime modules and examples for `init`. [Distribution tests](../tests/test_distribution.py) check the installed entry point, build reproducibility and project relocation.
