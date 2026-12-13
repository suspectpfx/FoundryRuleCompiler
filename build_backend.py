"""Reproducible wheel and source builds for the public distribution."""

import base64
import csv
import gzip
import hashlib
import io
import tarfile
import zipfile
from pathlib import Path

from frc_core import __version__
from frc_core.workspace import SAMPLE_FILES

ROOT = Path(__file__).resolve().parent
NAME = "foundry_rule_compiler_core"
VERSION = __version__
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
        + "\nSummary: Design rule compilation and physical verification for GDSII and OASIS\nRequires-Python: >=3.10\n"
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
    for name in SAMPLE_FILES:
        path = ROOT / "examples" / name
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Invalid sample path: {name}")
        files["frc_core/_samples/" + name] = path.read_bytes()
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
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    return filename


def build_sdist(sdist_directory, config_settings=None):
    filename = f"{NAME}-{VERSION}.tar.gz"
    prefix = f"{NAME}-{VERSION}"
    patterns = (
        "pyproject.toml",
        "README.md",
        "NOTICE.txt",
        "build_backend.py",
        "requirements-py312.txt",
        "docs/implementation.md",
        "docs/spacing.svg",
        *("examples/" + name for name in SAMPLE_FILES),
        "tests/test_*.py",
        "frc_core/**/*.py",
        "foundry_rule_compiler/**/*.py",
    )
    files = {"PKG-INFO": _metadata().encode()}
    for pattern in patterns:
        for path in sorted(ROOT.glob(pattern)):
            rel = path.relative_to(ROOT)
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError(f"Invalid source path: {rel}")
            if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                continue
            files[rel.as_posix()] = path.read_bytes()
    with (Path(sdist_directory) / filename).open("wb") as output:
        with gzip.GzipFile(filename="", mode="wb", fileobj=output, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as tar:
                for name, data in sorted(files.items()):
                    info = tarfile.TarInfo(f"{prefix}/{name}")
                    info.size = len(data)
                    info.mode = 0o644
                    tar.addfile(info, io.BytesIO(data))
    return filename
