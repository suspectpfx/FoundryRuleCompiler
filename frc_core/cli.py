"""Command-line interface and single-request JSON protocol."""

import argparse
import json
import sys
from pathlib import Path

from . import __title__, __version__
from .io import fresh_directory, loads, read_json, resolve, sha256, write_json


def capabilities():
    from .geometry_runtime import BACKENDS, default_scope, supported_operations

    return {
        "schema": "frc.core.capabilities.v1",
        "name": __title__,
        "version": __version__,
        "geometry_operations": supported_operations(),
        "backends": BACKENDS,
        "operation_scopes": {op: default_scope(op) for op in supported_operations()},
        "inputs": [
            "GDSII",
            "OASIS",
            "explicit TOP",
            "explicit layer mapping",
            "versioned rule fields or explicit programs",
        ],
        "cli_only": ["read_pages"],
        "backend_scopes": {
            backend: {op: default_scope(op, backend=backend) for op in ops}
            for backend, ops in BACKENDS.items()
        },
        "actions": [
            "capabilities",
            "init",
            "verify",
            "compare_spacing",
            "compile",
            "check",
            "demo",
            "selftest",
            "doctor",
            "prepare_pdf",
            "reconcile",
            "compare_devices",
            "compare_voltages",
            "antenna",
            "antenna_compare",
            "svt_assembly",
        ],
        "limits": {
            "coordinate_grid_nm": 1,
            "max_polygons": 250000,
            "max_programs": 10000,
            "max_output_rows_per_program": 1000000,
        },
        "source_proposals_are_not_approved_rules": True,
        "arbitrary_model_code_execution": False,
        "generic_device_extraction": False,
        "automatic_voltage_propagation": False,
        "full_manual_qualified": False,
        "process_qualified": False,
        "whole_design_signoff": False,
    }


def check(submission, base, output):
    from .geometry_runtime import check_programs, digest
    from .reports import publish
    from .rules import compile_rules

    fields = {"schema", "layout", "top_cell", "layer_mapping", "rules", "rules_path", "limits"}
    if (
        not isinstance(submission, dict)
        or set(submission) - fields
        or submission.get("schema") != "frc.core.submission.v1"
    ):
        raise ValueError("Versioned submission with known fields required")
    if ("rules" in submission) == ("rules_path" in submission):
        raise ValueError("Choose exactly one rules or rules_path")
    layout = submission.get("layout")
    if (
        not isinstance(layout, dict)
        or set(layout) - {"path", "sha256"}
        or not isinstance(layout.get("path"), str)
    ):
        raise ValueError("Explicit layout path required")
    path = resolve(layout["path"], base)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Regular layout file required")
    actual = sha256(path)
    if "sha256" in layout and layout["sha256"] != actual:
        raise ValueError("Layout SHA256 mismatch")
    document = (
        submission.get("rules")
        if "rules" in submission
        else read_json(resolve(submission["rules_path"], base))
    )
    plan = compile_rules(document)
    if not isinstance(submission.get("top_cell"), str) or not submission["top_cell"].strip():
        raise ValueError("A root cell name is required")
    if not isinstance(submission.get("layer_mapping"), dict) or not submission["layer_mapping"]:
        raise ValueError("A layer mapping is required")
    limits = submission.get("limits", {})
    if not isinstance(limits, dict) or set(limits) - {"work_limit", "output_limit", "max_polygons"}:
        raise ValueError("Unknown execution limit")
    out = fresh_directory(output)
    write_json(out / "checking-plan.json", plan)
    if plan["status"] == "blocked":
        result = dict(
            plan,
            executions=[],
            candidate_violation_count=0,
            actual_geometry_recomputed=False,
            reason="Every declared requirement must compile before running this submission",
        )
        publish(out, result)
        return result
    result = check_programs(
        path,
        submission.get("top_cell"),
        submission.get("layer_mapping"),
        plan["programs"],
        **limits,
    )
    result.update(
        coverage=plan["coverage"],
        declared_requirements=plan["declared_requirements"],
        compiled_requirements=plan["compiled_requirements"],
        rules_sha256=digest(document),
        source_semantics_validated_by_this_call=False,
        core_version=__version__,
    )
    result["input_binding"] = {
        "layout_sha256": actual,
        "top_cell": submission["top_cell"],
        "mapping_sha256": digest(submission["layer_mapping"]),
        "rules_sha256": digest(document),
    }
    if sha256(path) != actual:
        raise ValueError("Layout changed during check")
    publish(
        out,
        result,
        layout_path=path,
        top=submission["top_cell"],
        mapping=submission["layer_mapping"],
    )
    return result


def demo(output):
    import klayout.db as k

    from .geometry_runtime import example_program

    out = fresh_directory(output)
    ly = k.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("TOP")
    leaf = ly.create_cell("TWO_WINDOWS")
    for box in (
        (0, 0, 1300, 100),
        (0, 600, 1300, 700),
        (0, 100, 300, 600),
        (500, 100, 900, 600),
        (1100, 100, 1300, 600),
    ):
        leaf.shapes(ly.layer(1, 0)).insert(k.Box(*box))
    top.insert(k.CellInstArray(leaf.cell_index(), k.Trans(3000, 5000)))
    for suffix in ("gds", "oas"):
        ly.write(str(out / f"demo.{suffix}"))
    program = dict(
        example_program(),
        rule_id="SYN.VOID",
        operation="void_area",
        source={
            "kind": "synthetic",
            "text": "Each enclosed void in FILM must have area >= 200000 nm2.",
        },
        occurrence_id="synthetic-per-void-example",
    )
    rules = {"schema": "frc.core.programs.v1", "programs": [program]}
    write_json(out / "rules.json", rules)
    submission = {
        "schema": "frc.core.submission.v1",
        "layout": {"path": "demo.gds", "sha256": sha256(out / "demo.gds")},
        "top_cell": "TOP",
        "layer_mapping": {"FILM": [1, 0]},
        "rules_path": "rules.json",
    }
    write_json(out / "submission.json", submission)
    result = check(submission, out, out / "findings")
    oasis = dict(submission, layout={"path": "demo.oas", "sha256": sha256(out / "demo.oas")})
    write_json(out / "submission-oasis.json", oasis)
    other = check(oasis, out, out / "oasis-findings")

    def signatures(run):
        return sorted(
            (r["state"], int(r["measurement"]["value"]), sorted(r["objects"][0]["hull_nm"]))
            for r in run["executions"][0]["results"]
        )

    if other["programs_failed"] or signatures(result) != signatures(other):
        raise AssertionError("The two formats disagree on void shape, area or verdict")
    if result["candidate_violation_count"] != 2 or result["programs_failed"]:
        raise AssertionError("Demo must locate both separate 100000 nm2 voids")
    return {
        "status": "demo_completed",
        "formats_compared": ["GDSII", "OASIS"],
        "output": str(out),
        "findings": 2,
        "result": str(out / "findings/result.json"),
        "report": str(out / "findings/report.html"),
        "synthetic_example": True,
        "whole_design_signoff": False,
    }


def dispatch(request, base=None):
    if not isinstance(request, dict) or set(request) - {"action", "input", "output"}:
        raise ValueError("Expected action, input and optional output")
    action = request.get("action")
    data = request.get("input", {})
    base = Path(base or Path.cwd())
    if action in {"init", "demo", "verify", "selftest", "capabilities"} and data != {}:
        raise ValueError("This action accepts no input fields")
    if action == "capabilities":
        return capabilities()
    if action == "verify":
        from .verification import verify

        return verify()
    if action == "compile":
        from .rules import compile_rules

        return compile_rules(data)
    if action in (
        "check",
        "demo",
        "selftest",
        "doctor",
        "prepare_pdf",
        "init",
        "reconcile",
        "compare_spacing",
    ):
        if not isinstance(request.get("output"), str) or not request["output"].strip():
            raise ValueError("New output directory required")
    if action == "init":
        from .workspace import initialize

        return initialize(resolve(request["output"], base))
    if action == "compare_spacing":
        from .spacing_diff import compare_spacing

        return compare_spacing(data, base, resolve(request["output"], base))
    if action == "reconcile":
        from .review import reconcile

        return reconcile(data, base, resolve(request["output"], base))
    if action == "doctor":
        from .environment import doctor

        if not isinstance(data, dict) or set(data) - {"quarantine_metadata"}:
            raise ValueError("Unknown environment option")
        return doctor(resolve(request["output"], base), data.get("quarantine_metadata", False))
    if action == "check":
        return check(data, base, resolve(request["output"], base))
    if action == "demo":
        return demo(resolve(request["output"], base))
    if action == "selftest":
        from .geometry_runtime import selftest

        output = resolve(request["output"], base)
        answer = selftest(output)
        write_json(output / "selftest.json", answer)
        return answer
    if action == "prepare_pdf":
        from .pdf_source import prepare_pdf

        return prepare_pdf(
            resolve(data["pdf_path"], base), resolve(request["output"], base), data["pages"]
        )
    if action == "compare_devices":
        from .electrical import compare_devices

        return compare_devices(data["actual"], data["expected"], data["policy"])
    if action == "compare_voltages":
        from .electrical import compare_voltages

        return compare_voltages(data["scenarios"], data["limits"])
    if action in ("antenna", "antenna_compare"):
        from .antenna import check as antenna_check
        from .antenna import compare_klayout

        return (antenna_check if action == "antenna" else compare_klayout)(
            resolve(data["layout_path"], base), data["top_cell"], data["ir"]
        )
    if action == "svt_assembly":
        from .adapters.svt_assembly import check as svt_check

        return svt_check(data)
    raise ValueError("Unknown JSON action")


def main(argv=None):
    p = argparse.ArgumentParser(
        prog=__title__, description="Compile design rules and check GDSII or OASIS layouts."
    )
    p.add_argument("--version", action="version", version=f"{__title__} {__version__}")
    s = p.add_subparsers(dest="command", required=True)
    s.add_parser("capabilities", help="List operations, backend scopes and limits")
    s.add_parser("verify", help="Verify spacing thresholds and indexed edge searches")
    s.add_parser("agent", help="Read a JSON request from stdin and write the result to stdout")
    for name, description in (
        ("init", "Create a sample project with layouts and rule files"),
        ("demo", "Compare individual voids in GDSII and OASIS"),
        ("selftest", "Check geometry boundaries and rejection paths"),
    ):
        a = s.add_parser(name, help=description)
        a.add_argument("--out", required=True, metavar="DIR", help="New output directory")
    a = s.add_parser("doctor", help="Inspect KLayout plugin metadata")
    a.add_argument("--out", required=True, metavar="DIR", help="New output directory")
    a.add_argument("--quarantine-metadata", action="store_true")
    for name, flag, description in (
        ("check", "submission", "Measure a layout and write reports"),
        ("compile", "rules", "Validate a rule document and print its execution plan"),
        ("reconcile", "request", "Compare a saved response with a PDF and reviewed rules"),
        ("read-pages", "request", "Submit approved pages to a configured endpoint"),
        ("compare-spacing", "request", "Find and replay differences between spacing rules"),
        ("compare-devices", "request", "Compare device records and terminal connections"),
        ("compare-voltages", "request", "Check voltage limits within each scenario"),
        ("antenna", "request", "Check conductor ratios by etch stage"),
        ("antenna-compare", "request", "Compare antenna markers with KLayout"),
        ("svt-assembly", "request", "Check synthetic inverter and tap connectivity"),
    ):
        a = s.add_parser(name, help=description, description=description)
        a.add_argument("--" + flag, required=True, metavar="FILE", help="Input JSON")
        directory = name in ("check", "reconcile", "compare-spacing")
        a.add_argument(
            "--out",
            required=directory,
            metavar="DIR" if directory else "FILE",
            help="New output directory" if directory else "Write JSON to a new file",
        )
    a = s.add_parser("prepare-pdf", help="Extract selected physical pages locally")
    a.add_argument("--pdf", required=True)
    a.add_argument("--pages", required=True)
    a.add_argument("--out", required=True, metavar="DIR", help="New output directory")
    args = p.parse_args(argv)
    try:
        if args.command == "agent":
            request = loads(sys.stdin.read(32 * 1024 * 1024 + 1))
            base = Path.cwd()
            if request.get("action") == "read_pages":
                raise ValueError("Use read-pages with a locally reviewed provider request")
        elif args.command in ("capabilities", "verify"):
            request = {"action": args.command}
            base = Path.cwd()
        elif args.command in ("demo", "selftest", "init"):
            request = {"action": args.command, "output": args.out}
            base = Path.cwd()
        elif args.command == "doctor":
            request = {
                "action": "doctor",
                "input": {"quarantine_metadata": args.quarantine_metadata},
                "output": args.out,
            }
            base = Path.cwd()
        elif args.command == "prepare-pdf":
            request = {
                "action": "prepare_pdf",
                "input": {"pdf_path": args.pdf, "pages": [int(x) for x in args.pages.split(",")]},
                "output": args.out,
            }
            base = Path.cwd()
        else:
            name = (
                "submission"
                if args.command == "check"
                else "rules"
                if args.command == "compile"
                else "request"
            )
            source = Path(getattr(args, name)).absolute()
            base = source.parent
            request = {"action": args.command.replace("-", "_"), "input": read_json(source)}
            if args.out:
                request["output"] = str(Path(args.out).absolute())
        destination = None
        if args.command not in (
            "init",
            "check",
            "demo",
            "selftest",
            "doctor",
            "prepare-pdf",
            "reconcile",
            "compare-spacing",
        ) and getattr(args, "out", None):
            destination = Path(args.out)
            if destination.exists() or destination.is_symlink() or not destination.parent.is_dir():
                raise ValueError("Choose a new file in an existing output directory")
        if args.command == "read-pages":
            from .provider import read_pages

            result = read_pages(request["input"])
        else:
            result = dispatch(request, base)
        if destination is not None:
            with destination.open("x", encoding="utf8") as stream:
                json.dump(
                    result, stream, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True
                )
                stream.write("\n")
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        if result.get("status") == "blocked" or result.get("passed") is False:
            return 2
        if (
            result.get("candidate_violation_count", 0) > 0
            or result.get("violations", 0) > 0
            or result.get("status") == "completed_with_findings"
        ):
            return 1
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {
                    "schema": "frc.core.error.v1",
                    "status": "blocked",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "whole_design_signoff": False,
                },
                ensure_ascii=False,
                allow_nan=False,
            )
        )
        return 2
