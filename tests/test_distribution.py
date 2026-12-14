"""Public CLI, archive and installation contracts."""

import json
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

import build_backend
from frc_core import __version__
from frc_core.cli import capabilities, check, dispatch, main
from frc_core.io import read_json, write_json
from frc_core.rules import compile_rules
from frc_core.verification import verify
from frc_core.workspace import initialize

ROOT = Path(__file__).resolve().parents[1]


def test_installation_from_wheel(tmp_path):
    wheel = tmp_path / build_backend.build_wheel(tmp_path)
    installed = tmp_path / "site"
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(installed)
        assert not any(
            p.endswith((".pdf", ".gds", ".oas", ".env", ".pyc")) for p in archive.namelist()
        )

    def cli(*args, expected=0):
        # Isolated Python prevents a source checkout from masking missing wheel files.
        script = (
            "import sys; sys.path.insert(0,sys.argv.pop(1));"
            "from frc_core.cli import main;sys.exit(main())"
        )
        run = subprocess.run(
            [sys.executable, "-I", "-c", script, str(installed), *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert run.returncode == expected, (run.stdout, run.stderr)
        return json.loads(run.stdout)

    assert cli("capabilities")["name"] == "FoundryRuleCompiler"
    assert cli("capabilities")["version"] == __version__
    cli("init", "--out", "start")
    (tmp_path / "start").rename(tmp_path / "moved")
    r = cli("check", "--submission", "moved/submission.json", "--out", "report", expected=1)
    assert r["candidate_violation_count"] == 1
    assert (tmp_path / "report/report.html").exists()
    assert cli("antenna-compare", "--request", "moved/antenna.json")["marker_geometry_equal"]
    assert cli("antenna", "--request", "moved/antenna.json", expected=1)["violations"] == 1
    assert (
        cli(
            "compare-spacing",
            "--request",
            "moved/examples/compare.synthetic.json",
            "--out",
            "delta",
            expected=1,
        )["counts"]["missed"]
        == 119
    )
    assert cli("init", "--out", "moved", expected=2)["status"] == "blocked"


@pytest.mark.parametrize("build", [build_backend.build_wheel, build_backend.build_sdist])
def test_archives_are_repeatable_and_scoped(tmp_path, build, monkeypatch):
    import shutil

    source = tmp_path / "src"
    source.mkdir()
    for item in ["examples", "frc_core", "foundry_rule_compiler", "docs", "tests"]:
        shutil.copytree(ROOT / item, source / item, ignore=shutil.ignore_patterns("__pycache__"))
    for name in (
        "pyproject.toml",
        "MANIFEST.in",
        "NOTICE.txt",
        "README.md",
        "build_backend.py",
        "requirements-py312.txt",
    ):
        shutil.copyfile(ROOT / name, source / name)
    for name in (
        "examples/local.synthetic.json",
        "examples/private.template.json",
        "docs/notes.md",
        "frc_core/.cache/temp.py",
        "frc_core/private.py",
        "tests/test_local.py",
        "examples/site.gds",
        ".env",
    ):
        path = source / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text("local")
    monkeypatch.setattr(build_backend, "ROOT", source)
    first = (tmp_path / build(tmp_path)).read_bytes()
    archive = tmp_path / build(tmp_path)
    assert first == archive.read_bytes()
    if archive.suffix == ".whl":
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
    else:
        with tarfile.open(archive) as z:
            names = z.getnames()
        assert any(n.endswith("/PKG-INFO") for n in names)
    assert any(n.endswith("rules.synthetic.json") for n in names)
    assert not any(
        n.endswith(
            (
                "local.synthetic.json",
                "private.template.json",
                "notes.md",
                "temp.py",
                "private.py",
                "test_local.py",
                "site.gds",
                ".env",
            )
        )
        for n in names
    )


def test_reference_spacing_matrix():
    result = verify()
    assert result["cases"] == 800
    cases = result["index_check"]
    assert cases["rectangles"] == 256 and set(cases["formats"]) == {"gds", "oas"}
    for stats in cases["formats"].values():
        assert stats == dict(findings=164, indexed_comparisons=187, exhaustive_comparisons=131072)
    assert result["expected_findings"] == 160 and result["expected_clear"] == 640


def test_capabilities_have_unambiguous_scopes():
    result = capabilities()
    assert len(result["geometry_operations"]) == 22
    assert "read_pages" not in result["actions"]
    scopes = [
        entries["local_masked_spacing"]
        for entries in result["backend_scopes"].values()
        if "local_masked_spacing" in entries
    ]
    assert len(scopes) == 2 and scopes[0] != scopes[1]


@pytest.mark.parametrize(
    "text,accepted",
    [
        ("Spacing >= 120 nm", False),
        ("Conductor width >= 120 nm", True),
        ("PRL >= 120 nm", False),
        ("Maximum gap >= 120 nm", False),
        ("Width >= 120 nm and gap >= 160 nm", True),
        ("Width >= 10 nm and spacing >= 120 nm", False),
    ],
)
def test_literal_quantity_binding(text, accepted):
    doc = read_json(ROOT / "examples/rules.synthetic.json")
    doc["rules"][0].update(
        quantity="width",
        conditions=[],
        source=dict(kind="page_text", text=text, quote=text, page=1, document_sha256="b" * 64),
    )
    assert compile_rules(doc)["all_declared_requirements_compiled"] is accepted


@pytest.mark.parametrize(
    "label,quantity,accepted",
    [
        ("Area", "area", True),
        ("Hole area", "void_area", True),
        ("Void area", "area", False),
        ("Area", "void_area", False),
        ("Window   area", "area", False),
    ],
)
def test_area_quantity_binding(label, quantity, accepted):
    text = f"{label} >= 120 nm2"
    doc = read_json(ROOT / "examples/rules.synthetic.json")
    doc["rules"][0].update(
        quantity=quantity,
        conditions=[],
        constraint=dict(operator=">=", unit="nm2", value="120"),
        source=dict(kind="page_text", text=text, quote=text, page=1, document_sha256="b" * 64),
    )
    assert compile_rules(doc)["all_declared_requirements_compiled"] is accepted


@pytest.mark.parametrize("pages", [[True], [1, 1], [1, 2.0]])
def test_registered_page_types_and_duplicates(pages):
    doc = read_json(ROOT / "examples/rules.synthetic.json")
    text = "Spacing >= 120 nm"
    sha = "c" * 64
    doc["rules"][0].update(
        conditions=[],
        source=dict(kind="page_text", text=text, quote=text, page=1, document_sha256=sha),
    )
    doc["source_documents"] = {sha: dict(pages=[dict(page=n, text=text) for n in pages])}
    assert compile_rules(doc)["status"] == "blocked"


def test_blocked_report_escapes_text_and_omits_markers(tmp_path):
    root = tmp_path / "project"
    initialize(root)
    doc = read_json(root / "examples/rules.synthetic.json")
    doc["rules"][0].update(rule_id="<tag>", unknown=["missing unit"])
    sub = read_json(root / "submission.json")
    sub.pop("rules_path")
    sub["rules"] = doc
    out = tmp_path / "results"
    assert check(sub, root, out)["status"] == "blocked"
    html = (out / "report.html").read_text()
    assert "Check blocked" in html and "&lt;tag&gt;" in html and "<tag>" not in html
    assert "layout.svg" not in html and "findings.lyrdb" not in html
    assert (out / "checking-plan.json").is_file()


def test_successful_report_links_and_units(tmp_path):
    from xml.etree import ElementTree

    root = tmp_path / "project"
    initialize(root)
    out = tmp_path / "results"
    check(read_json(root / "submission.json"), root, out)
    html = (out / "report.html").read_text(encoding="utf8")
    assert "1 finding" in html and "119 nm" in html and "200 nm" in html
    for path in ["layout.svg", "checking-plan.json", "result.json", "findings.lyrdb"]:
        assert path in html and (out / path).stat().st_size > 0
    assert ElementTree.parse(out / "layout.svg").getroot().tag.endswith("svg")


def test_destination_checked_before_remote_call(tmp_path, monkeypatch, capsys):
    target = tmp_path / "previous.json"
    write_json(target, {"retain": True})
    monkeypatch.setattr("frc_core.provider.read_pages", lambda *_: pytest.fail("unexpected call"))
    assert main(["read-pages", "--request", str(target), "--out", str(target)]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    assert read_json(target) == {"retain": True}
    with pytest.raises(ValueError):
        dispatch({"action": "read_pages", "input": {}})


@pytest.mark.parametrize(
    "key,value", [("layer_mapping", {}), ("top_cell", ""), ("limits", {"missing": 3})]
)
def test_invalid_input_leaves_destination_available(tmp_path, key, value):
    root = tmp_path / "project"
    initialize(root)
    out = tmp_path / "result"
    data = read_json(root / "submission.json")
    data[key] = value
    with pytest.raises(ValueError):
        check(data, root, out)
    assert not out.exists()


def test_distribution_identity_and_entry_point(tmp_path):
    from importlib.metadata import Distribution

    wheel = tmp_path / build_backend.build_wheel(tmp_path)
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(tmp_path)
    dist = next(Distribution.discover(path=[str(tmp_path)]))
    assert dist.metadata["Name"] == "FoundryRuleCompiler"
    assert dist.version == __version__
    commands = {e.name: e.value for e in dist.entry_points if e.group == "console_scripts"}
    assert commands["FoundryRuleCompiler"] == commands["frc-core"] == "frc_core.cli:main"
    assert (ROOT / "README.md").read_text(encoding="utf8").splitlines()[
        0
    ] == "# FoundryRuleCompiler"
    assert (ROOT / "NOTICE.txt").read_text(encoding="utf8").splitlines()[0] == "FoundryRuleCompiler"
