"""Exact, bounded three-valued candidate semantics; no process execution authority.

Fields are explicit typed observations, not inferred nets, layers or regions.
Strong-Kleene Boolean evaluation never coerces missing observations to False.
"""

import re
from fractions import Fraction

from .core import FRCError

OPS = {"gte", "gt", "lte", "lt", "eq", "ne"}
UNITS = {"nm", "nm2", "ratio", "bool"}


def number(value):
    if type(value) is int:
        if abs(value) > 10**100:
            raise FRCError("Number outside bounded model")
        return Fraction(value)
    if (
        not isinstance(value, str)
        or len(value) > 120
        or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+|/[0-9]+)?", value)
    ):
        raise FRCError("Exact numeric observations require an integer or decimal/rational string")
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise FRCError("Invalid exact number") from exc
    if abs(result.numerator) > 10**120 or result.denominator > 10**120:
        raise FRCError("Number outside bounded model")
    return result


def validate(rule):
    if (
        not isinstance(rule, dict)
        or set(rule) != {"schema", "fields", "applicability", "requirement"}
        or rule["schema"] != "frc.conditional_candidate.v1"
    ):
        raise FRCError("Invalid conditional candidate contract")
    fields = rule["fields"]
    if not isinstance(fields, dict) or not 1 <= len(fields) <= 64:
        raise FRCError("Invalid field declarations")
    if any(
        not isinstance(k, str)
        or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,99}", k)
        or not isinstance(v, str)
        or v not in UNITS
        for k, v in fields.items()
    ):
        raise FRCError("Unknown field type or invalid name")
    count = 0

    def node(expr, depth):
        nonlocal count
        count += 1
        if depth > 24 or count > 512 or not isinstance(expr, dict):
            raise FRCError("Expression exceeds bounds or is not an object")
        if set(expr) in ({"all"}, {"any"}):
            children = next(iter(expr.values()))
            if not isinstance(children, list) or not 1 <= len(children) <= 64:
                raise FRCError("Boolean group must contain bounded nonempty children")
            for child in children:
                node(child, depth + 1)
        elif set(expr) == {"not"}:
            node(expr["not"], depth + 1)
        elif set(expr) == {"bool_field"}:
            if not isinstance(expr["bool_field"], str) or fields.get(expr["bool_field"]) != "bool":
                raise FRCError("Boolean predicate requires a declared boolean")
        elif set(expr) == {"compare", "field", "unit", "value"}:
            if (
                not isinstance(expr["compare"], str)
                or expr["compare"] not in OPS
                or not isinstance(expr["field"], str)
                or expr["field"] not in fields
                or fields[expr["field"]] == "bool"
                or fields[expr["field"]] != expr["unit"]
            ):
                raise FRCError("Unknown comparison, field or mismatched dimension")
            number(expr["value"])
        else:
            raise FRCError("Unknown node members; conditions cannot be silently discarded")

    node(rule["applicability"], 0)
    node(rule["requirement"], 0)
    return fields


def evaluate(rule, observations):
    fields = validate(rule)
    if not isinstance(observations, dict) or not set(observations) <= set(fields):
        raise FRCError("Unknown observation fields")
    values = {}
    for key, kind in fields.items():
        value = observations.get(key)
        if value is None:
            values[key] = None
        elif kind == "bool":
            if type(value) is not bool:
                raise FRCError("Boolean observations cannot be coerced")
            values[key] = value
        else:
            if (
                not isinstance(value, dict)
                or set(value) != {"value", "unit"}
                or value["unit"] != kind
            ):
                raise FRCError("Observation dimension mismatch")
            values[key] = number(value["value"])

    def node(expr):
        if "all" in expr or "any" in expr:
            op = "all" if "all" in expr else "any"
            children = [node(e) for e in expr[op]]
            if op == "all":
                return False if False in children else None if None in children else True
            return True if True in children else None if None in children else False
        if "not" in expr:
            value = node(expr["not"])
            return None if value is None else not value
        if "bool_field" in expr:
            return values[expr["bool_field"]]
        left = values[expr["field"]]
        if left is None:
            return None
        right = number(expr["value"])
        return {
            "gte": left >= right,
            "gt": left > right,
            "lte": left <= right,
            "lt": left < right,
            "eq": left == right,
            "ne": left != right,
        }[expr["compare"]]

    applicability = node(rule["applicability"])
    requirement = node(rule["requirement"])
    state = (
        "not_applicable"
        if applicability is False
        else "unknown"
        if applicability is None or requirement is None
        else "satisfies_candidate"
        if requirement
        else "violates_candidate"
    )
    return {
        "state": state,
        "applicability": applicability,
        "requirement": requirement,
        "missing_observation_fields": sorted(k for k, v in values.items() if v is None),
        "execution_scope": "candidate_predicate_over_supplied_observations",
        "process_authorized": False,
        "whole_design_signoff": False,
    }
