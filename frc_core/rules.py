"""Compile explicit rule fields into integer-grid measurement programs."""

import hashlib
import re
from copy import deepcopy
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

from .geometry_runtime import default_scope, digest, validate_program
from .io import decimal_token, sha256
from .pdf_source import extract_text

MAX_RULES = 10000
RULE_FIELDS = {
    "rule_id",
    "occurrence_id",
    "quantity",
    "targets",
    "constraint",
    "conditions",
    "exceptions",
    "unknown",
    "source",
}
UNITS = {
    "nm": ("length", Decimal(1)),
    "um": ("length", Decimal(1000)),
    "nm2": ("area", Decimal(1)),
    "um2": ("area", Decimal(1000000)),
}


def _identity(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError("Explicit nonempty " + label + " required")
    return value


def _list(value, label):
    if not isinstance(value, list) or len(value) > 1000:
        raise ValueError("Explicit bounded list required: " + label)
    return value


def _number(value, unit, dimension, *, positive=True):
    if not decimal_token(value):
        raise ValueError("Quantity must be an exact decimal string")
    if unit not in UNITS or UNITS[unit][0] != dimension:
        raise ValueError("Unknown unit or mismatched physical dimension")
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal quantity") from exc
    if (
        not number.is_finite()
        or number < 0
        or (positive and number == 0)
        or abs(number.adjusted()) > 30
    ):
        raise ValueError("Nonfinite, negative, zero or excessive quantity")
    with localcontext() as context:
        context.prec = 256
        converted = number * UNITS[unit][1]
    if converted != converted.to_integral_value() or converted > 10**12:
        raise ValueError("Quantity is off the declared integer nm/nm2 grid or over capacity")
    return int(converted)


def _source(source, documents, checked):
    if not isinstance(source, dict) or not {"kind", "text"} <= set(source):
        raise ValueError("Source kind and literal text required")
    _identity(source["kind"], "source kind")
    if (
        not isinstance(source["text"], str)
        or not source["text"].strip()
        or len(source["text"]) > 1000000
    ):
        raise ValueError("Bounded nonempty source text required")
    if source["kind"] == "synthetic":
        return {
            "kind": "synthetic",
            "text_sha256": hashlib.sha256(source["text"].encode()).hexdigest(),
            "quote_verified": False,
            "document_bytes_verified": False,
            "formal_approval": False,
        }
    if source["kind"] not in ("page_text", "rule_text", "manual_text"):
        raise ValueError(
            "Visual labels and interpretation proposals require source review before textual compilation"
        )
    sha = source.get("document_sha256")
    page = source.get("page")
    quote = source.get("quote")
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("Exact source document SHA256 required")
    if type(page) is not int or not 1 <= page <= 1000000:
        raise ValueError("Positive physical source page required")
    if (
        not isinstance(quote, str)
        or not quote.strip()
        or len(quote) > 100000
        or quote not in source["text"]
    ):
        raise ValueError("Source quote must occur verbatim in source text")
    verified = False
    text_bound = pdf_matched = False
    entry = documents.get(sha)
    if entry is not None:
        if not isinstance(entry, dict):
            raise ValueError("Source document record must be an object")
        if "path" in entry:
            path = Path(entry["path"])
            if (
                not path.is_absolute()
                or path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > 512 * 1024 * 1024
                or (sha not in checked and sha256(path) != sha)
            ):
                raise ValueError("Source document missing, over capacity or wrong SHA256")
            verified = True
            # Keep the cache within this compilation. A matching file hash and two
            # matching JSON strings alone do not bind text to a physical PDF page.
            cache = checked.setdefault(sha, {})
            if source["kind"] == "page_text":
                if page not in cache:
                    if len(cache) >= 32:
                        raise ValueError("At most 32 PDF pages per document")
                    cache[page] = extract_text(path, page, sha)
                if cache[page] != source["text"]:
                    raise ValueError("Source text differs from the physical PDF page")
                pdf_matched = True
        if "pages" in entry:
            pages = entry["pages"]
            if not isinstance(pages, list):
                raise ValueError("Source pages must be an explicit list")
            if any(
                not isinstance(p, dict) or type(p.get("page")) is not int or p["page"] < 1
                for p in pages
            ):
                raise ValueError("Registered pages require positive integer page numbers")
            if len({p["page"] for p in pages}) != len(pages):
                raise ValueError("Duplicate registered page number")
            matches = [p for p in pages if p["page"] == page]
            if len(matches) != 1 or matches[0].get("text") != source["text"]:
                raise ValueError("Source page text differs from the registered source document")
            text_bound = True
    return {
        "kind": source["kind"],
        "document_sha256": sha,
        "physical_page": page,
        "quote": quote,
        "text_sha256": hashlib.sha256(source["text"].encode()).hexdigest(),
        "quote_verified": True,
        "document_bytes_verified": verified,
        "registered_page_text_matched": text_bound,
        "pdf_page_text_verified": pdf_matched,
        "formal_approval": False,
    }


def _check_span(page, quote):
    """Reject cuts through units or condition clauses in the same sentence."""
    quote = quote.strip()
    start = page.index(quote)
    end = start + len(quote)
    if page.find(quote, start + 1) >= 0:
        raise ValueError("Ambiguous page quotation. Include a unique rule identifier")
    if (start and page[start - 1].isalnum() and quote[0].isalnum()) or (
        end < len(page) and (page[end].isalnum() or page[end] in "_/^")
    ):
        raise ValueError("The quotation cuts through a source token")
    # A line wrap is not a sentence boundary. Limit context to this assertion.
    split = r"[.!?](?=\s|$)"
    before = re.split(split, page[:start])[-1]
    after = (
        ""
        if quote.endswith((".", "?", "!")) and (end == len(page) or page[end].isspace())
        else re.split(split, page[end:], maxsplit=1)[0]
    )
    if re.search(
        r"\b(?:PRL|if|when|unless|except|provided|where|otherwise|only|without|not|parallel\s+run\s+length)\b|[<>≤≥=]",
        before + " " + after,
        re.I,
    ):
        raise ValueError("Quotation omits a condition or comparison in its source sentence")
    if re.search(r"\b(?:unless|except|otherwise|excluding)\b", quote, re.I):
        raise ValueError("An exception in the source requires separate review")


def _witness(source, constraint, conditions, quantity):
    """Conservative lexical check, not a claim that text semantics are approved."""
    if source["kind"] == "synthetic":
        return
    if source["kind"] == "page_text":
        _check_span(source["text"], source["quote"])
    text = source["quote"].replace("μ", "u").replace("µ", "u").replace("²", "2")
    text = text.replace("≥", ">=").replace("≤", "<=")

    # Each literal PRL comparison needs its own declared condition.
    guards = re.findall(r"\bPRL\s*(?:>=|<=|>|<|=)", text, flags=re.I)
    mentions = re.findall(r"\b(?:PRL|parallel\s+run\s+length)\b", text, flags=re.I)
    if len(guards) != len(conditions) or len(mentions) != len(guards):
        raise ValueError("Quoted PRL comparisons differ from declared conditions")

    def witnessed(item, prefix=""):
        # Bind each comparator to its own decimal token and complete unit.
        # A PRL guard cannot double as the minimum-spacing witness.
        token = (
            r"(?<![<>=!])"
            + re.escape(item["operator"])
            + r"\s*"
            + re.escape(item["value"])
            + r"\s*"
            + re.escape(item["unit"])
            + r"(?![a-zA-Z0-9_/^]|[.]\d)"
        )
        if prefix:
            return bool(re.search(r"(?<![\w])" + re.escape(prefix) + r"\s*" + token, text, re.I))
        # Restrict automatic evidence matching to explicit English quantity labels.
        labels = {
            "width": r"width",
            "spacing": r"spacing|gap",
            "area": r"(?<!void )(?<!hole )(?<!window )area",
            "void_area": r"(?:void|hole|window)[ _]area",
        }
        normalized = " ".join(text.split())
        label = r"(?<![\w])(?:" + labels[quantity] + r")\s*:?[ ]*"
        return re.search(label + token, normalized, re.IGNORECASE) is not None

    if source["kind"] == "page_text" and quantity == "spacing":
        if len(re.findall(r"[<>]=?|=", text)) != 1 + len(conditions):
            raise ValueError(
                "Only one spacing minimum and one optional PRL comparison are supported"
            )
        if re.search(r"\b(?:not|without|or|provided|where|only)\b", text, re.I) or (
            re.search(r"\b(?:when|if)\b", text, re.I) and not conditions
        ):
            raise ValueError("Unsupported spacing qualifier requires manual review")
    if constraint["operator"] != "forbid":
        if not witnessed(constraint):
            raise ValueError(
                "Source must pair the measured quantity with its comparator, value and unit"
            )
    elif not re.search(r"\b(?:not\s+allowed|prohibited|forbid(?:den)?)\b|\u7981\u6b62", text, re.I):
        raise ValueError("Interaction prohibition not witnessed in source quote")
    for condition in conditions:
        if not witnessed(condition, condition["quantity"]):
            raise ValueError("Complete condition must be witnessed in the quoted source span")


def _compile_one(rule, documents, checked):
    if not isinstance(rule, dict) or set(rule) != RULE_FIELDS:
        raise ValueError("Rule fields must exactly match the explicit versioned rule schema")
    for key in ("rule_id", "occurrence_id"):
        _identity(rule[key], key)
    q = rule["quantity"]
    if q not in ("width", "spacing", "area", "void_area", "interaction"):
        raise ValueError("No qualified local compiler for this requirement quantity")
    targets = _list(rule["targets"], "targets")
    if (
        not 1 <= len(targets) <= 2
        or any(not isinstance(x, str) or not x for x in targets)
        or len(set(targets)) != len(targets)
    ):
        raise ValueError("One or two unique target layer names required")
    if q in ("width", "area", "void_area") and len(targets) != 1:
        raise ValueError("Exactly one measured material target required")
    conditions = _list(rule["conditions"], "conditions")
    if _list(rule["exceptions"], "exceptions"):
        raise ValueError(
            "Exception scope is not supported by this basic compiler; use a reviewed explicit program"
        )
    if _list(rule["unknown"], "unknown"):
        raise ValueError("Unresolved rule fields block compilation")
    c = rule["constraint"]
    if not isinstance(c, dict) or set(c) != {"operator", "value", "unit"}:
        raise ValueError("Complete constraint with operator, value and unit required")
    if q == "interaction":
        if (
            len(targets) != 2
            or c != {"operator": "forbid", "value": None, "unit": None}
            or conditions
        ):
            raise ValueError(
                "Interaction requires an explicit unconditional two-material prohibition"
            )
        threshold = None
        operator = "forbid"
    else:
        if c["operator"] != ">=":
            raise ValueError("Basic minimum compiler supports the inclusive >= operator only")
        threshold = _number(
            c["value"], c["unit"], "area" if q in ("area", "void_area") else "length"
        )
        operator = ">="
    prl = 0
    transform = None
    if conditions:
        if q != "spacing" or len(conditions) != 1:
            raise ValueError("Only a single explicit spacing PRL condition is supported")
        item = conditions[0]
        if (
            not isinstance(item, dict)
            or set(item) != {"quantity", "operator", "value", "unit"}
            or item["quantity"] != "PRL"
            or item["operator"] not in (">", ">=")
        ):
            raise ValueError("Unsupported condition quantity, combination or operator")
        endpoint = _number(item["value"], item["unit"], "length", positive=False)
        prl = endpoint if item["operator"] == ">" else endpoint - 1
        if item["operator"] == ">=":
            transform = {
                "source_operator": ">=",
                "source_endpoint_nm": endpoint,
                "execution_operator": ">",
                "execution_endpoint_nm": prl,
                "identity": "integer_PRL_ge_T_iff_PRL_gt_T_minus_1",
                "required_coordinate_grid_nm": 1,
            }
    evidence = _source(rule["source"], documents, checked)
    _witness(rule["source"], c, conditions, q)
    p = {
        "backend": "frc_source_batch_geometry_v1",
        "operation": q,
        "rule_id": rule["rule_id"],
        "occurrence_id": rule["occurrence_id"],
        "targets": targets,
        "threshold": threshold,
        "threshold_operator": operator,
        "prl_gt_nm": prl,
        "axes": ["X", "Y"],
        "scope_sha256": digest(default_scope(q)),
        "source": deepcopy(rule["source"]),
        "source_evidence": evidence,
        "compilation_scope": "explicit_basic_fields_on_bounded_integer_nm_geometry",
        "process_qualified": False,
        "whole_design_signoff": False,
    }
    if transform:
        p["condition_endpoint_transform"] = transform
    validate_program(p)
    return p, evidence


def compile_rules(document):
    """Compile explicit rule fields or validate an existing explicit-program plan.

    Every declared item is represented in coverage. A partially compiled plan is
    blocked and cannot be silently executed as the complete submitted rule set.
    """
    if not isinstance(document, dict) or document.get("schema") not in (
        "frc.core.rules.v1",
        "frc.core.programs.v1",
    ):
        raise ValueError("Explicit rules or programs versioned document required")
    explicit = document["schema"] == "frc.core.programs.v1"
    key = "programs" if explicit else "rules"
    if set(document) - {"schema", key, "source_documents", "unknown"} or key not in document:
        raise ValueError("Unexpected or missing rule-document fields")
    items = document[key]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_RULES:
        raise ValueError("Nonempty bounded declared requirement set required")
    documents = document.get("source_documents", {})
    if not isinstance(documents, dict):
        raise ValueError("source_documents must map document SHA256 to source records")
    global_unknown = _list(document.get("unknown", []), "document unknown")
    identities = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each requirement must be an object")
        identities.append(
            (
                _identity(item.get("occurrence_id"), "occurrence_id"),
                _identity(item.get("rule_id"), "rule_id"),
            )
        )
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate rule/occurrence identity")
    checked = {}
    programs = []
    coverage = []
    for index, item in enumerate(items):
        record = {
            "index": index,
            "rule_id": item["rule_id"],
            "occurrence_id": item["occurrence_id"],
            "program_indices": [],
            "unknown": deepcopy(item.get("unknown", [])),
            "source": deepcopy(item.get("source")),
            "formal_semantics_approved": False,
            "process_qualified": False,
        }
        try:
            if global_unknown:
                raise ValueError("Unresolved document-level source context blocks every item")
            if explicit:
                p = validate_program(item)
                if not isinstance(p.get("source"), dict) or not p["source"]:
                    raise ValueError(
                        "Explicit program requires retained source or synthetic provenance"
                    )
                if p["source"].get("kind"):
                    evidence = _source(p["source"], documents, checked)
                else:
                    evidence = {
                        "kind": "legacy_explicit_program_source",
                        "source_metadata_sha256": digest(p["source"]),
                        "document_bytes_verified": False,
                        "quote_verified": False,
                        "formal_approval": False,
                    }
                p["source_evidence"] = evidence
                if item.get("unknown"):
                    raise ValueError("Explicit program retains unresolved fields")
            else:
                p, evidence = _compile_one(item, documents, checked)
            record.update(
                state="locally_compiled_explicit_fields"
                if not explicit
                else "locally_validated_explicit_program",
                source_evidence=evidence,
                program_indices=[len(programs)],
                blockers=[],
            )
            programs.append(p)
        except (ValueError, TypeError, KeyError, InvalidOperation) as exc:
            record.update(state="blocked", blockers=[str(exc)])
        coverage.append(record)
    blocked = sum(x["state"] == "blocked" for x in coverage)
    return {
        "schema": "frc.core.plan.v1",
        "status": "blocked" if blocked else "explicit_plan_ready_for_bounded_checks",
        "programs": programs,
        "coverage": coverage,
        "declared_requirements": len(items),
        "compiled_requirements": len(items) - blocked,
        "blocked_requirements": blocked,
        "all_declared_requirements_compiled": blocked == 0,
        "unknown": deepcopy(global_unknown),
        "source_document_bindings": list(documents),
        "semantics_approval_created": False,
        "local_field_acceptance_is_not_formal_approval": True,
        "process_qualified": False,
        "whole_design_signoff": False,
    }
