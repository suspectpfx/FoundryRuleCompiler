"""MOS extraction from a synthetic teaching stack with direct material inputs."""

import hashlib
import json
import re

TOP = "SYN_INV"
MAP = {
    name: (index, 0)
    for index, name in enumerate(
        ("AA", "GT", "FIN", "NW", "SN", "SP", "M0", "M0G", "V0", "M1", "NTAP", "PTAP"), 1
    )
}
LABELS = {"M1": (10, 1), "PWELL": (10, 2), "NW": (10, 3)}
FAMILIES = {"SVT": {"models": ("toy_nmos", "toy_pmos")}}


def materials(layout, cell, k):
    def region(pair):
        return k.Region(cell.begin_shapes_rec(layout.layer(*pair))).merged()

    for i in layout.layer_indices():
        info = layout.get_info(i)
        pair = (info.layer, info.datatype)
        if pair not in MAP.values() and not region(pair).is_empty():
            raise ValueError("Uninterpreted geometry outside synthetic teaching profile")
    r = {n: region(pair) for n, pair in MAP.items()}
    r["POLY"] = r["GT"].dup()
    r["PWELL"] = k.Region(cell.bbox().enlarged(100)) - r["NW"]
    active_n = r["AA"] & r["SN"]
    active_p = r["AA"] & r["SP"]
    if not (active_n & active_p).is_empty() or not (r["AA"] - (active_n | active_p)).is_empty():
        raise ValueError("Every active area must have one polarity")
    if not (active_n & r["NW"]).is_empty() or not (active_p - r["NW"]).is_empty():
        raise ValueError("Active polarity disagrees with the teaching well")
    for polarity, active in (("N", active_n), ("P", active_p)):
        r["G" + polarity] = active & r["GT"]
        r["SD" + polarity] = active - r["GT"]
    if not (r["NTAP"] - r["NW"]).is_empty() or not (r["PTAP"] & r["NW"]).is_empty():
        raise ValueError("Synthetic tap is outside its well")
    return r


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def shape(p):
    return {
        "hull_nm": [[v.x, v.y] for v in p.each_point_hull()],
        "holes_nm": [[[v.x, v.y] for v in p.each_point_hole(i)] for i in range(p.holes())],
    }


def reference(path, top, family="SVT"):
    # This adapter is intentionally restricted to an explicit MOS-only macro.
    matches = re.findall(
        r"(?ims)^\.subckt\s+"
        + re.escape(top)
        + r"\s+([^\n]+)\n(.*?)^\.ends\s+"
        + re.escape(top)
        + r"\s*$",
        path.read_text(),
    )
    if len(matches) != 1:
        raise ValueError("Unique exact reference top required")
    ports, body = matches[0]
    devices = []
    for line in body.splitlines():
        if not line.strip() or line.lstrip().startswith("*"):
            continue
        cols = line.split()
        if len(cols) < 7 or cols[0][0].upper() != "M":
            raise ValueError("Unsupported reference element")
        params = dict(t.split("=", 1) for t in cols[6:])
        if len(params) != len(cols) - 6:
            raise ValueError("Duplicate parameter")
        if set(params) != {"l", "nf", "nfin", "mr"}:
            raise ValueError("Unknown/missing MOS parameters")
        if not re.fullmatch(r"\d+(?:\.\d+)?n", params["l"]):
            raise ValueError("Explicit nanometre L required")
        if params["nf"] != "1" or params["mr"] != "1":
            raise ValueError("Multifinger/multiplicity outside isolated profile")
        devices.append(
            {
                "name": cols[0],
                "model": cols[5],
                "terminals": dict(zip(("D", "G", "S", "B"), cols[1:5])),
                "L_nm": float(params["l"][:-1]),
                "nfin": int(params["nfin"]),
                "nf": 1,
                "mr": 1,
            }
        )
    if (
        family not in FAMILIES
        or len(devices) != 2
        or {d["model"] for d in devices} != set(FAMILIES[family]["models"])
    ):
        raise ValueError("Only exact two devices in the declared supported VT family allowed")
    return {"top": top, "ports": ports.split(), "devices": devices}


def compare(extracted, ref):
    rows = []
    issues = list(extracted["issues"])
    nets = {n["id"]: n for n in extracted["nets"]}
    for expected in ref["devices"]:
        choices = [d for d in extracted["devices"] if d["model"] == expected["model"]]
        if len(choices) != 1:
            issues.append(
                {
                    "kind": "device_match_not_unique",
                    "reference": expected["name"],
                    "count": len(choices),
                }
            )
            continue
        got = choices[0]
        terms = {t: nets[n]["labels"] for t, n in got["terminals"].items()}
        checks = {t: terms[t] == [name] for t, name in expected["terminals"].items()}
        row = {
            "reference_device": expected["name"],
            "model": expected["model"],
            "layout_device": got["id"],
            "center_nm": got["center_nm"],
            "terminals": {
                t: {"expected": name, "actual": terms[t], "match": checks[t]}
                for t, name in expected["terminals"].items()
            },
            "L_nm": {
                "expected": expected["L_nm"],
                "actual": got["L_nm"],
                "match": abs(expected["L_nm"] - got["L_nm"]) < 1e-6,
            },
            "nfin": {
                "expected": expected["nfin"],
                "actual": got["nfin"],
                "match": expected["nfin"] == got["nfin"],
            },
            "nf": {
                "expected": 1,
                "actual_recognized_gate_count": 1,
                "profile": "single rectangular gate only",
            },
            "geometry": got["geometry"],
            "body": got["body"],
        }
        row["source_drain_unordered_match"] = sorted(terms["S"] + terms["D"]) == sorted(
            [expected["terminals"]["S"], expected["terminals"]["D"]]
        )
        row["exact_terminal_match"] = all(checks.values())
        if not row["exact_terminal_match"]:
            issues.append({"kind": "terminal_identity_difference", "reference": expected["name"]})
        if not row["L_nm"]["match"] or not row["nfin"]["match"]:
            issues.append({"kind": "geometric_parameter_difference", "reference": expected["name"]})
        if not got["body"]["full_assembly_bias_verified"]:
            issues.append(
                {
                    "kind": "local_body_bias_unverified",
                    "reference": expected["name"],
                    "classification": "macro boundary requires assembly evidence; not automatically design violation",
                }
            )
        rows.append(row)
    if len(extracted["devices"]) != len(ref["devices"]):
        issues.append({"kind": "extra_or_missing_devices"})
    used = {n for d in extracted["devices"] for n in d["terminals"].values()}
    netrows = []
    for net in extracted["nets"]:
        netrows.append(
            {
                **net,
                "used_by_device": net["id"] in used,
                "reference_port_match": len(net["labels"]) == 1
                and net["labels"][0] in ref["ports"],
            }
        )
        if not net["labels"] and net["id"] not in used:
            issues.append(
                {
                    "kind": "unexplained_geometry_cluster",
                    "net": net["id"],
                    "geometry": net["geometry"],
                }
            )
        if len(net["labels"]) > 1:
            issues.append({"kind": "shorted_named_nets", "labels": net["labels"]})
    labels = [n for net in extracted["nets"] for n in net["labels"]]
    for p in ref["ports"]:
        if labels.count(p) != 1:
            issues.append(
                {"kind": "missing_or_disconnected_port", "port": p, "count": labels.count(p)}
            )
    return {
        "device_comparison": rows,
        "network_comparison": netrows,
        "issues": issues,
        "all_exact_device_terminals_match": len(rows) == 2
        and all(r["exact_terminal_match"] for r in rows),
        "all_L_and_nfin_match": len(rows) == 2
        and all(r["L_nm"]["match"] and r["nfin"]["match"] for r in rows),
        "reference_net_ports": ref["ports"],
        "process_approved": False,
        "reference_lvs_pass": False,
        "whole_design_signoff": False,
        "status": "candidate_comparison_with_open_findings"
        if issues
        else "candidate_comparison_only",
    }


def extract(path, top, well_text, family="SVT"):
    import klayout.db as k

    if k.__version__ != "0.30.2":
        raise ValueError("Pinned KLayout 0.30.2 required")
    layout = k.Layout()
    layout.read(str(path))
    cell = layout.cell(top)
    if cell is None:
        raise ValueError("Requested top absent")
    if abs(layout.dbu - 0.001) > 1e-12:
        raise ValueError("Only exact 1nm database grid supported")
    if family not in FAMILIES:
        raise ValueError("Unsupported teaching profile")
    r = materials(layout, cell, k)
    if any(r[n].is_empty() for n in ("GN", "GP", "FIN", "SDN", "SDP", "NW", "M1")):
        raise ValueError("Synthetic gate or terminal material is missing")
    conductor = ["SDN", "SDP", "POLY", "M0", "M0G", "V0", "M1", "NW", "PWELL"]
    engine = k.LayoutToNetlist(top, 0.001)
    for n, v in r.items():
        engine.register(v, n)
    nmodel, pmodel = FAMILIES[family]["models"]
    ports = {}
    defs = {nmodel: ("GN", "SDN", "PWELL", "PTAP"), pmodel: ("GP", "SDP", "NW", "NTAP")}
    for model, (gate, sd, body, tap) in defs.items():
        port = k.Region()
        engine.register(port, "body_port_" + model)
        ports[model] = port
        engine.extract_devices(
            k.DeviceExtractorMOS4Transistor(model),
            {"G": r[gate], "SD": r[sd], "tG": r["POLY"], "W": r[body], "tB": port},
        )
    for n in conductor:
        engine.connect(r[n])
    for a, b in [
        ("M0", "SDN"),
        ("M0", "SDP"),
        ("M0G", "POLY"),
        ("M0G", "M0"),
        ("V0", "M0G"),
        ("V0", "M0"),
        ("V0", "M1"),
    ]:
        engine.connect(r[a], r[b])
    for model, (_, _, body, _) in defs.items():
        engine.connect(ports[model], r[body])
    bindings = [(LABELS[n], n) for n in (("M1", "PWELL", "NW") if well_text else ("M1",))]
    texts = []
    for pair, n in bindings:
        collection = k.Texts(cell.begin_shapes_rec(layout.layer(*pair)))
        texts.append(collection)
        engine.register(collection, n + "_TEXT")
        engine.connect(collection, r[n])
    engine.extract_netlist()
    circ = engine.netlist().circuit_by_name(top)
    if circ is None:
        raise ValueError("No extracted circuit")
    nets = []
    cluster = {}
    for net in circ.each_net():
        geom = {n: [shape(p) for p in engine.shapes_of_net(net, r[n]).each()] for n in conductor}
        geom = {n: v for n, v in geom.items() if v}
        ident = "net-" + hashlib.sha256(json.dumps(geom, sort_keys=True).encode()).hexdigest()[:24]
        cluster[net.cluster_id] = ident
        nets.append({"id": ident, "labels": [], "native_name": net.name, "geometry": geom})
    byid = {n["id"]: n for n in nets}
    # Attach each original text by a native network probe, preserving conflicts.
    for pair, n in bindings:
        iterator = cell.begin_shapes_rec(layout.layer(*pair))
        while not iterator.at_end():
            s = iterator.shape()
            if s.is_text():
                t = s.text.transformed(iterator.trans())
                probe = engine.probe_net(r[n], k.DPoint(t.x * 0.001, t.y * 0.001))
                if probe:
                    byid[cluster[probe.cluster_id]]["labels"].append(t.string)
            iterator.next()
    for n in nets:
        n["labels"] = sorted(set(n["labels"]))
    devices = []
    for d in circ.each_device():
        model = d.device_class().name
        gate, sd, body, tap = defs[model]
        pos = d.trans.disp
        gates = [
            p
            for p in r[gate].each()
            if p.bbox().contains(k.Point(round(pos.x * 1000), round(pos.y * 1000)))
        ]
        if len(gates) != 1 or not gates[0].is_box():
            raise ValueError("Nonunique/nonrectangular gate geometry")
        g = gates[0]
        box = g.bbox()
        fins = []
        for f in r["FIN"].each():
            if not (k.Region(f) & k.Region(g)).is_empty():
                fb = f.bbox()
                if not f.is_box() or fb.left > box.left or fb.right < box.right:
                    raise ValueError("Invalid full FIN crossing")
                fins.append(shape(f))
        terminals = {
            t.name: cluster[d.net_for_terminal(t.id()).cluster_id]
            for t in d.device_class().terminal_definitions()
        }
        devices.append(
            {
                "id": "device-" + str(d.id()),
                "model": model,
                "center_nm": [pos.x * 1000, pos.y * 1000],
                "L_nm": d.parameter(d.device_class().parameter_id("L")) * 1000,
                "nfin": len(fins),
                "terminals": terminals,
                "geometry": {"gate": shape(g), "crossing_fins": fins},
                "body": {
                    "well": body,
                    "physical_tap_present": not r[tap].is_empty(),
                    "tap_geometry": [shape(p) for p in r[tap].each()],
                    "port_text_attached": well_text,
                    "well_text_is_not_tap": True,
                    "full_assembly_bias_verified": False,
                },
            }
        )
    issues = [
        {"kind": "native_extraction_log", "message": e.message, "severity": str(e.severity)}
        for e in engine.each_log_entry()
    ]
    return {
        "devices": devices,
        "nets": nets,
        "issues": issues,
        "engine_version": k.__version__,
        "scope": "isolated INV "
        + family
        + " macro; body boundary text diagnostic, not full PDK LVS",
        "declared_VT_family": family,
        "profile_options": {"WELL_TEXT": well_text, "synthetic_only": True},
        "process_approved": False,
        "whole_design_signoff": False,
    }
