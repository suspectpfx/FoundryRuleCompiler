"""Reconcile saved text proposals with selected PDF pages and reviewed rules."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

from .io import fresh_directory, read_json, resolve, sha256, write_json
from .pdf_source import prepare_pdf
from .provider import review_cached_response
from .rules import compile_rules


def _response_content(response: dict, pages: list[dict]) -> str:
    """Discard cached verdicts and validate every citation against fresh text."""
    if response.get("schema") not in {"frc.core.source_read.v1", "frc.core.offline_review.v1"}:
        return json.dumps(response, ensure_ascii=False, allow_nan=False)
    expected = {p["page"]: hashlib.sha256(p["text"].encode()).hexdigest() for p in pages}
    saved = response["source_documents"]
    if (
        not isinstance(saved, list)
        or len(saved) != len(expected)
        or any(type(p["page"]) is not int for p in saved)
        or {p["page"]: p["text_sha256"] for p in saved} != expected
    ):
        raise ValueError("Saved page text differs from the selected PDF")
    items = []
    for row in response["proposals"]:
        # Reconstruct the reader's wire format. Only the original fields carry evidence.
        item = {k: row[k] for k in ("rule_id", "source_pages", "interpretation", "unknown")}
        item["source_quotes"] = [
            {k: citation[k] for k in ("page", "kind", "quote")} for citation in row["source_quotes"]
        ]
        items.append(item)
    return json.dumps({"proposals": items, "unknown": response["unknown"]}, ensure_ascii=False)


def _match(rule: dict, proposal: dict) -> dict:
    identity = rule["rule_id"]
    facts = proposal["interpretation"]
    if proposal["unknown"] or facts["references"] or facts["exceptions"]:
        raise ValueError(f"{identity}: unresolved fields, references or exceptions")
    if any(facts[key] for key in ("figure_description", "table_description")):
        raise ValueError(f"{identity}: visual or tabular evidence needs manual review")
    if len(proposal["source_quotes"]) != 1 or proposal["source_quotes"][0]["kind"] != "page_text":
        raise ValueError(f"{identity}: one literal page quotation required")
    conditions = [
        f"{c['quantity']} {c['operator']} {c['value']} {c['unit']}" for c in rule["conditions"]
    ]
    expected = {
        "objects": rule["targets"],
        "measurement": rule["quantity"],
        "conditions": conditions,
        **rule["constraint"],
    }
    for key, value in expected.items():
        if facts[key] != value:
            raise ValueError(f"{identity}: {key} differs from the reviewed rule")
    return proposal["source_quotes"][0]


def bind_rules(prepared: dict, response: dict, reviewed: dict) -> tuple[dict, dict]:
    """Retain reviewed fields verbatim and attach one checked quotation per rule."""
    if (
        reviewed.get("schema") != "frc.core.rules.v1"
        or not compile_rules(reviewed)["all_declared_requirements_compiled"]
    ):
        raise ValueError("A complete reviewed field document is required")
    pages = [{"page": p["page"], "text": p["text"]} for p in prepared["pages"]]
    text = {p["page"]: p["text"] for p in pages}
    review = review_cached_response(pages, _response_content(response, pages))
    proposals = {p["rule_id"]: p for p in review["proposals"]}
    ids = [r["rule_id"] for r in reviewed["rules"]]
    if review["unknown"] or len(set(ids)) != len(ids) or set(ids) != set(proposals):
        raise ValueError("Expected one resolved proposal for each unique rule ID")
    document = deepcopy(reviewed)
    pin = prepared["pdf"]["sha256"]
    for rule in document["rules"]:
        citation = _match(rule, proposals[rule["rule_id"]])
        page = citation["page"]
        source = dict(
            kind="page_text",
            text=text[page],
            quote=citation["quote"],
            page=page,
            document_sha256=pin,
        )
        if rule["source"]["kind"] != "synthetic" and rule["source"] != source:
            raise ValueError("A reviewed source binding cannot be replaced")
        rule["source"] = source
    document["source_documents"] = {pin: {"path": prepared["pdf"]["path"], "pages": pages}}
    plan = compile_rules(document)
    if not plan["all_declared_requirements_compiled"]:
        reasons = [f"{r['rule_id']}: {msg}" for r in plan["coverage"] for msg in r["blockers"]]
        raise ValueError(" | ".join(reasons))
    return document, review


def reconcile(request: dict, base: Path, output: Path) -> dict:
    """Create a source-bound rule document locally. No layout check runs here."""
    if not isinstance(request, dict) or set(request) != {"pdf", "pages", "response", "rules"}:
        raise ValueError("Expected pdf, pages, response and rules")
    pdf = resolve(request["pdf"], base)
    response_path = resolve(request["response"], base)
    rules_path = resolve(request["rules"], base)
    response = read_json(response_path)
    reviewed = read_json(rules_path)
    out = fresh_directory(output)
    prepared = prepare_pdf(pdf, out / "pages", request["pages"])
    document, review = bind_rules(prepared, response, reviewed)
    write_json(out / "proposal.json", review)
    write_json(out / "rules.json", document)
    result = {
        "schema": "frc.core.reconciliation.v1",
        "status": "completed",
        "rules": str(out / "rules.json"),
        "matched_rules": len(document["rules"]),
        "pdf_sha256": prepared["pdf"]["sha256"],
        "rules_sha256": sha256(out / "rules.json"),
        "automatic_execution_authorized": False,
        "source_semantics_approved": False,
    }
    write_json(out / "review.json", result)
    return result
