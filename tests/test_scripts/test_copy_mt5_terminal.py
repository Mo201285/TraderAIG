"""Tests for the MT5 terminal-copy script.

The script copies the pristine template into a dedicated per-account
folder. These tests pin the shape the December copies already proved:
a verbatim copy into mt5-<label><login>/, refused when the target
exists, dry-run writing nothing, and the source guards that keep a
live terminal from being cloned. Everything runs against small
fixture trees in tmp_path -- no real terminal copy, no real account.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts import copy_mt5_terminal as cmt  # noqa: E402


def _make_template(root: Path, name: str = "mt5-portable") -> Path:
    """A small stand-in for the pristine template, with fixed mtimes."""
    source = root / name
    (source / "Config").mkdir(parents=True)
    (source / "MQL5" / "Experts").mkdir(parents=True)
    (source / "Bases").mkdir()
    (source / "terminal64.exe").write_bytes(b"fake-terminal-bytes")
    (source / "Config" / "terminal.ini").write_text(
        "[Common]\nLogin=\n", encoding="utf-8")
    (source / "Config" / "common.ini").write_text(
        "[Common]\n", encoding="utf-8")
    (source / "MQL5" / "Experts" / "sample.mq5").write_text(
        "// sample", encoding="utf-8")
    (source / "Bases" / "history.hst").write_bytes(b"\x00\x01\x02")
    stamp = 1795000000.0
    for path in source.rglob("*"):
        if path.is_file():
            os.utime(path, (stamp, stamp))
    return source


def _run(tmp_path, *argv):
    return cmt.main(["--repo-root", str(tmp_path), *argv])


def test_target_folder_name_december_shape():
    assert cmt.target_folder_name("dec", "1556265") == "mt5-dec1556265"
    assert cmt.target_folder_name("247", "1234567") == "mt5-2471234567"


def test_target_folder_name_normalises_label_case():
    assert cmt.target_folder_name("Dec", "1556265") == "mt5-dec1556265"


def test_target_folder_name_rejects_bad_login():
    for bad in ("", "15562A5", "12", "  "):
        with pytest.raises(cmt.CopyRefusal):
            cmt.target_folder_name("dec", bad)


def test_target_folder_name_rejects_bad_label():
    for bad in ("", "dec-1", "dec 1", "dec.v1"):
        with pytest.raises(cmt.CopyRefusal):
            cmt.target_folder_name(bad, "1556265")


def test_validate_source_accepts_template(tmp_path):
    source = _make_template(tmp_path)
    assert cmt.validate_source(source) == []


def test_validate_source_missing():
    errors = cmt.validate_source(Path("/no/such/terminal"))
    assert errors and "does not exist" in errors[0]


def test_validate_source_needs_terminal_exe(tmp_path):
    source = _make_template(tmp_path)
    (source / "terminal64.exe").unlink()
    errors = cmt.validate_source(source)
    assert any("terminal64.exe" in e for e in errors)


def test_validate_source_needs_terminal_ini(tmp_path):
    source = _make_template(tmp_path)
    (source / "Config" / "terminal.ini").unlink()
    errors = cmt.validate_source(source)
    assert any("terminal.ini" in e for e in errors)


def test_validate_source_refuses_live_backend(tmp_path):
    source = _make_template(tmp_path, name="mt5-dev")
    errors = cmt.validate_source(source)
    assert any("mt5-dev" in e and "live" in e for e in errors)


def test_validate_source_refuses_account_copy(tmp_path):
    source = _make_template(tmp_path, name="mt5-dec1556265")
    errors = cmt.validate_source(source)
    assert any("sibling" in e for e in errors)


def test_plan_copy_counts_every_file(tmp_path):
    source = _make_template(tmp_path)
    files, total = cmt.plan_copy(source)
    assert len(files) == 5
    assert total == sum(size for _rel, size in files)
    assert (Path("Config") / "terminal.ini") in [rel for rel, _ in files]


def test_dry_run_writes_nothing(tmp_path, capsys):
    _make_template(tmp_path)
    assert _run(tmp_path, "--login", "1556265", "--label", "dec") == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "mt5-dec1556265" in out
    assert "5" in out  # file count
    assert not (tmp_path / "mt5-dec1556265").exists()
    assert "register_competition.py" in out
    assert "terminal64.exe" in out


def test_apply_creates_verified_copy(tmp_path, capsys):
    source = _make_template(tmp_path)
    assert _run(tmp_path, "--apply", "--login", "1556265",
                "--label", "dec") == 0
    target = tmp_path / "mt5-dec1556265"
    assert cmt.verify_copy(source, target) == []
    # Timestamps preserved (the December copies kept the template's).
    assert (target / "Config" / "terminal.ini").stat().st_mtime == (
        source / "Config" / "terminal.ini").stat().st_mtime
    out = capsys.readouterr().out
    assert "created:" in out
    assert str(target / "terminal64.exe") in out


def test_apply_refuses_existing_target(tmp_path, capsys):
    _make_template(tmp_path)
    target = tmp_path / "mt5-dec1556265"
    target.mkdir()
    sentinel = target / "sentinel.txt"
    sentinel.write_text("live", encoding="utf-8")
    assert _run(tmp_path, "--apply", "--login", "1556265",
                "--label", "dec") == 1
    assert sentinel.read_text(encoding="utf-8") == "live"
    err = capsys.readouterr().err
    assert "already exists" in err


def test_apply_refuses_unknown_source(tmp_path, capsys):
    assert _run(tmp_path, "--apply", "--login", "1556265", "--label",
                "dec", "--source", str(tmp_path / "nope")) == 1
    assert "does not exist" in capsys.readouterr().err


def test_failed_copy_leaves_no_target(tmp_path, monkeypatch):
    source = _make_template(tmp_path)

    def _boom(*_args, **_kwargs):
        raise OSError("disk vanished")

    monkeypatch.setattr(shutil, "copytree", _boom)
    with pytest.raises(cmt.CopyRefusal):
        cmt.execute_copy(source, tmp_path / "mt5-dec1556265")
    assert not (tmp_path / "mt5-dec1556265").exists()
    assert list(tmp_path.glob(".mt5-dec1556265.tmp-*")) == []


def test_verify_copy_detects_tamper(tmp_path):
    source = _make_template(tmp_path)
    target = tmp_path / "mt5-dec1556265"
    cmt.execute_copy(source, target)
    (target / "Config" / "common.ini").write_text(
        "[Common]\nTampered=1\n", encoding="utf-8")
    mismatches = cmt.verify_copy(source, target)
    assert len(mismatches) == 1
    assert "common.ini" in mismatches[0]


def test_verify_copy_detects_missing_file(tmp_path):
    source = _make_template(tmp_path)
    target = tmp_path / "mt5-dec1556265"
    cmt.execute_copy(source, target)
    (target / "Bases" / "history.hst").unlink()
    mismatches = cmt.verify_copy(source, target)
    assert any("history.hst" in m for m in mismatches)


def test_apply_refuses_without_free_space(tmp_path, monkeypatch):
    _make_template(tmp_path)
    monkeypatch.setattr(
        shutil, "disk_usage",
        lambda _path: SimpleNamespace(total=10 ** 9, used=10 ** 9, free=0))
    assert _run(tmp_path, "--apply", "--login", "1556265",
                "--label", "dec") == 1


def test_main_rejects_bad_login_before_touching_disk(tmp_path, capsys):
    _make_template(tmp_path)
    assert _run(tmp_path, "--apply", "--login", "15562A5",
                "--label", "dec") == 1
    assert "bad login" in capsys.readouterr().err
    assert not (tmp_path / "mt5-dec15562A5").exists()
