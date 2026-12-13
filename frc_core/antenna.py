"""Actual-layout area/sidewall antenna calculation with explicit etch stages.

The supported gate model is a projected planar POLY/ACTIVE intersection, not an
effective FinFET gate area. Contacts are physical geometry, never text labels.
No diode credit, foundry approval, or production signoff is inferred.
"""

import hashlib
import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import klayout.db as k


class Rejected(ValueError):
    """Unsupported, ambiguous, incomplete or over-budget antenna input."""


def _sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _fraction(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise Rejected(name + " must be a bounded exact decimal string")
    try:
        decimal = Decimal(value)
        if not decimal.is_finite() or abs(decimal.adjusted()) > 100:
            raise Rejected("Non-finite or out-of-range " + name)
        return Fraction(decimal)
    except (ArithmeticError, ValueError) as exc:
        raise Rejected("Invalid exact " + name) from exc


def validate(ir):
    """Validate the complete bounded antenna declaration; unknown keys fail."""
    keys = {
        "schema",
        "interpretation_id",
        "layers",
        "gate_poly",
        "gate_active",
        "gate_model",
        "stages",
        "unresolved",
        "max_shapes",
        "max_pair_operations",
    }
    if not isinstance(ir, dict) or set(ir) != keys or ir["schema"] != "frc.antenna_research_ir.v1":
        raise Rejected("Complete frc.antenna_research_ir.v1 declaration required")
    if not isinstance(ir["interpretation_id"], str) or not ir["interpretation_id"].strip():
        raise Rejected("Explicit interpretation identity required")
    if ir["gate_model"] != "planar_projected_intersection_area" or ir["unresolved"] != []:
        raise Rejected("Unsupported or unresolved gate model; no FinFET substitution")
    if not isinstance(ir["layers"], dict) or not ir["layers"]:
        raise Rejected("Explicit typed layer mapping required")
    layer_values = []
    for name, record in ir["layers"].items():
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(record, dict)
            or set(record) != {"gds", "kind"}
            or record["kind"] not in ("gate_poly", "active", "low_ohmic", "via", "body_high_ohmic")
        ):
            raise Rejected("Complete typed layer mapping required")
        if (
            not isinstance(record["gds"], list)
            or len(record["gds"]) != 2
            or any(type(n) is not int or not 0 <= n <= 65535 for n in record["gds"])
        ):
            raise Rejected("Invalid GDS layer/datatype")
        layer_values.append(tuple(record["gds"]))
    if len(set(layer_values)) != len(layer_values):
        raise Rejected("Layer aliases create ambiguous material identity")
    for field, kind in (("gate_poly", "gate_poly"), ("gate_active", "active")):
        if (
            not isinstance(ir[field], str)
            or ir[field] not in ir["layers"]
            or ir["layers"][ir[field]]["kind"] != kind
        ):
            raise Rejected("Actual gate recognition layer binding required")
    if any(
        type(ir[name]) is not int or not 0 < ir[name] <= 1000000
        for name in ("max_shapes", "max_pair_operations")
    ):
        raise Rejected("Explicit shape and operation capacities required")
    if not isinstance(ir["stages"], list) or not 1 <= len(ir["stages"]) <= 32:
        raise Rejected("Between one and 32 explicit etch stages required")
    names = set()
    for stage in ir["stages"]:
        expected = {
            "stage_id",
            "conductors",
            "connections",
            "charge_layers",
            "metric",
            "thickness_nm",
            "limit",
            "operator",
            "diode_model",
        }
        if not isinstance(stage, dict) or set(stage) != expected:
            raise Rejected("Complete etch-stage semantics required")
        identity = stage["stage_id"]
        if not isinstance(identity, str) or not identity.strip() or identity in names:
            raise Rejected("Unique etch-stage identity required")
        names.add(identity)
        conductors, charges = stage["conductors"], stage["charge_layers"]
        for values in (conductors, charges):
            if (
                not isinstance(values, list)
                or not values
                or any(not isinstance(v, str) or v not in ir["layers"] for v in values)
                or len(values) != len(set(values))
            ):
                raise Rejected("Explicit nonduplicate conductor and charge selection required")
        if ir["gate_poly"] not in conductors or not set(charges) <= set(conductors):
            raise Rejected("Charge material lies outside etch-stage connectivity")
        if any(ir["layers"][name]["kind"] in ("active", "body_high_ohmic") for name in conductors):
            raise Rejected("Active, well and substrate cannot silently become metal wiring")
        if any(ir["layers"][name]["kind"] not in ("gate_poly", "low_ohmic") for name in charges):
            raise Rejected("Charge layers must be explicit gate or low-ohmic conductors, not vias")
        if (
            stage["metric"] not in ("area_ratio", "sidewall_ratio")
            or stage["operator"] != ">"
            or stage["diode_model"] != "none"
        ):
            raise Rejected("Unsupported metric, endpoint, or diode-credit model")
        limit, thickness = (
            _fraction(stage["limit"], "ratio limit"),
            _fraction(stage["thickness_nm"], "thickness"),
        )
        if (
            limit <= 0
            or thickness < 0
            or (stage["metric"] == "area_ratio" and thickness != 0)
            or (stage["metric"] == "sidewall_ratio" and thickness == 0)
        ):
            raise Rejected("Invalid dimensioned antenna metric")
        if not isinstance(stage["connections"], list):
            raise Rejected("Explicit via/contact connection model required")
        pairs = set()
        for edge in stage["connections"]:
            if (
                not isinstance(edge, list)
                or len(edge) != 2
                or any(not isinstance(v, str) or v not in conductors for v in edge)
                or edge[0] == edge[1]
            ):
                raise Rejected("Invalid interlayer connection pair")
            if sum(ir["layers"][v]["kind"] == "via" for v in edge) != 1:
                raise Rejected("Interlayer wiring requires an explicit via/contact layer")
            pair = tuple(sorted(edge))
            if pair in pairs:
                raise Rejected("Duplicate connection pair")
            pairs.add(pair)
    return ir


def _geometry(polygon):
    return {
        "hull": [[p.x, p.y] for p in polygon.each_point_hull()],
        "holes": [[[p.x, p.y] for p in polygon.each_point_hole(i)] for i in range(polygon.holes())],
    }


def _read(layout_path, top_name, ir):
    path = Path(layout_path)
    if not path.is_file() or path.stat().st_size > 64 * 1024 * 1024:
        raise Rejected("Regular layout file at most 64 MiB required")
    if not isinstance(top_name, str) or not top_name.strip():
        raise Rejected("Explicit submitted TOP required")
    before = _sha(path)
    layout = k.Layout()
    layout.read(str(path))
    top = layout.cell(top_name)
    if top is None or top.cell_index() not in {cell.cell_index() for cell in layout.top_cells()}:
        raise Rejected("Submitted TOP is absent or is not a top-level cell")
    if Decimal(str(layout.dbu)) != Decimal("0.001"):
        raise Rejected("Exact 1 nm database unit required by this bounded implementation")
    regions, shape_count, labels = {}, 0, 0
    for name, record in ir["layers"].items():
        index = layout.find_layer(k.LayerInfo(*record["gds"]))
        if index is None:
            raise Rejected("Required layer absent: " + name)
        region, iterator = k.Region(), top.begin_shapes_rec(index)
        while not iterator.at_end():
            shape_count += 1
            if shape_count > ir["max_shapes"]:
                raise Rejected("Shape capacity exceeded; no truncated pass")
            shape = iterator.shape()
            if shape.is_text():
                labels += 1
                iterator.next()
                continue
            if not (shape.is_box() or shape.is_polygon() or shape.is_path()):
                raise Rejected("Unsupported object on an antenna material layer")
            transform = iterator.trans()
            # Nonintegral magnification would round the physical geometry.
            if transform.mag != 1:
                raise Rejected("Magnified hierarchy is outside the exact 1 nm antenna profile")
            polygon = shape.polygon.transformed(transform)
            if any(edge.dx() != 0 and edge.dy() != 0 for edge in polygon.each_edge()):
                raise Rejected("Non-Manhattan material is outside the supported antenna domain")
            region.insert(polygon)
            iterator.next()
        region.merge()
        regions[name] = region
    return path, before, layout, top, regions, shape_count, labels


def check(layout_path, top, ir):
    """Calculate stage-specific ratios from actual hierarchical GDS/OASIS geometry.

    Returns exact rational ratios and full top-coordinate net polygons. Via
    attachment requires positive-area overlap. Same-layer touching material is
    merged by KLayout; labels never create interlayer connectivity.
    """
    validate(ir)
    path, before, _layout, _top, regions, shape_count, labels = _read(layout_path, top, ir)
    gate_region = regions[ir["gate_poly"]] & regions[ir["gate_active"]]
    gate_region.merge()
    gates = list(gate_region.each())
    if not gates:
        raise Rejected("No actual recognized gate; explicit nonapplicability evidence is required")
    operations = 0

    def spend():
        nonlocal operations
        operations += 1
        if operations > ir["max_pair_operations"]:
            raise Rejected("Connectivity operation budget exceeded; no truncated pass")

    stage_results = []
    for stage in ir["stages"]:
        nodes, by_layer = [], {}
        for name in stage["conductors"]:
            by_layer[name] = []
            for polygon in regions[name].each():
                spend()
                by_layer[name].append(len(nodes))
                nodes.append({"layer": name, "polygon": polygon})
        parents = list(range(len(nodes)))

        def root(index):
            while parents[index] != index:
                parents[index] = parents[parents[index]]
                index = parents[index]
            return index

        for left, right in stage["connections"]:
            for a in by_layer[left]:
                for b in by_layer[right]:
                    spend()
                    overlap = k.Region(nodes[a]["polygon"]) & k.Region(nodes[b]["polygon"])
                    if overlap.area() > 0:
                        ra, rb = root(a), root(b)
                        parents[max(ra, rb)] = min(ra, rb)
        clusters = {}
        for index, node in enumerate(nodes):
            clusters.setdefault(root(index), {"nodes": [], "gates": []})["nodes"].append(node)
        for gate in gates:
            matches = set()
            for index in by_layer[ir["gate_poly"]]:
                spend()
                if (k.Region(gate) & k.Region(nodes[index]["polygon"])).area() > 0:
                    matches.add(root(index))
            if len(matches) != 1:
                raise Rejected("Recognized gate has missing or ambiguous conductor association")
            clusters[next(iter(matches))]["gates"].append(gate)
        rows, non_gate_clusters = [], 0
        for cluster in clusters.values():
            if not cluster["gates"]:
                non_gate_clusters += 1
                continue
            gate_area = sum(gate.area() for gate in cluster["gates"])
            if gate_area <= 0:
                raise Rejected("Recognized gate has nonpositive area")
            charge = [node for node in cluster["nodes"] if node["layer"] in stage["charge_layers"]]
            area = sum(node["polygon"].area() for node in charge)
            perimeter = sum(
                abs(edge.dx()) + abs(edge.dy())
                for node in charge
                for edge in node["polygon"].each_edge()
            )
            numerator = (
                Fraction(area)
                if stage["metric"] == "area_ratio"
                else Fraction(perimeter) * _fraction(stage["thickness_nm"], "thickness")
            )
            ratio = numerator / gate_area
            objects = [
                {"layer": node["layer"], "geometry": _geometry(node["polygon"])}
                for node in cluster["nodes"]
            ]
            objects.sort(key=_digest)
            rows.append(
                {
                    "net_geometry_sha256": _digest(objects),
                    "objects": objects,
                    "gate_area_nm2": gate_area,
                    "charge_area_nm2": area,
                    "charge_perimeter_nm": perimeter,
                    "ratio_exact": {"numerator": ratio.numerator, "denominator": ratio.denominator},
                    "violation": ratio > _fraction(stage["limit"], "ratio limit"),
                }
            )
        rows.sort(key=lambda row: row["net_geometry_sha256"])
        stage_results.append(
            {
                "stage_id": stage["stage_id"],
                "nets_with_gates": rows,
                "non_gate_clusters": non_gate_clusters,
                "violations": sum(row["violation"] for row in rows),
            }
        )
    if _sha(path) != before:
        raise Rejected("Layout changed during antenna calculation")
    findings = sum(stage["violations"] for stage in stage_results)
    return {
        "schema": "frc.actual_antenna_execution.v1",
        "layout_sha256": before,
        "top_cell": top,
        "interpretation_sha256": _digest(ir),
        "backend_sha256": _sha(__file__),
        "recognized_gate_components": len(gates),
        "stages": stage_results,
        "pair_operations": operations,
        "input_shapes": shape_count,
        "ignored_text_labels": labels,
        "violations": findings,
        "status": "completed_with_findings" if findings else "completed",
        "execution_complete": True,
        "source_semantics_approved": False,
        "process_qualified": False,
        "whole_design_signoff": False,
        "scope": "Manhattan 1 nm geometry with top-coordinate polygons, projected planar gate area, declared hard contacts and etch stages; no diode credit, FinFET effective gate model, resistive body path or full instance attribution.",
    }


def compare_klayout(layout_path, top, ir):
    """Compare violating marker geometry with a KLayout native antenna primitive.

    Supports one etch stage, one area-charge layer and integer ratio limits
    no larger than 1,000,000,000 (exactly representable by the native API).
    This is not a matching foundry reference run. Sidewall, cumulative charge,
    diode credit and FinFET effective area comparisons are rejected explicitly.
    """
    validate(ir)
    if (
        len(ir["stages"]) != 1
        or ir["stages"][0]["metric"] != "area_ratio"
        or len(ir["stages"][0]["charge_layers"]) != 1
        or _fraction(ir["stages"][0]["limit"], "ratio limit").denominator != 1
        or _fraction(ir["stages"][0]["limit"], "ratio limit") > 1000000000
    ):
        raise Rejected(
            "Native comparison supports one area-charge layer, one stage and an integer ratio limit at most 1000000000"
        )
    result = check(layout_path, top, ir)
    path, before, layout, cell, _regions, _, _ = _read(layout_path, top, ir)
    if before != result["layout_sha256"]:
        raise Rejected("Layout changed before native comparison")
    iterator = k.RecursiveShapeIterator(layout, cell, layout.layer_indexes())
    extractor = k.LayoutToNetlist(iterator)
    materials = {
        name: extractor.make_polygon_layer(layout.find_layer(k.LayerInfo(*record["gds"])), name)
        for name, record in ir["layers"].items()
    }
    gate = materials[ir["gate_poly"]] & materials[ir["gate_active"]]
    extractor.register(gate, "FRC_RECOGNIZED_GATES")
    stage = ir["stages"][0]
    for name in stage["conductors"]:
        extractor.connect(materials[name])
    extractor.connect(gate)
    extractor.connect(gate, materials[ir["gate_poly"]])
    for left, right in stage["connections"]:
        extractor.connect(materials[left], materials[right])
    extractor.extract_netlist()
    extractor.check_extraction_errors()
    charge_layer = stage["charge_layers"][0]
    native = extractor.antenna_check(gate, materials[charge_layer], float(stage["limit"]))
    native.flatten()
    expected = k.Region()
    for net in result["stages"][0]["nets_with_gates"]:
        if not net["violation"]:
            continue
        for obj in net["objects"]:
            if obj["layer"] != charge_layer:
                continue
            geometry = obj["geometry"]
            polygon = k.Polygon([k.Point(*point) for point in geometry["hull"]])
            for hole in geometry["holes"]:
                polygon.insert_hole([k.Point(*point) for point in hole])
            expected.insert(polygon)
    native.merge()
    expected.merge()
    equal = (native ^ expected).is_empty()
    if _sha(path) != result["layout_sha256"]:
        raise Rejected("Layout changed during native comparison")
    return {
        "schema": "frc.klayout_antenna_comparison.v1",
        "layout_sha256": result["layout_sha256"],
        "top_cell": top,
        "interpretation_sha256": result["interpretation_sha256"],
        "same_layout_same_interpretation": True,
        "marker_geometry_equal": equal,
        "native_marker_area_nm2": native.area(),
        "candidate_marker_area_nm2": expected.area(),
        "status": "completed" if equal else "completed_with_findings",
        "native_tool": "KLayout LayoutToNetlist.antenna_check",
        "matching_foundry_reference": False,
        "process_qualified": False,
        "whole_design_signoff": False,
    }
