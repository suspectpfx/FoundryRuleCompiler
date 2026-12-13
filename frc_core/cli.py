"""CLI and one-request JSON Agent interface; no model-generated code execution."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .io import fresh_directory, loads, read_json, resolve, sha256, write_json


def capabilities():
    from .geometry_runtime import BACKENDS, default_scope, supported_operations

    return {
        "schema": "frc.core.capabilities.v1",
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
        "actions": [
            "compile",
            "check",
            "demo",
            "selftest",
            "doctor",
            "prepare_pdf",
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
    out = fresh_directory(output)
    if plan["status"] == "blocked":
        result = dict(
            plan,
            executions=[],
            candidate_violation_count=0,
            actual_geometry_recomputed=False,
            reason="Every declared requirement must compile before running this submission",
        )
        write_json(out / "checking-plan.json", plan)
        publish(out, result)
        return result
    limits = submission.get("limits", {})
    if not isinstance(limits, dict) or set(limits) - {"work_limit", "output_limit", "max_polygons"}:
        raise ValueError("Unknown execution limit")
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
    write_json(out / "checking-plan.json", plan)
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
        raise ValueError("Agent request requires action/input/output fields")
    action = request.get("action")
    data = request.get("input", {})
    base = Path(base or Path.cwd())
    if action == "capabilities":
        return capabilities()
    if action == "compile":
        from .rules import compile_rules

        return compile_rules(data)
    if action in ("check", "demo", "selftest", "doctor", "prepare_pdf") and not isinstance(
        request.get("output"), str
    ):
        raise ValueError("New output directory required")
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
    if action == "read_pages":
        from .provider import read_pages

        return read_pages(data)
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
    raise ValueError("Unknown Agent action; no implicit pass")


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="frc-core", description="Read explicit rules and measure actual GDS/OASIS geometry"
    )
    p.add_argument("--version", action="version", version=__version__)
    s = p.add_subparsers(dest="command", required=True)
    s.add_parser("capabilities")
    s.add_parser("agent", help="one JSON request on stdin, one JSON response on stdout")
    for name in ("demo", "selftest"):
        a = s.add_parser(name)
        a.add_argument("--out", required=True)
    a = s.add_parser("doctor")
    a.add_argument("--out", required=True)
    a.add_argument("--quarantine-metadata", action="store_true")
    for name, flag in (
        ("check", "submission"),
        ("compile", "rules"),
        ("read-pages", "request"),
        ("compare-devices", "request"),
        ("compare-voltages", "request"),
        ("antenna", "request"),
        ("antenna-compare", "request"),
        ("svt-assembly", "request"),
    ):
        a = s.add_parser(name)
        a.add_argument("--" + flag, required=True)
        a.add_argument("--out", required=name == "check")
    a = s.add_parser("prepare-pdf")
    a.add_argument("--pdf", required=True)
    a.add_argument("--pages", required=True)
    a.add_argument("--out", required=True)
    args = p.parse_args(argv)
    try:
        if args.command == "agent":
            request = loads(sys.stdin.read(32 * 1024 * 1024 + 1))
            base = Path.cwd()
            if request.get("action") == "read_pages":
                raise ValueError("Use read-pages with a locally reviewed provider request")
        elif args.command == "capabilities":
            request = {"action": "capabilities"}
            base = Path.cwd()
        elif args.command in ("demo", "selftest"):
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
        result = dispatch(request, base)
        if (
            args.command
            not in ("check", "demo", "selftest", "doctor", "prepare-pdf", "agent", "capabilities")
            and args.out
        ):
            output = Path(args.out)
            if output.exists() or output.is_symlink():
                raise ValueError("Existing output file will not be overwritten")
            write_json(output, result)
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
