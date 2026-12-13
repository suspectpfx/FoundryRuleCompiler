"""Join synthetic MOS macro terminals to placed hard nets and physical tap bias.

Bounded SVT INV assembly diagnostics. No implicit/global metal merging, no
production authorization, and no foundry LVS/ERC equivalence claim.
"""

import hashlib
import json
from pathlib import Path


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def dependencies():
    import klayout.db as k

    from . import _svt_body as hb
    from . import _svt_device as pc

    if k.__version__ != "0.30.2":
        raise ValueError("This configured recipe requires KLayout 0.30.2")
    return pc, hb, k


def polygon(k, record):
    p = k.Polygon([k.Point(*v) for v in record["hull_nm"]])
    for ring in record["holes_nm"]:
        p.insert_hole([k.Point(*v) for v in ring])
    return p


def identify(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def hard_networks(layout, cell, pc, k):
    layers = pc.materials(layout, cell, k)
    regs = {n: layers[n] for n in ("SDN", "SDP", "NTAP", "PTAP", "POLY", "M0", "M0G", "V0", "M1")}
    engine = k.LayoutToNetlist(cell.name, 0.001)
    for name, region in regs.items():
        engine.register(region, name)
        engine.connect(region)
    for a, b in [
        ("M0", "SDN"),
        ("M0", "SDP"),
        ("M0", "NTAP"),
        ("M0", "PTAP"),
        ("M0G", "POLY"),
        ("M0G", "M0"),
        ("V0", "M0G"),
        ("V0", "M0"),
        ("V0", "M1"),
    ]:
        engine.connect(regs[a], regs[b])
    texts = k.Texts(cell.begin_shapes_rec(layout.layer(*pc.LABELS["M1"])))
    engine.register(texts, "M1_TEXT")
    engine.connect(texts, regs["M1"])
    engine.extract_netlist()
    circuit = engine.netlist().circuit_by_name(cell.name)
    if circuit is None:
        raise ValueError("No actual hard connectivity circuit")
    nets = []
    clusters = {}
    for net in circuit.each_net():
        geom = {
            n: [pc.shape(p) for p in engine.shapes_of_net(net, r).each()] for n, r in regs.items()
        }
        geom = {n: v for n, v in geom.items() if v}
        row = {"id": "hard-" + identify(geom), "geometry": geom, "labels": []}
        nets.append(row)
        clusters[net.cluster_id] = row
    it = cell.begin_shapes_rec(layout.layer(*pc.LABELS["M1"]))
    while not it.at_end():
        if it.shape().is_text():
            t = it.shape().text.transformed(it.trans())
            net = engine.probe_net(regs["M1"], k.DPoint(t.x * 0.001, t.y * 0.001))
            if net:
                clusters[net.cluster_id]["labels"].append(t.string)
        it.next()
    for n in nets:
        n["labels"] = sorted(set(n["labels"]))
    errors = [e.message for e in engine.each_log_entry()]
    if errors:
        raise ValueError("Native hard-network extraction log: " + repr(errors))
    return nets


def matching_networks(k, nets, materials):
    found = []
    for net in nets:
        if any(
            not (region & k.Region(polygon(k, p))).is_empty()
            for name, region in materials.items()
            for p in net["geometry"].get(name, [])
        ):
            found.append(net)
    return found


def run(request, deck_path):
    required = {
        "schema",
        "layout_path",
        "top_cell",
        "macro_cell",
        "reference_cdl_path",
        "signal_port_map",
        "body_port_map",
    }
    if (
        not isinstance(request, dict)
        or set(request) != required
        or request["schema"] != "frc.svt_assembly.v1"
    ):
        raise ValueError(
            "Exact versioned assembly request required; caller approval fields are not accepted"
        )
    for key in ("layout_path", "reference_cdl_path"):
        p = Path(request[key])
        if not p.is_absolute() or not p.is_file():
            raise ValueError("Explicit actual input file required")
        if p.stat().st_size > 64 * 1024 * 1024:
            raise ValueError("Bounded input size exceeded")
    if request["macro_cell"] != "SYN_INV":
        raise ValueError("Only synthetic single-finger INV profile supported")
    if set(request["signal_port_map"]) != {"I", "VDD", "VSS", "ZN"} or set(
        request["body_port_map"]
    ) != {"VNW", "VPW"}:
        raise ValueError("Complete explicit signal and body boundary bindings required")
    if any(
        not isinstance(v, str) or not v
        for m in ("signal_port_map", "body_port_map")
        for v in request[m].values()
    ):
        raise ValueError("Exact nonempty assembly net names required")
    pc, hb, k = dependencies()
    pins = {
        name: {"path": request[name], "sha256": sha(request[name])}
        for name in ("layout_path", "reference_cdl_path")
    }
    pins["synthetic_profile"] = {"path": str(deck_path), "sha256": sha(deck_path)}
    layout = k.Layout()
    layout.read(request["layout_path"])
    cell = layout.cell(request["top_cell"])
    if cell is None or cell not in list(layout.top_cells()) or abs(layout.dbu - 0.001) > 1e-12:
        raise ValueError("Exact TOP and 1 nm grid required")
    count = 0
    for layer in layout.layer_indices():
        it = cell.begin_shapes_rec(layer)
        while not it.at_end():
            count += 1
            if count > 100000:
                raise ValueError("Recursive shape capacity exceeded; no partial result")
            it.next()
    body = hb.audit(Path(request["layout_path"]), request["top_cell"], sha(deck_path))
    local = pc.extract(Path(request["layout_path"]), request["macro_cell"], True, "SVT")
    ref = pc.reference(Path(request["reference_cdl_path"]), request["macro_cell"], "SVT")
    comparison = pc.compare(local, ref)
    nets = hard_networks(layout, cell, pc, k)
    localnets = {n["id"]: n for n in local["nets"]}
    occurrences = {}
    it = cell.begin_shapes_rec(layout.layer(*pc.MAP["GT"]))
    while not it.at_end():
        if it.cell().name == request["macro_cell"]:
            trans = it.trans()
            if abs(trans.mag - 1) > 1e-12 or trans.angle not in (0, 90, 180, 270):
                raise ValueError("Only unit-scale orthogonal hierarchy supported")
            path = []
            parent = cell
            for e in it.path():
                # Native instance identity, not just placement: coincident copies
                # must remain distinct even when all transform fields are equal.
                ordinal = next(
                    (i for i, inst in enumerate(parent.each_inst()) if inst == e.inst()), None
                )
                if ordinal is None:
                    raise ValueError("Native instance identity unavailable")
                child = layout.cell(e.cell_inst().cell_index)
                path.append(
                    {
                        "cell": child.name,
                        "parent_cell": parent.name,
                        "instance_ordinal": ordinal,
                        "member_transform": str(e.specific_cplx_trans()),
                        "array_ia": e.ia(),
                        "array_ib": e.ib(),
                    }
                )
                parent = child
            ident = identify({"path": path, "top_transform": str(trans)})
            occurrences[ident] = {"path": path, "trans": trans}
        it.next()
    if not occurrences or len(occurrences) > 64:
        raise ValueError("Selected macro occurrence count outside bounded domain")
    findings = []
    rows = []
    matched_body = set()
    used_nets = set()
    for issue in comparison["issues"]:
        if issue["kind"] != "local_body_bias_unverified":
            findings.append({"stage": "macro", **issue})
    expected_by_model = {d["model"]: d for d in ref["devices"]}
    for oid, occurrence in sorted(occurrences.items()):
        trans = occurrence["trans"]
        for dev in local["devices"]:
            gate = polygon(k, dev["geometry"]["gate"]).transformed(trans)
            candidates = [
                (i, d)
                for i, d in enumerate(body["devices"])
                if d["model_candidate"] == dev["model"]
                and (k.Region(gate) ^ k.Region(polygon(k, d["gate_geometry"]))).is_empty()
            ]
            if len(candidates) != 1 or candidates[0][0] in matched_body:
                raise ValueError("Nonunique instance/gate-to-body association")
            bi, physical = candidates[0]
            matched_body.add(bi)
            expected = expected_by_model[dev["model"]]
            terminals = {}
            for terminal in ("D", "G", "S"):
                ln = localnets[dev["terminals"][terminal]]
                materials = {}
                for name in ("POLY",) if terminal == "G" else ("SDN", "SDP"):
                    rr = k.Region()
                    for p in ln["geometry"].get(name, []):
                        rr.insert(polygon(k, p).transformed(trans))
                    if not rr.is_empty():
                        materials[name] = rr
                actual = matching_networks(k, nets, materials)
                target = request["signal_port_map"][expected["terminals"][terminal]]
                match = len(actual) == 1 and actual[0]["labels"] == [target]
                terminals[terminal] = {
                    "expected_net": target,
                    "actual_networks": [{"id": n["id"], "labels": n["labels"]} for n in actual],
                    "match": match,
                }
                used_nets.update(n["id"] for n in actual)
            well = next(w for w in body["wells"] if w["well_id"] == physical["well_id"])
            contacted = {}
            for contact in well["contacts"]:
                if not contact["reaches_M1"] or not contact["subcontact_trigger"]:
                    continue
                layer = "NTAP" if well["kind"] == "NW" else "PTAP"
                for n in matching_networks(
                    k, nets, {layer: k.Region(polygon(k, contact["geometry"]))}
                ):
                    contacted[n["id"]] = n
            target = request["body_port_map"][expected["terminals"]["B"]]
            actual = list(contacted.values())
            body_match = (
                physical["physical_bias_unambiguous"]
                and len(actual) == 1
                and actual[0]["labels"] == [target]
            )
            terminals["B"] = {
                "expected_net": target,
                "actual_networks": [{"id": n["id"], "labels": n["labels"]} for n in actual],
                "match": body_match,
                "well_id": well["well_id"],
                "tap_contacts": well["contacts"],
                "body_text_used_as_contact": False,
            }
            used_nets.update(contacted)
            params = {
                "L_nm": {
                    "expected": expected["L_nm"],
                    "actual": dev["L_nm"],
                    "match": abs(expected["L_nm"] - dev["L_nm"]) < 1e-6,
                },
                "nfin": {
                    "expected": expected["nfin"],
                    "actual": dev["nfin"],
                    "match": expected["nfin"] == dev["nfin"],
                },
            }
            row = {
                "instance_id": oid,
                "instance_path": occurrence["path"],
                "macro_cell": request["macro_cell"],
                "reference_device": expected["name"],
                "model": dev["model"],
                "top_gate_geometry": pc.shape(gate),
                "terminals": terminals,
                "parameters": params,
            }
            rows.append(row)
            for t, data in terminals.items():
                if not data["match"]:
                    findings.append(
                        {
                            "kind": "assembly_terminal_difference",
                            "instance_id": oid,
                            "device": expected["name"],
                            "terminal": t,
                        }
                    )
            for name, data in params.items():
                if not data["match"]:
                    findings.append(
                        {
                            "kind": "actual_parameter_difference",
                            "instance_id": oid,
                            "device": expected["name"],
                            "parameter": name,
                        }
                    )
    if len(matched_body) != len(body["devices"]):
        raise ValueError("Unselected devices exist; no default skipping")
    names = {}
    for net in nets:
        for label in net["labels"]:
            names.setdefault(label, []).append(net["id"])
        if len(net["labels"]) > 1:
            findings.append(
                {"kind": "shorted_actual_named_nets", "network": net["id"], "labels": net["labels"]}
            )
        if not net["labels"] and net["id"] not in used_nets:
            findings.append(
                {
                    "kind": "unexplained_assembly_cluster",
                    "network": net["id"],
                    "geometry": net["geometry"],
                }
            )
    for name, ids in names.items():
        if len(ids) > 1:
            findings.append(
                {"kind": "same_name_disconnected_hard_networks", "label": name, "network_ids": ids}
            )
    if (
        sha(request["layout_path"]) != pins["layout_path"]["sha256"]
        or sha(request["reference_cdl_path"]) != pins["reference_cdl_path"]["sha256"]
        or sha(deck_path) != pins["synthetic_profile"]["sha256"]
    ):
        raise ValueError("Source changed during computation")
    dependencies()
    return {
        "status": "completed_with_findings" if findings else "research_completed_no_findings",
        "scope": "bounded synthetic INV plus tap assemblies; explicit boundary maps, not general hierarchical LVS",
        "inputs": pins,
        "recipe_implementation_sha256": {
            "assembly": sha(Path(__file__)),
            "device": sha(Path(pc.__file__)),
            "body": sha(Path(hb.__file__)),
        },
        "request_sha256": identify(request),
        "top_cell": request["top_cell"],
        "occurrences": len(occurrences),
        "devices": rows,
        "hard_networks": nets,
        "findings": findings,
        "all_signal_terminals_match": all(
            d["terminals"][t]["match"] for d in rows for t in ("D", "G", "S")
        ),
        "all_actual_body_biases_match": all(d["terminals"]["B"]["match"] for d in rows),
        "all_L_and_nfin_match": all(p["match"] for d in rows for p in d["parameters"].values()),
        "electrical_model_qualified": False,
        "voltage_propagation_implemented": False,
        "foundry_reference_equivalence_qualified": False,
        "production_identity_confirmed": False,
        "whole_design_signoff": False,
    }
