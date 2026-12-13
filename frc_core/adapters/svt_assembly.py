"""Synthetic inverter assembly. Only the published teaching profile is accepted."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

PROFILE = "SYNTHETIC_INV_V1"
MACRO = "SYN_INV"
MATCHED_DECK_SHA256 = hashlib.sha256(b"FRC synthetic inverter v1").hexdigest()
MAX_INPUT_BYTES = 64 * 1024 * 1024


class ConfigurationError(ValueError):
    """Actual process inputs do not match this bounded extraction recipe."""


def _sha(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def _file(value, digest=None):
    if not isinstance(value, str) or not value:
        raise ConfigurationError("An explicit original input file path is required")
    path = Path(value)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ConfigurationError("Input must be an absolute, regular, non-symlinked file")
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise ConfigurationError("Original input exceeds the 64 MiB supported profile")
    pin = {"path": str(path.resolve()), "sha256": _sha(path)}
    if digest is not None:
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ConfigurationError("An exact lowercase SHA-256 input identity is required")
        if pin["sha256"] != digest:
            raise ConfigurationError("Original input SHA-256 differs from its declared identity")
    return pin


def _bindings(value, names, label):
    if not isinstance(value, dict) or set(value) != names:
        raise ConfigurationError("Complete explicit " + label + " bindings are required")
    if any(not isinstance(v, str) or not v.strip() for v in value.values()):
        raise ConfigurationError("Unknown or empty " + label + " network identity")
    return dict(value)


def _prepare(request):
    if not isinstance(request, dict):
        raise ConfigurationError("An explicit assembly input object is required")
    if not isinstance(request.get("process_profile"), dict):
        raise ConfigurationError(
            "process_profile_not_configured: supply synthetic profile token and reference CDL identities"
        )
    required = {
        "layout_path",
        "top_cell",
        "macro_cell",
        "signal_port_map",
        "body_port_map",
        "process_profile",
    }
    if not required <= set(request) or set(request) - required - {"schema", "layout_sha256"}:
        raise ConfigurationError(
            "Complete assembly inputs required; caller approval fields are not accepted"
        )
    if "schema" in request and request["schema"] != "frc.core.svt_assembly_request.v1":
        raise ConfigurationError("Unsupported assembly request schema")
    profile = request["process_profile"]
    if set(profile) != {
        "profile",
        "deck_path",
        "deck_sha256",
        "reference_cdl_path",
        "reference_cdl_sha256",
    }:
        raise ConfigurationError(
            "Explicit matching profile, profile token, and reference CDL identities are required"
        )
    if profile["profile"] != PROFILE or request["macro_cell"] != MACRO:
        raise ConfigurationError("Only the SYNTHETIC_INV_V1 extraction recipe is supported")
    if not isinstance(request["top_cell"], str) or not request["top_cell"].strip():
        raise ConfigurationError("A selected actual TOP cell is required")
    if not all(isinstance(profile[k], str) for k in ("deck_sha256", "reference_cdl_sha256")):
        raise ConfigurationError("Both SHA-256 identities must be strings")
    deck = _file(profile["deck_path"], profile["deck_sha256"])
    if deck["sha256"] != MATCHED_DECK_SHA256:
        raise ConfigurationError(
            "Profile bytes are not paired with this extraction recipe; no inferred process compatibility"
        )
    reference = _file(profile["reference_cdl_path"], profile["reference_cdl_sha256"])
    layout = _file(request["layout_path"], request.get("layout_sha256"))
    signal = _bindings(request["signal_port_map"], {"I", "VDD", "VSS", "ZN"}, "signal boundary")
    body = _bindings(request["body_port_map"], {"VNW", "VPW"}, "physical body boundary")
    from ._svt_device import reference as parse_reference

    ref = parse_reference(Path(reference["path"]), MACRO, "SVT")
    if set(ref["ports"]) != {"I", "VDD", "VSS", "ZN", "VNW", "VPW"}:
        raise ConfigurationError(
            "Original reference ports do not match the configured INV/body recipe"
        )
    if any(
        not math.isfinite(d["L_nm"]) or d["L_nm"] <= 0 or d["nfin"] <= 0 for d in ref["devices"]
    ):
        raise ConfigurationError("Reference device dimensions and FIN counts must be positive")
    native = {
        "schema": "frc.svt_assembly.v1",
        "layout_path": layout["path"],
        "top_cell": request["top_cell"],
        "macro_cell": MACRO,
        "reference_cdl_path": reference["path"],
        "signal_port_map": signal,
        "body_port_map": body,
    }
    return native, {"layout": layout, "deck": deck, "reference_cdl": reference}


def _verify_result(result):
    if not isinstance(result, dict) or result.get("status") not in {
        "completed_with_findings",
        "research_completed_no_findings",
    }:
        raise ConfigurationError("Native extraction did not return a completed supported result")
    occurrences = result.get("occurrences")
    devices = result.get("devices")
    if (
        type(occurrences) is not int
        or not 1 <= occurrences <= 64
        or not isinstance(devices, list)
        or len(devices) != 2 * occurrences
    ):
        raise ConfigurationError("Missing or incomplete actual device occurrence results")
    if not isinstance(result.get("hard_networks"), list) or not result["hard_networks"]:
        raise ConfigurationError("Actual hard-network extraction is absent")
    if not isinstance(result.get("findings"), list):
        raise ConfigurationError("Native extraction findings are absent")
    for row in devices:
        if (
            not isinstance(row, dict)
            or row.get("model") not in {"toy_nmos", "toy_pmos"}
            or not isinstance(row.get("instance_id"), str)
            or not row["instance_id"]
            or not isinstance(row.get("top_gate_geometry"), dict)
        ):
            raise ConfigurationError("Incomplete actual device identity or gate geometry")
        if not isinstance(row.get("terminals"), dict) or set(row["terminals"]) != {
            "D",
            "G",
            "S",
            "B",
        }:
            raise ConfigurationError("Incomplete actual D/G/S/B results")
        for terminal in row["terminals"].values():
            if (
                not isinstance(terminal, dict)
                or type(terminal.get("match")) is not bool
                or not isinstance(terminal.get("actual_networks"), list)
            ):
                raise ConfigurationError("Invalid actual terminal/network comparison")
        if not isinstance(row.get("parameters"), dict) or set(row["parameters"]) != {
            "L_nm",
            "nfin",
        }:
            raise ConfigurationError("Incomplete actual geometric parameter results")
        if any(type(p.get("match")) is not bool for p in row["parameters"].values()):
            raise ConfigurationError("Invalid geometric parameter comparison")
    aggregate = {
        "all_signal_terminals_match": all(
            row["terminals"][t]["match"] for row in devices for t in ("D", "G", "S")
        ),
        "all_actual_body_biases_match": all(row["terminals"]["B"]["match"] for row in devices),
        "all_L_and_nfin_match": all(
            p["match"] for row in devices for p in row["parameters"].values()
        ),
    }
    if any(result.get(key) is not value for key, value in aggregate.items()):
        raise ConfigurationError("Native aggregate differs from actual device/terminal comparisons")
    if result["status"] == "research_completed_no_findings" and (
        result["findings"] or not all(aggregate.values())
    ):
        raise ConfigurationError("No-findings result conflicts with its actual comparisons")


def check(request: dict) -> dict:
    """Compare actual INV/tap assembly geometry using synthetic inputs.

    Missing process material returns ``status=blocked``. No configured path or
    input assertion can create process qualification or production acceptance.
    """
    try:
        native, pins = _prepare(request)
        from ._svt_assembly_engine import run

        result = run(native, Path(pins["deck"]["path"]))
        _verify_result(result)
        for pin in pins.values():
            _file(pin["path"], pin["sha256"])
        result.update(
            {
                "schema": "frc.core.svt_assembly_result.v1",
                "configured_profile": PROFILE,
                "process_inputs": pins,
                "recipe_compatibility_checked": True,
                "source_semantics_approved": False,
                "process_qualified": False,
                "electrical_model_qualified": False,
                "production_identity_confirmed": False,
                "foundry_reference_equivalence_qualified": False,
                "whole_design_signoff": False,
            }
        )
        return result
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OSError,
        RuntimeError,
        ImportError,
    ) as error:
        return {
            "schema": "frc.core.svt_assembly_result.v1",
            "status": "blocked",
            "reason": str(error),
            "configured_profile": PROFILE,
            "process_qualified": False,
            "electrical_model_qualified": False,
            "production_identity_confirmed": False,
            "foundry_reference_equivalence_qualified": False,
            "whole_design_signoff": False,
        }
