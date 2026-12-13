from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = "frc-automation-v1"
RULE_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+(?:\[[A-Za-z]+\])?)(?![A-Za-z0-9_])"
)
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class FRCError(ValueError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(canonical_json(row) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if raw.strip():
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                raise FRCError(f"{path}:{number}: JSONL row must be an object")
            rows.append(obj)
    return rows


def decimal_value(value: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise FRCError(f"Invalid decimal: {value}") from exc
    if not parsed.is_finite() or parsed < 0:
        raise FRCError(f"Threshold must be finite and nonnegative: {value}")
    return parsed


def decimal_string(value: Decimal) -> str:
    # Decimal.normalize() applies the ambient precision and can round a large
    # exact measurement. Formatting and trimming preserve every source digit.
    result = format(value, "f")
    if "." in result:
        result = result.rstrip("0").rstrip(".")
    return result if "." in result else result + ".0"


def nm_from(value: str, unit: str) -> str:
    factor = {"nm": Decimal(1), "um": Decimal(1000), "µm": Decimal(1000)}.get(unit.lower())
    if factor is None:
        raise FRCError(f"Unsupported unit: {unit}")
    parts = decimal_value(value).as_tuple()
    return decimal_string(
        Decimal((parts.sign, parts.digits, parts.exponent + (0 if factor == 1 else 3)))
    )


def validate_schema(obj: dict, schema_name: str) -> None:
    try:
        import jsonschema
    except ImportError as exc:
        raise FRCError("jsonschema is required for artifact validation") from exc
    root = Path(__file__).resolve().parent / "schemas"
    schema = read_json(root / schema_name)
    try:
        jsonschema.Draft202012Validator(schema).validate(obj)
    except jsonschema.ValidationError as exc:
        raise FRCError(f"{schema_name}: {exc.message}") from exc


def safe_symbol(value: str) -> str:
    if not SYMBOL_RE.fullmatch(value):
        raise FRCError(f"Unsafe or invalid symbolic layer name: {value}")
    return value
