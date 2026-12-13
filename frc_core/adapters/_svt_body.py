"""Trace synthetic well contacts independently of hard wiring."""

import hashlib
import json

import klayout.db as k

from ._svt_device import LABELS, MAP, materials, sha, shape


def audit(path, top, deck_sha256):
    layout = k.Layout()
    layout.read(str(path))
    cell = layout.cell(top)
    if cell is None or abs(layout.dbu - 0.001) > 1e-12:
        raise ValueError("Exact top and nm grid required")

    def provenance(pair, material):
        rows = []
        it = cell.begin_shapes_rec(layout.layer(*pair))
        while not it.at_end():
            s = it.shape()
            if s.is_box() or s.is_polygon() or s.is_path():
                polygon = s.polygon.transformed(it.trans())
                if not (k.Region(polygon) & material).is_empty():
                    rows.append(
                        {
                            "cell": it.cell().name,
                            "top_transform": str(it.trans()),
                            "path": [
                                {
                                    "cell": layout.cell(e.cell_inst().cell_index).name,
                                    "member_transform": str(e.specific_cplx_trans()),
                                    "array_ia": e.ia(),
                                    "array_ib": e.ib(),
                                }
                                for e in it.path()
                            ],
                            "original_layer_datatype": list(pair),
                            "top_geometry": shape(polygon),
                        }
                    )
            it.next()
        return rows

    layers = materials(layout, cell, k)
    nw, pw, ntap, ptap = (layers[n] for n in ("NW", "PWELL", "NTAP", "PTAP"))
    regs = {n: layers[n] for n in ("NTAP", "PTAP", "M0", "M0G", "V0", "M1")}
    engine = k.LayoutToNetlist(top, 0.001)
    for n, v in regs.items():
        engine.register(v, n)
        engine.connect(v)
    for a, b in [
        ("NTAP", "M0"),
        ("PTAP", "M0"),
        ("M0", "M0G"),
        ("M0", "V0"),
        ("M0G", "V0"),
        ("V0", "M1"),
    ]:
        engine.connect(regs[a], regs[b])
    texts = k.Texts(cell.begin_shapes_rec(layout.layer(*LABELS["M1"])))
    engine.register(texts, "M1_TEXT")
    engine.connect(regs["M1"], texts)
    engine.extract_netlist()
    logs = [entry.message for entry in engine.each_log_entry()]
    if logs:
        raise ValueError("Physical tap extraction log: " + repr(logs))
    circuit = engine.netlist().circuit_by_name(top)
    if circuit is None:
        raise ValueError("Native connectivity empty")
    labels = {}
    it = cell.begin_shapes_rec(layout.layer(*LABELS["M1"]))
    while not it.at_end():
        s = it.shape()
        if s.is_text():
            t = s.text.transformed(it.trans())
            n = engine.probe_net(regs["M1"], k.DPoint(t.x * 0.001, t.y * 0.001))
            if n:
                labels.setdefault(n.cluster_id, set()).add(t.string)
        it.next()
    trigger = regs["M0"].interacting(regs["V0"]) | regs["M0"].interacting(regs["M0G"])
    wells = []
    for name, region, tap in [("NW", nw, ntap), ("PWELL", pw, ptap)]:
        for well in region.each():
            material = k.Region(well)
            contacts = []
            for contact in (tap & material).each():
                box = contact.bbox()
                net = engine.probe_net(
                    regs["NTAP" if name == "NW" else "PTAP"],
                    k.DPoint((box.left + box.right) * 0.0005, (box.bottom + box.top) * 0.0005),
                )
                reaches = bool(net) and not engine.shapes_of_net(net, regs["M1"]).is_empty()
                triggered = not (k.Region(contact) & trigger).is_empty()
                contacts.append(
                    {
                        "geometry": shape(contact),
                        "provenance": provenance(
                            MAP["NTAP" if name == "NW" else "PTAP"], k.Region(contact)
                        ),
                        "native_metal_cluster_id": net.cluster_id if net else None,
                        "metal_labels": sorted(labels.get(net.cluster_id, set())) if net else [],
                        "subcontact_trigger": triggered,
                        "reaches_M1": reaches,
                    }
                )
            good = [c for c in contacts if c["subcontact_trigger"] and c["reaches_M1"]]
            clusters = sorted({c["native_metal_cluster_id"] for c in good})
            names = sorted({n for c in good for n in c["metal_labels"]})
            ident = (
                name
                + "-"
                + hashlib.sha256(json.dumps(shape(well), sort_keys=True).encode()).hexdigest()[:24]
            )
            wells.append(
                {
                    "well_id": ident,
                    "kind": name,
                    "geometry": shape(well),
                    "contacts": contacts,
                    "bias_native_metal_clusters": clusters,
                    "bias_labels": names,
                    "unambiguous_physical_bias": len(clusters) == 1 and len(names) == 1,
                    "synthetic_only": True,
                }
            )
    devices = []
    for family, material, wellkind in [("toy_nmos", "GN", "PWELL"), ("toy_pmos", "GP", "NW")]:
        gates = layers[material]
        for gate in gates.each():
            g = k.Region(gate)
            candidates = []
            for w in wells:
                shp = w["geometry"]
                p = k.Polygon([k.Point(*v) for v in shp["hull_nm"]])
                for hole in shp["holes_nm"]:
                    p.insert_hole([k.Point(*v) for v in hole])
                if w["kind"] == wellkind and (g - k.Region(p)).is_empty():
                    candidates.append(w)
            if len(candidates) != 1:
                raise ValueError("Ambiguous actual body well")
            w = candidates[0]
            devices.append(
                {
                    "model_candidate": family,
                    "gate_geometry": shape(gate),
                    "gate_provenance": provenance(MAP["GT"], g),
                    "well_id": w["well_id"],
                    "bias_labels": w["bias_labels"],
                    "bias_native_metal_clusters": w["bias_native_metal_clusters"],
                    "physical_bias_unambiguous": w["unambiguous_physical_bias"],
                    "synthetic_only": True,
                }
            )
    instances = []
    for inst in cell.each_inst():
        instances.append({"cell": layout.cell(inst.cell_index).name, "transform": str(inst.trans)})
    return {
        "top": top,
        "layout_sha256": sha(path),
        "profile_sha256": deck_sha256,
        "instances": instances,
        "wells": wells,
        "devices": devices,
        "all_devices_have_unambiguous_tap_bias": bool(devices)
        and all(d["physical_bias_unambiguous"] for d in devices),
        "synthetic_only": True,
        "process_approved": False,
        "whole_design_signoff": False,
    }
