"""Export measurements to HTML, SVG, JSON and KLayout report databases."""

import json
from html import escape
from pathlib import Path

from .io import write_json


def measurement_rows(result):
    rows = []
    for e in result.get("executions", []):
        if e.get("state") != "completed_research_geometry":
            continue
        for i, row in enumerate(e.get("results", [])):
            state = row.get("state")
            if state not in (
                "satisfies_candidate",
                "violates_candidate",
                "excluded_by_research_exception",
                "same_geometric_DRC_net",
                "contained_nonspacing_research_context",
                "condition_not_triggered",
            ):
                raise ValueError(
                    "Unknown native result state; cannot publish as successful: " + str(state)
                )
            rows.append(
                dict(
                    row, rule_id=e.get("rule_id"), occurrence_id=e.get("occurrence_id"), row_index=i
                )
            )
    return rows


def measurement_edges(row):
    for key in ("surviving_edge_pair_nm", "edge_pair_nm", "edges_nm"):
        if row.get(key):
            return row[key]
    return [row["edge_nm"]] if "edge_nm" in row else []


def svg_layout(layout_path, top, mapping, rows, max_polygons=250000):
    import klayout.db as k

    ly = k.Layout()
    ly.read(str(layout_path))
    cell = ly.cell(top)
    if cell is None:
        raise ValueError("Selected top not found when drawing result")
    colours = ["#51bdb0", "#ab87d6", "#63b3ed", "#efb366", "#ca7faf"]
    paths = []
    points = []
    count = 0

    def shape_path(hull, holes=()):
        def ring(v):
            return "M " + " L ".join(f"{x},{-y}" for x, y in v) + " Z"

        return " ".join([ring(hull)] + [ring(v) for v in holes])

    for index, (name, layer) in enumerate(mapping.items()):
        li = ly.find_layer(*layer)
        if li is None:
            continue
        reg = k.Region(cell.begin_shapes_rec(li)).merged()
        for poly in reg.each():
            count += 1
            if count > max_polygons:
                raise ValueError("Drawing limit reached; no truncated report")
            hull = [
                (round(p.x * ly.dbu * 1000), round(p.y * ly.dbu * 1000))
                for p in poly.each_point_hull()
            ]
            holes = [
                [
                    (round(p.x * ly.dbu * 1000), round(p.y * ly.dbu * 1000))
                    for p in poly.each_point_hole(i)
                ]
                for i in range(poly.holes())
            ]
            points.extend(hull)
            paths.append(
                f'<path d="{shape_path(hull, holes)}" fill="{colours[index % len(colours)]}" fill-opacity=".65" stroke="#27536c" stroke-width="1" vector-effect="non-scaling-stroke" fill-rule="evenodd"><title>{escape(name)}</title></path>'
            )
    for row in rows:
        if row["state"] != "violates_candidate":
            continue
        for obj in row.get("objects", []):
            hull = obj.get("hull_nm")
            if hull:
                paths.append(
                    f'<path d="{shape_path(hull, obj.get("holes_nm", []))}" fill="none" stroke="#bd4b3b" stroke-width="2" vector-effect="non-scaling-stroke"><title>{escape(str(row["rule_id"]))}</title></path>'
                )
        for edge in measurement_edges(row):
            if len(edge) == 2:
                a, b = edge
                paths.append(
                    f'<path d="M {a[0]},{-a[1]} L {b[0]},{-b[1]}" stroke="#b81e35" stroke-width="4" vector-effect="non-scaling-stroke"/>'
                )
    if not points:
        raise ValueError("No displayed geometry; a blank drawing cannot verify an input")
    xs, ys = zip(*points)
    pad = max(max(xs) - min(xs), max(ys) - min(ys), 1) * 0.06
    box = f"{min(xs) - pad} {-max(ys) - pad} {max(xs) - min(xs) + 2 * pad} {max(ys) - min(ys) + 2 * pad}"
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="'
        + box
        + '" width="1100" height="660" style="background:#f8fbfe">'
        + "".join(paths)
        + "</svg>"
    )


def native_markers(path, top, rows):
    import klayout.db as k
    import klayout.rdb as r

    db = r.ReportDatabase("FoundryRuleCompiler selected-check findings")
    db.top_cell_name = top
    cell = db.create_cell(top)
    categories = {}
    count = 0
    for row in rows:
        if row["state"] != "violates_candidate":
            continue
        name = str(row["rule_id"])
        cat = categories.setdefault(name, None)
        if cat is None:
            cat = db.create_category(name)
            categories[name] = cat
        item = db.create_item(cell.rdb_id(), cat.rdb_id())
        item.add_value("Occurrence " + str(row["occurrence_id"]))
        item.add_value(json.dumps(row.get("measurement", {}), sort_keys=True))
        for obj in row.get("objects", []):
            hull = obj.get("hull_nm")
            if hull:
                polygon = k.DPolygon([k.DPoint(x / 1000, y / 1000) for x, y in hull])
                for hole in obj.get("holes_nm", []):
                    polygon.insert_hole([k.DPoint(x / 1000, y / 1000) for x, y in hole])
                item.add_value(polygon)
        for edge in measurement_edges(row):
            if len(edge) == 2:
                item.add_value(k.DEdge(*[coord / 1000 for point in edge for coord in point]))
        count += 1
    db.save(str(path))
    verify = r.ReportDatabase()
    verify.load(str(path))
    if verify.num_items() != count:
        raise ValueError("Native marker roundtrip mismatch")
    return count


def publish(output, result, *, layout_path=None, top=None, mapping=None):
    output = Path(output)
    rows = measurement_rows(result)
    write_json(output / "result.json", result)
    if (
        layout_path
        and result.get("programs_failed", 0) == 0
        and result.get("actual_geometry_recomputed")
    ):
        (output / "layout.svg").write_text(
            svg_layout(layout_path, top, mapping, rows), encoding="utf8"
        )
        native_markers(output / "findings.lyrdb", top, rows)
    html = _report(result, rows, (output / "layout.svg").is_file())
    (output / "report.html").write_text(html, encoding="utf8")


def _text(value):
    return escape(str(value))


def _measurement(fields):
    if set(fields) == {"value", "unit", "required_min"}:
        unit = {"nm2": "nm²"}.get(fields["unit"], fields["unit"])
        return f"{_text(fields['value'])} {_text(unit)}<br>Minimum {_text(fields['required_min'])} {_text(unit)}"
    entries = []
    for name, value in fields.items():
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        label = (
            name.removesuffix("_nm")
            .removesuffix("_nm2")
            .replace("_", " ")
            .capitalize()
            .replace("prl", "PRL")
            .replace("Prl", "PRL")
        )
        unit = " nm" if name.endswith("_nm") else " nm²" if name.endswith("_nm2") else ""
        entries.append(f"<dt>{_text(label)}</dt><dd>{_text(value)}{unit}</dd>")
    return "<dl>" + "".join(entries) + "</dl>" if entries else "See geometry"


def _row(row):
    instances = sorted(
        {
            "/".join(map(str, source["hierarchy_path"]))
            for obj in row.get("objects", [])
            for source in obj.get("source_objects", [])
            if source.get("hierarchy_path")
        }
    )
    state = row["state"]
    label = {
        "violates_candidate": "Finding",
        "satisfies_candidate": "Within limit",
        "condition_not_triggered": "Inactive",
        "excluded_by_research_exception": "Excluded",
        "same_geometric_DRC_net": "Same net",
        "contained_nonspacing_research_context": "Contained",
    }[state]
    status = ' class="finding"' if state == "violates_candidate" else ""
    identity = (
        f"<strong>{_text(row['rule_id'])}</strong><small>{_text(row['occurrence_id'])}</small>"
    )
    location = "<br>".join(map(_text, instances)) or "See result.json"
    measures = _measurement(row.get("measurement", {}))
    return f"<tr><td>{identity}</td><td{status}>{label}</td><td>{measures}</td><td>{location}</td></tr>"


def _coverage(record, executions):
    proof = record.get("source_evidence") or {}
    source = record.get("source") or {}
    if not isinstance(source, dict):
        source = {}
    excerpt = proof.get("quote") or source.get("text", "")
    page = proof.get("physical_page")
    pointer = f"Page {page}" if page else proof.get("kind", "Source").replace("_", " ").capitalize()
    if proof.get("pdf_page_text_verified"):
        pointer += " · PDF text verified"
    elif page:
        pointer += " · Page text supplied"
    issues = list(record.get("blockers", []))
    notes = []
    for index in record.get("program_indices", []):
        if index >= len(executions):
            notes.append("Skipped")
            continue
        execution = executions[index]
        if execution.get("state") == "failed":
            issues.append(execution.get("error", "Execution failed"))
        elif execution.get("empty_declared_domain"):
            notes.append("Empty domain")
        else:
            notes.append(
                execution["operation"].replace("_", " ").capitalize()
                + " · "
                + str(execution.get("candidate_violation_count", 0))
                + " flagged"
            )
    title = _text(record.get("rule_id", "Rule"))
    occurrence = _text(record.get("occurrence_id", ""))
    outcome = "<br>".join(map(_text, issues or notes or ["Blocked"]))
    return f"<tr><td><strong>{title}</strong><small>{occurrence}</small></td><td>{outcome}</td><td><strong>{_text(pointer)}</strong><br>{_text(excerpt)}</td></tr>"


_STYLE = """
*{box-sizing:border-box}
body{margin:0 auto;padding:32px 5%;max-width:1240px;color:#143246;font:15px/1.55 system-ui,sans-serif}
header,nav{display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header{justify-content:space-between;padding-bottom:16px;border-bottom:2px solid #164a54}
header strong{font-weight:680}a{color:#086759;text-underline-offset:3px}
h1{font-size:clamp(25px,4vw,38px);line-height:1.2;margin:28px 0 8px;letter-spacing:-.035em}
h2{font-size:19px;margin:28px 0 12px}
p,small,figcaption,footer{color:#486272}p{margin:5px 0 16px}
figure{margin:24px 0 0}img{width:100%;height:clamp(220px,38vh,390px);border:1px solid #d3e2e7;background:#f8fbfe}
figcaption,footer,small{font-size:13px}small{display:block}.finding{color:#a22634;font-weight:650}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:14px}
th,td{text-align:left;padding:12px;vertical-align:top;overflow-wrap:anywhere;border-bottom:1px solid #d6e2e6}
th{background:#edf4f4;color:#1b4f56}th:nth-child(1){width:21%}th:nth-child(2){width:18%}
dl{display:grid;grid-template-columns:1.4fr 1fr;gap:3px 10px;margin:0}dd{margin:0;text-align:right;font-variant-numeric:tabular-nums}
footer{margin-top:32px;border-top:1px solid #d6e2e6;padding-top:12px}
@media(max-width:680px){.data{overflow-x:auto}table{min-width:640px}nav{gap:10px}}
@media print{body{padding:0}tr,figure{break-inside:avoid}nav{display:none}}
"""


def _report(result, rows, drawing):
    count = result.get("candidate_violation_count", 0)
    blocked = result.get("status") == "blocked" or result.get("programs_failed", 0) > 0
    heading = (
        "Check blocked" if blocked else f"{count} candidate finding" + ("" if count == 1 else "s")
    )
    total = result.get("declared_requirements", len(result.get("coverage", [])))
    complete = result.get("programs_completed", 0)
    top = result.get("input_binding", {}).get("top_cell", "")
    subtitle = f"{_text(top)} · " if top else ""
    subtitle += f"{complete} of {total} checks completed"
    if blocked:
        subtitle += ". Review the rule table before using these results."
    elif count == 0:
        subtitle += ". Check the selected layers and triggering conditions."
    links = '<a href="result.json">Results</a><a href="checking-plan.json">Plan</a>'
    diagram = ""
    if drawing:
        links += '<a href="layout.svg">Layout</a><a href="findings.lyrdb">KLayout markers</a>'
        diagram = '<figure><img src="layout.svg" alt="Placed geometry with flagged edges and outlines"><figcaption>Red outlines identify flagged objects. Bold lines mark measured edges where available.</figcaption></figure>'
    measurements = "".join(_row(row) for row in rows)
    if not measurements:
        reason = (
            "No measurements available."
            if blocked
            else "No measurement rows returned for the selected checks."
        )
        measurements = f'<tr><td colspan="4">{reason}</td></tr>'
    coverage = "".join(
        _coverage(record, result.get("executions", [])) for record in result.get("coverage", [])
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{heading} | FoundryRuleCompiler</title><style>{_STYLE}</style></head>
<body><header><strong>FoundryRuleCompiler</strong><nav>{links}</nav></header>
<main><h1>{heading}</h1><p>{subtitle}</p>{diagram}
<h2>Measurements</h2><div class="data"><table>
<thead><tr><th>Rule</th><th>Result</th><th>Measurement</th><th>Instance</th></tr></thead><tbody>{measurements}</tbody></table></div>
<h2>Rule coverage</h2><div class="data"><table>
<thead><tr><th>Rule</th><th>Execution</th><th>Source</th></tr></thead><tbody>{coverage}</tbody></table></div></main>
<footer>Research use only. Results apply to the selected rules and layout.</footer></body></html>"""
