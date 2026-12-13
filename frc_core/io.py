"""Bounded JSON and content identities shared by the public interface."""

import hashlib
import json
import math
import re
from pathlib import Path


def decimal_token(value):
    """Use the same ASCII decimal syntax for all physical measurements."""
    return (
        isinstance(value, str)
        and len(value) <= 128
        and re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value)
        is not None
    )


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def _pairs(items):
    out = {}
    for key, value in items:
        if key in out:
            raise ValueError("Duplicate JSON key: " + key)
        out[key] = value
    return out


def _finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Nonfinite JSON number")
    if isinstance(value, dict):
        for x in value.values():
            _finite(x)
    elif isinstance(value, list):
        for x in value:
            _finite(x)


def loads(raw):
    if len(raw.encode("utf8")) > 32 * 1024 * 1024:
        raise ValueError("JSON input exceeds 32 MiB")
    result = json.loads(
        raw,
        object_pairs_hook=_pairs,
        parse_constant=lambda x: (_ for _ in ()).throw(ValueError("Invalid JSON number: " + x)),
    )
    _finite(result)
    if not isinstance(result, dict):
        raise ValueError("JSON root must be an object")
    return result


def read_json(path):
    p = Path(path)
    if p.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("JSON input exceeds 32 MiB")
    return loads(p.read_text(encoding="utf8"))


def write_json(path, value):
    Path(path).write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf8",
    )


def fresh_directory(path):
    p = Path(path).absolute()
    if p.exists() or p.is_symlink():
        raise ValueError("Output must be a new directory; existing data will not be overwritten")
    p.mkdir(parents=True)
    return p


def resolve(path, base):
    p = Path(path).expanduser()
    return p.absolute() if p.is_absolute() else (Path(base) / p).absolute()
