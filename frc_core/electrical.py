"""Portable comparison of explicit extracted devices and simultaneous voltages.

This module does not infer a process model, extract a body from a label, or infer
safe limits from a nominal supply.  Every comparison consumes a complete,
identity-mapped record and a declared comparison policy.
"""

from decimal import Decimal, InvalidOperation, localcontext
from functools import wraps


class Rejected(ValueError):
    """Input is incomplete, ambiguous, unsupported, or outside the capacity."""


_DEVICE_KEYS = {"object_id", "instance_path", "model", "terminals", "parameters", "parameter_units"}
_POLICY_KEYS = {
    "dimension_relative_tolerance",
    "integer_parameters",
    "dimension_parameters",
    "source_drain_symmetric",
    "terminal_names",
}
_UNITS = {
    "m": ("length", Decimal(1)),
    "um": ("length", Decimal("1e-6")),
    "nm": ("length", Decimal("1e-9")),
    "m2": ("area", Decimal(1)),
    "um2": ("area", Decimal("1e-12")),
    "nm2": ("area", Decimal("1e-18")),
    "count": ("count", Decimal(1)),
}


def _exact(function):
    """Keep bounded decimal inputs exact across scaling and limit comparisons."""

    @wraps(function)
    def wrapped(*args, **kwargs):
        with localcontext() as context:
            context.prec = 512
            return function(*args, **kwargs)

    return wrapped


def quantity(value):
    """Read a finite decimal string without silent float conversion."""
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise Rejected("Quantity must be a finite decimal string with an explicit field unit")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise Rejected("Invalid decimal quantity") from exc
    if not result.is_finite() or abs(result.adjusted()) > 100:
        raise Rejected("Non-finite or out-of-range decimal quantity")
    return result


def _names(values, description, allow_empty=False):
    if not isinstance(values, list) or (not values and not allow_empty):
        raise Rejected(description + " must be an explicit list")
    if any(not isinstance(v, str) or not v.strip() for v in values) or len(set(values)) != len(
        values
    ):
        raise Rejected(description + " contains a missing or duplicate name")
    return set(values)


def _policy(policy):
    if not isinstance(policy, dict) or set(policy) != _POLICY_KEYS:
        raise Rejected("Complete explicit device comparison policy required")
    tolerance = quantity(policy["dimension_relative_tolerance"])
    if not 0 <= tolerance <= Decimal("0.01"):
        raise Rejected("Relative tolerance must be between 0 and 0.01")
    integers = _names(policy["integer_parameters"], "Integer parameters", True)
    dimensions = _names(policy["dimension_parameters"], "Dimension parameters", True)
    if integers & dimensions:
        raise Rejected("Integer and dimension parameter domains overlap")
    terminals = _names(policy["terminal_names"], "Terminal names")
    if len(terminals) < 2:
        raise Rejected("At least two explicit terminal names are required")
    if type(policy["source_drain_symmetric"]) is not bool:
        raise Rejected("Explicit Boolean source/drain symmetry required")
    if policy["source_drain_symmetric"] and not {"S", "D"} <= terminals:
        raise Rejected("Source/drain symmetry requires actual S and D terminals")
    return tolerance, integers, dimensions, terminals


@_exact
def _record(record, policy_data):
    if not isinstance(record, dict) or set(record) != _DEVICE_KEYS:
        raise Rejected("Complete extracted device record required")
    for name in ("object_id", "instance_path", "model"):
        if not isinstance(record[name], str) or not record[name].strip():
            raise Rejected("Device object, instance and model identities must be explicit")
    _, integers, dimensions, terminals = policy_data
    if not isinstance(record["terminals"], dict) or set(record["terminals"]) != terminals:
        raise Rejected("Missing or extra extracted terminal")
    if any(not isinstance(net, str) or not net.strip() for net in record["terminals"].values()):
        raise Rejected("Unknown or missing terminal net")
    parameters = integers | dimensions
    if not isinstance(record["parameters"], dict) or set(record["parameters"]) != parameters:
        raise Rejected("Missing or extra model parameter")
    if (
        not isinstance(record["parameter_units"], dict)
        or set(record["parameter_units"]) != parameters
    ):
        raise Rejected("Per-parameter units required")
    normalized = {}
    for name in sorted(parameters):
        unit = record["parameter_units"][name]
        if not isinstance(unit, str) or unit not in _UNITS:
            raise Rejected("Unknown parameter unit: " + str(unit))
        dimension, scale = _UNITS[unit]
        if (name in integers) != (dimension == "count"):
            raise Rejected("Integer/dimension unit mismatch")
        value = quantity(record["parameters"][name])
        if value <= 0:
            raise Rejected("Nonpositive model dimension or count")
        if name in integers and value != value.to_integral_value():
            raise Rejected("Fractional integer model parameter")
        normalized[name] = (dimension, value * scale)
    return normalized


@_exact
def compare_device(actual, expected, policy):
    """Compare one already-extracted device, including its actual body net."""
    profile = _policy(policy)
    an, en = _record(actual, profile), _record(expected, profile)
    tolerance, integers, _, _ = profile
    differences = []
    for name in ("object_id", "instance_path", "model"):
        if actual[name] != expected[name]:
            differences.append(name)
    same = actual["terminals"] == expected["terminals"]
    swapped = False
    if not same and policy["source_drain_symmetric"]:
        candidate = dict(actual["terminals"])
        candidate["S"], candidate["D"] = candidate["D"], candidate["S"]
        same = candidate == expected["terminals"]
        swapped = same
    if not same:
        differences.append("terminal_net_mapping")
    for name in sorted(an):
        adimension, avalue = an[name]
        edimension, evalue = en[name]
        if adimension != edimension:
            raise Rejected("Parameter dimension mismatch: " + name)
        if (name in integers and avalue != evalue) or (
            name not in integers and abs(avalue - evalue) > tolerance * abs(evalue)
        ):
            differences.append(name)
    return {
        "object_id": expected["object_id"],
        "instance_path": expected["instance_path"],
        "matched": not differences,
        "differences": differences,
        "source_drain_swap_used": swapped,
        "device_extraction_qualified": False,
        "process_qualified": False,
        "whole_design_signoff": False,
    }


def compare_devices(actual, expected, policy):
    """Compare complete lists by exact (instance_path, object_id), never by count.

    Missing and extra devices are reported as differences. Invalid or duplicate
    records are rejected instead of being silently discarded.
    """
    profile = _policy(policy)
    for records in (actual, expected):
        if not isinstance(records, list) or not records or len(records) > 100000:
            raise Rejected("Nonempty device lists of at most 100000 records required")

    def index(records):
        found = {}
        for record in records:
            _record(record, profile)
            key = (record["instance_path"], record["object_id"])
            if key in found:
                raise Rejected("Duplicate extracted device identity")
            found[key] = record
        return found

    left, right = index(actual), index(expected)
    missing = [{"instance_path": p, "object_id": o} for p, o in sorted(right.keys() - left.keys())]
    extra = [{"instance_path": p, "object_id": o} for p, o in sorted(left.keys() - right.keys())]
    comparisons = [
        compare_device(left[key], right[key], policy) for key in sorted(left.keys() & right.keys())
    ]
    matched = not missing and not extra and all(row["matched"] for row in comparisons)
    return {
        "schema": "frc.device_comparison.v1",
        "status": "completed" if matched else "completed_with_findings",
        "matched": matched,
        "actual_devices": len(actual),
        "expected_devices": len(expected),
        "missing_devices": missing,
        "extra_devices": extra,
        "device_comparisons": comparisons,
        "device_extraction_qualified": False,
        "process_qualified": False,
        "whole_design_signoff": False,
        "scope": "Comparison of already-extracted, identity-mapped records under the supplied policy; no physical extraction or foundry model qualification.",
    }


@_exact
def compare_voltages(scenarios, limits):
    """Check absolute voltage differences within explicitly simultaneous modes.

    Each scenario is {scenario_id, voltage_V:{net:decimal-string}}. Each limit is
    {limit_id, nets:[net1,net2], limit_V:decimal-string, operator:'>'|'>=',
    scenario_ids:[...]}. The operator is the condition that *reports* a finding.
    All selected nets and scenarios must be present. Limits and scenario legality
    remain supplied evidence, not approvals generated by this calculation.
    """
    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= 10000:
        raise Rejected("Nonempty bounded simultaneous scenario list required")
    if not isinstance(limits, list) or not 1 <= len(limits) <= 10000:
        raise Rejected("Nonempty explicit voltage limit list required")
    modes = {}
    for row in scenarios:
        if not isinstance(row, dict) or set(row) != {"scenario_id", "voltage_V"}:
            raise Rejected("Complete simultaneous voltage scenario required")
        name = row["scenario_id"]
        if not isinstance(name, str) or not name.strip() or name in modes:
            raise Rejected("Unique simultaneous scenario identity required")
        if not isinstance(row["voltage_V"], dict) or not row["voltage_V"]:
            raise Rejected("Explicit net voltage assignments required")
        values = {}
        for net, value in row["voltage_V"].items():
            if not isinstance(net, str) or not net.strip():
                raise Rejected("Actual net identity required")
            values[net] = quantity(value)
        modes[name] = values
    seen, rows, evaluated = set(), [], 0
    for limit in limits:
        keys = {"limit_id", "nets", "limit_V", "operator", "scenario_ids"}
        if not isinstance(limit, dict) or set(limit) != keys:
            raise Rejected("Complete model/scenario-specific limit declaration required")
        identity = limit["limit_id"]
        if not isinstance(identity, str) or not identity.strip() or identity in seen:
            raise Rejected("Unique limit identity required")
        seen.add(identity)
        nets = _names(limit["nets"], "Voltage pair")
        if len(nets) != 2:
            raise Rejected("Exactly two distinct actual net identities required")
        selected = _names(limit["scenario_ids"], "Selected simultaneous scenarios")
        if not selected <= set(modes):
            raise Rejected("Unknown selected voltage scenario")
        threshold = quantity(limit["limit_V"])
        if threshold <= 0 or limit["operator"] not in (">", ">="):
            raise Rejected("Positive explicit limit and supported finding endpoint required")
        details = []
        for mode in limit["scenario_ids"]:
            evaluated += 1
            if evaluated > 100000:
                raise Rejected("Voltage comparison budget exceeded; no truncated pass")
            if not nets <= set(modes[mode]):
                raise Rejected("Missing net voltage in a selected simultaneous scenario")
            a, b = limit["nets"]
            delta = abs(modes[mode][a] - modes[mode][b])
            violation = delta > threshold if limit["operator"] == ">" else delta >= threshold
            details.append({"scenario_id": mode, "delta_V": str(delta), "violation": violation})
        rows.append(
            {
                "limit_id": identity,
                "nets": list(limit["nets"]),
                "limit_V": limit["limit_V"],
                "operator": limit["operator"],
                "same_scenario_max_delta_V": str(max(quantity(r["delta_V"]) for r in details)),
                "comparisons": details,
            }
        )
    findings = sum(r["violation"] for limit in rows for r in limit["comparisons"])
    return {
        "schema": "frc.voltage_comparison.v1",
        "status": "completed_with_findings" if findings else "completed",
        "limits": rows,
        "violations": findings,
        "evaluated_scenarios": evaluated,
        "voltage_propagation_implemented": False,
        "scenario_authorization_established": False,
        "safety_limits_qualified": False,
        "process_qualified": False,
        "whole_design_signoff": False,
        "scope": "Absolute net-pair stress using provided simultaneous voltages and explicit limits; no cross-mode extrema or inferred safety approvals.",
    }
