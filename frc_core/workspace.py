"""Generate a portable layout project from the installed distribution."""

from pathlib import Path

from .io import fresh_directory, read_json, sha256, write_json

SAMPLE_FILES = (
    "__init__.py",
    "inverter.py",
    "spacing.py",
    "study.py",
    "device-comparison.synthetic.json",
    "electrical.template.json",
    "provider.template.json",
    "compare.synthetic.json",
    "response.synthetic.json",
    "rules.synthetic.json",
    "submission.template.json",
)


def initialize(output):
    """Write relative input paths so the project can be moved before execution."""
    import klayout.db as k

    samples = Path(__file__).with_name("_samples")
    if not samples.is_dir():
        samples = Path(__file__).resolve().parents[1] / "examples"
    files = {name: (samples / name).read_bytes() for name in SAMPLE_FILES}
    root = fresh_directory(output)
    examples = root / "examples"
    examples.mkdir()
    for name, data in files.items():
        (examples / name).write_bytes(data)
    layout = k.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("TOP")
    layer = top.shapes(layout.layer(1, 0))
    layer.insert(k.Box(0, 0, 80, 300))
    layer.insert(k.Box(199, 100, 279, 400))
    design = root / "pair.gds"
    layout.write(str(design))
    request = read_json(examples / "submission.template.json")
    request.update(
        top_cell="TOP",
        layout={"path": design.name, "sha256": sha256(design)},
        rules_path="examples/rules.synthetic.json",
    )
    write_json(root / "submission.json", request)
    _antenna_project(root)
    return {
        "status": "completed",
        "submission": str(root / "submission.json"),
        "antenna_request": str(root / "antenna.json"),
        "expected_findings": 1,
        "expected_exit_code": 1,
    }


def _antenna_project(root):
    """Write one etch stage with a projected gate area of 100 nm²."""
    import klayout.db as k

    layout = k.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("ANTENNA")
    layers = {}
    for index, (name, kind, box) in enumerate(
        [
            ("GATE", "gate_poly", (0, 0, 10, 100)),
            ("ACTIVE", "active", (-10, 0, 20, 10)),
            ("CONTACT", "via", (0, 0, 10, 10)),
            ("WIRE", "low_ohmic", (0, 0, 101, 10)),
        ],
        1,
    ):
        top.shapes(layout.layer(index, 0)).insert(k.Box(*box))
        layers[name] = {"gds": [index, 0], "kind": kind}
    layout.write(str(root / "antenna.oas"))
    stage = dict(
        stage_id="WIRE_ETCH",
        conductors=["GATE", "CONTACT", "WIRE"],
        connections=[["GATE", "CONTACT"], ["CONTACT", "WIRE"]],
        charge_layers=["WIRE"],
        metric="area_ratio",
        thickness_nm="0",
        limit="10",
        operator=">",
        diode_model="none",
    )
    ir = dict(
        schema="frc.antenna_research_ir.v1",
        interpretation_id="PLANAR",
        layers=layers,
        gate_poly="GATE",
        gate_active="ACTIVE",
        gate_model="planar_projected_intersection_area",
        stages=[stage],
        unresolved=[],
        max_shapes=1000,
        max_pair_operations=10000,
    )
    write_json(root / "antenna.json", dict(layout_path="antenna.oas", top_cell=top.name, ir=ir))
