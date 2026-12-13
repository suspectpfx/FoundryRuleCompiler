"""Build a toy inverter and test its terminal and well connections on a 1 nm grid."""

import argparse
import hashlib
import json
from pathlib import Path

import klayout.db as k

from frc_core.adapters import svt_assembly
from frc_core.adapters._svt_device import LABELS, MAP

REFERENCE = """ .subckt SYN_INV I VDD VSS ZN VNW VPW
MN ZN I VSS VPW toy_nmos l=20n nf=1 nfin=2 mr=1
MP ZN I VDD VNW toy_pmos l=20n nf=1 nfin=2 mr=1
.ends SYN_INV
""".lstrip()


def generate(out, *, disconnect=False, fmt="gds"):
    out = Path(out).absolute()
    out.mkdir(parents=True, exist_ok=False)
    ly = k.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("TOP")
    inv = ly.create_cell("SYN_INV")

    def box(layer, *xy):
        inv.shapes(ly.layer(*MAP[layer])).insert(k.Box(*xy))

    def label(layer, text, x, y):
        inv.shapes(ly.layer(*LABELS[layer])).insert(k.Text(text, k.Trans(x, y)))

    box("NW", -150, 190, 240, 350)
    box("GT", 90, -20, 110, 320)
    for y, polarity, body, supply, tap in (
        (0, "SN", "VPW", "VSS", "PTAP"),
        (240, "SP", "VNW", "VDD", "NTAP"),
    ):
        box("AA", 0, y, 200, y + 60)
        box(polarity, 0, y, 200, y + 60)
        for dy in (10, 40):
            box("FIN", 0, y + dy, 200, y + dy + 10)
        box(tap, -110, y + 15, -80, y + 45)
        label("NW" if y else "PWELL", body, -50, y + 30)
        box("M0", -60 if disconnect and not y else -100, y + 20, 40, y + 40)
        box("M0", 160, y + 20, 180, y + 40)
        for x in (30, 170):
            box("V0", x - 5, y + 25, x + 5, y + 35)
        box("M1", 0, y + 20, 50, y + 40)
        label("M1", supply, 30, y + 30)
    box("M1", 160, 20, 180, 280)
    label("M1", "ZN", 170, 150)
    box("M0G", 90, 125, 110, 155)
    box("V0", 95, 135, 105, 145)
    box("M1", 85, 130, 115, 150)
    label("M1", "I", 100, 140)
    top.insert(k.CellInstArray(inv.cell_index(), k.Trans(1000, 500)))
    layout = out / ("inverter." + fmt)
    ly.write(str(layout))
    token = out / "teaching-profile.txt"
    token.write_bytes(b"FRC synthetic inverter v1")
    netlist = out / "inverter.cdl"
    netlist.write_bytes(REFERENCE.encode())

    def sha(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    request = dict(
        layout_path=str(layout),
        layout_sha256=sha(layout),
        top_cell="TOP",
        macro_cell=inv.name,
        signal_port_map={name: name for name in ("VDD", "VSS", "ZN", "I")},
        body_port_map={"VNW": "VDD", "VPW": "VSS"},
        process_profile=dict(
            profile=svt_assembly.PROFILE,
            deck_path=str(token),
            deck_sha256=sha(token),
            reference_cdl_path=str(netlist),
            reference_cdl_sha256=sha(netlist),
        ),
    )
    (out / "request.json").write_text(json.dumps(request, indent=2))
    return request


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True)
    p.add_argument("--disconnect", action="store_true", help="Break the substrate tap contact")
    args = p.parse_args()
    result = svt_assembly.check(generate(args.out, disconnect=args.disconnect))
    print(json.dumps(result, indent=2))
    raise SystemExit(2 if result["status"] == "blocked" else int(bool(result["findings"])))
