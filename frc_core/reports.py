"""Readable actual-coordinate drawing, full JSON and native KLayout markers."""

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
                f'<path d="{shape_path(hull, holes)}" fill="{colours[index % len(colours)]}" fill-opacity=".65" stroke="#27536c" stroke-width="2" fill-rule="evenodd"><title>{escape(name)}</title></path>'
            )
    for row in rows:
        if row["state"] != "violates_candidate":
            continue
        for obj in row.get("objects", []):
            hull = obj.get("hull_nm")
            if hull:
                paths.append(
                    f'<path d="{shape_path(hull, obj.get("holes_nm", []))}" fill="none" stroke="#d92334" stroke-width="5"><title>{escape(str(row["rule_id"]))}: {escape(str(row.get("measurement", {})))}</title></path>'
                )
        for edge in measurement_edges(row):
            if len(edge) == 2:
                a, b = edge
                paths.append(
                    f'<path d="M {a[0]},{-a[1]} L {b[0]},{-b[1]}" stroke="#d92334" stroke-width="5"/>'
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
        item.add_value("Candidate finding; object outlines are not necessarily measurement edges")
        item.add_value(str(row.get("measurement", {})))
        for obj in row.get("objects", []):
            hull = obj.get("hull_nm")
            if hull:
                item.add_value(k.DPolygon([k.DPoint(x / 1000, y / 1000) for x, y in hull]))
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
    table = []
    for row in rows:
        objects = row.get("objects", [])
        paths = [s.get("hierarchy_path", []) for o in objects for s in o.get("source_objects", [])]
        table.append(
            "<tr>"
            + "".join(
                "<td>" + escape(str(v)) + "</td>"
                for v in (row["rule_id"], row["state"], row.get("measurement", {}), paths)
            )
            + "</tr>"
        )
    summary = escape(
        str(
            {
                k: result.get(k)
                for k in (
                    "status",
                    "candidate_violation_count",
                    "programs_completed",
                    "programs_failed",
                    "process_qualified",
                    "whole_design_signoff",
                )
            }
        )
    )
    coverage = escape(str(result.get("coverage", [])))
    html = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Layout checks</title><style>body{font:16px/1.65 system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 20px;color:#16354a}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border:1px solid #c9dce8;padding:8px;overflow-wrap:anywhere}img{width:100%}pre{white-space:pre-wrap;overflow-wrap:anywhere}h1,h2{color:#123f67}</style><h1>Layout measurements</h1><p>Red marks candidate findings. Object outlines show context. See the JSON for exact measurement geometry and conditions.</p>"""
    html += "<pre>" + summary + "</pre>"
    if (output / "layout.svg").exists():
        html += '<img src="layout.svg" alt="Measured layout with highlighted candidates">'
    html += (
        "<h2>Measurements</h2><table><tr><th>Rule</th><th>State</th><th>Measurement</th><th>Source instances</th></tr>"
        + "".join(table)
        + "</table><h2>Rule coverage</h2><pre>"
        + coverage
        + "</pre><p>See result.json and, for completed checks, findings.lyrdb. Unresolved or failed checks cannot pass. Research use only. No process qualification or production signoff.</p></html>"
    )
    (output / "report.html").write_text(html, encoding="utf8")
