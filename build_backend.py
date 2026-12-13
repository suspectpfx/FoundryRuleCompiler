"""Small PEP 517 wheel builder; excludes filesystem metadata and test outputs.

The source tree is the distributable input. Only runtime packages and NOTICE
are placed in the pure-Python wheel. Binary dependencies are resolved by pip.
"""

import base64
import csv
import hashlib
import io
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "foundry_rule_compiler_core"
VERSION = "0.5.0+synthetic.1"
DIST = f"{NAME}-{VERSION}.dist-info"
DEPS = [
    "klayout==0.30.2",
    "gdstk==0.9.61",
    "pypdfium2==4.30.0",
    "Pillow>=10,<13",
    "jsonschema>=4.20,<5",
]


def get_requires_for_build_wheel(config_settings=None):
    return []


def get_requires_for_build_sdist(config_settings=None):
    return []


def _metadata():
    return (
        "Metadata-Version: 2.1\nName: foundry-rule-compiler-core\nVersion: "
        + VERSION
        + "\nSummary: Portable source-linked actual-layout checks\nRequires-Python: >=3.10\n"
        + "".join("Requires-Dist: " + d + "\n" for d in DEPS)
        + 'Provides-Extra: test\nRequires-Dist: pytest>=8,<9; extra == "test"\n\n'
    )


def _distfiles():
    return {
        DIST + "/METADATA": _metadata().encode(),
        DIST
        + "/WHEEL": b"Wheel-Version: 1.0\nGenerator: frc-core-portable-builder\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        DIST + "/entry_points.txt": b"[console_scripts]\nfrc-core = frc_core.cli:main\n",
        DIST + "/NOTICE.txt": (ROOT / "NOTICE.txt").read_bytes(),
    }


def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
    target = Path(metadata_directory) / DIST
    target.mkdir()
    for name, content in _distfiles().items():
        (target / Path(name).name).write_bytes(content)
    return DIST


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    filename = f"{NAME}-{VERSION}-py3-none-any.whl"
    files = _distfiles()
    for package in ("frc_core", "foundry_rule_compiler"):
        for path in sorted((ROOT / package).rglob("*.py")):
            if (
                path.is_symlink()
                or not path.resolve().is_relative_to(ROOT)
                or any(
                    part.startswith(".") or part == "__pycache__"
                    for part in path.relative_to(ROOT).parts
                )
            ):
                continue
            files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    for name, data in files.items():
        h = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        writer.writerow((name, "sha256=" + h, len(data)))
    writer.writerow((DIST + "/RECORD", "", ""))
    files[DIST + "/RECORD"] = output.getvalue().encode()
    with zipfile.ZipFile(
        Path(wheel_directory) / filename, "w", compression=zipfile.ZIP_DEFLATED
    ) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return filename


def build_sdist(sdist_directory, config_settings=None):
    filename = f"{NAME}-{VERSION}.tar.gz"
    prefix = f"{NAME}-{VERSION}"
    with tarfile.open(Path(sdist_directory) / filename, "w:gz") as tar:
        # Do not collect arbitrary JSON or text from working directories.
        patterns = (
            "pyproject.toml",
            "README.md",
            "NOTICE.txt",
            "build_backend.py",
            "requirements-py312.txt",
            "docs/*.md",
            "examples/*.synthetic.json",
            "examples/*.template.json",
            "examples/spacing.py",
            "examples/inverter.py",
            "examples/__init__.py",
            "tests/test_*.py",
            "frc_core/**/*.py",
            "foundry_rule_compiler/**/*.py",
        )
        for pattern in patterns:
            for path in sorted(ROOT.glob(pattern)):
                rel = path.relative_to(ROOT)
                if (
                    path.is_symlink()
                    or not path.resolve().is_relative_to(ROOT)
                    or any(p.startswith(".") or p == "__pycache__" for p in rel.parts)
                ):
                    continue
                tar.add(path, arcname=str(Path(prefix) / rel), recursive=False)
    return filename
