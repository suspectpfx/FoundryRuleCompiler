from pathlib import Path

import pytest

from frc_core.environment import _candidates


def test_only_confirmed_metadata_with_real_plugin_pair(tmp_path):
    plugins = tmp_path / "klayout/db_plugins"
    plugins.mkdir(parents=True)
    real = plugins / "lib_dbpi.dylib"
    real.write_bytes(b"real-plugin")
    meta = plugins / "._lib_dbpi.dylib"
    meta.write_bytes(b"\x00\x05\x16\x07metadata")
    assert _candidates(plugins, tmp_path) == [meta]
    assert real.read_bytes() == b"real-plugin" and meta.exists()


@pytest.mark.parametrize(
    "case", ["wrong_magic", "unpaired", "symlink", "outside_prefix", "wrong_folder"]
)
def test_unrecognized_files_not_removed(tmp_path, case, monkeypatch):
    plugins = tmp_path / "klayout/db_plugins"
    plugins.mkdir(parents=True)
    real = plugins / "lib_dbpi.dylib"
    real.write_bytes(b"real-plugin")
    meta = plugins / "._lib_dbpi.dylib"
    meta.write_bytes(b"bad" if case == "wrong_magic" else b"\x00\x05\x16\x07metadata")
    if case == "symlink":
        # exFAT cannot create symlinks; exercise the refusal policy explicitly.
        original_is_symlink = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda p: p == meta or original_is_symlink(p))
    if case == "unpaired":
        real.unlink()
        # macOS removes paired AppleDouble on unlink, so recreate the orphan.
        meta.write_bytes(b"\x00\x05\x16\x07metadata")
    prefix = tmp_path / "not-containing-plugins" if case == "outside_prefix" else tmp_path
    if case == "wrong_folder":
        plugins = tmp_path / "klayout"
    with pytest.raises(ValueError):
        _candidates(plugins, prefix)
    assert meta.exists()
