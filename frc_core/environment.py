"""Opt-in reversible handling of macOS AppleDouble plugin metadata."""

import importlib.util
import shutil
import sys
from pathlib import Path

from .io import fresh_directory, sha256, write_json


def _candidates(plugin_dir, prefix):
    plugin_dir = Path(plugin_dir).resolve()
    prefix = Path(prefix).resolve()
    if not plugin_dir.is_relative_to(prefix) or plugin_dir.name != "db_plugins":
        raise ValueError(
            "Only the active virtual environment KLayout db_plugins directory is eligible"
        )
    if not plugin_dir.is_dir():
        return []
    found = []
    for p in sorted(plugin_dir.iterdir()):
        if not p.name.startswith("._") or not p.name.endswith(".dylib"):
            continue
        original = p.with_name(p.name[2:])
        if p.is_symlink() or not p.is_file() or original.is_symlink() or not original.is_file():
            raise ValueError("Unexpected plugin metadata path; automatic handling refused")
        with p.open("rb") as f:
            magic = f.read(4)
        if magic != b"\x00\x05\x16\x07":
            raise ValueError("Unrecognized metadata file; automatic handling refused")
        found.append(p)
    return found


def doctor(output, quarantine_metadata=False):
    if type(quarantine_metadata) is not bool:
        raise ValueError("Explicit Boolean quarantine choice required")
    out = fresh_directory(output)
    spec = importlib.util.find_spec("klayout")
    if spec is None or not spec.submodule_search_locations:
        raise ValueError("KLayout is not installed")
    plugin_dir = Path(next(iter(spec.submodule_search_locations))) / "db_plugins"
    if sys.platform != "darwin":
        answer = {
            "status": "completed",
            "platform": sys.platform,
            "metadata_files_detected": 0,
            "quarantined": [],
            "original_plugins_modified": False,
        }
    else:
        if Path(sys.prefix).resolve() == Path(sys.base_prefix).resolve():
            raise ValueError(
                "Use a virtual environment; system Python packages will not be modified"
            )
        paths = _candidates(plugin_dir, sys.prefix)
        rows = []
        if quarantine_metadata:
            backup = out / "metadata-backup"
            backup.mkdir()
            for p in paths:
                row = {"original": str(p), "backup": str(backup / p.name), "sha256": sha256(p)}
                shutil.move(str(p), str(backup / p.name))
                rows.append(row)
        answer = {
            "status": "completed" if not paths or quarantine_metadata else "metadata_detected",
            "platform": sys.platform,
            "metadata_files_detected": len(paths),
            "quarantined": rows,
            "original_plugins_modified": False,
            "recovery": "Move each backup to its recorded original metadata path if needed; actual plugin binaries were not changed.",
        }
    answer.update(schema="frc.core.environment.v1", whole_design_signoff=False)
    write_json(out / "environment.json", answer)
    return answer
