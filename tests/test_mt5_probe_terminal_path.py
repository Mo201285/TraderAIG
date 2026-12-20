"""Terminal-path pass-through for the MT5 identity probe.

The probe subprocess already accepted ``path``; the caller never sent
it, so ``initialize()`` could bind a default or another account's
running terminal. These tests prove the dedicated copy
(``mt5-<label><login>``) is resolved and sent, explicit paths are
honoured, shared/missing/ambiguous paths are refused by name, and a
probe that bound a different terminal is not accepted as identity
proof. No credentials, no MetaTrader5, no terminal is started: the
subprocess is faked.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from accounts import onboarding
from accounts.onboarding import MT5Probe, dedicated_terminal_path

LOGIN = "315246986"
SERVER = "BrightFunded-Server"


def _make_terminal(root, folder):
    terminal_dir = root / folder
    terminal_dir.mkdir(parents=True)
    exe = terminal_dir / "terminal64.exe"
    exe.write_bytes(b"MZ" + b"\0" * 64)
    return exe


def _probe(root, monkeypatch, *, terminal_path_in_result=None):
    """MT5Probe with a faked subprocess; returns (probe, captured)."""
    script = root / "mt5_account_probe.py"
    script.write_text("# fake probe script\n", encoding="utf-8")
    captured = {}

    def fake_run(argv, *, input, text, capture_output, timeout, check):
        captured["argv"] = argv
        captured["payload"] = json.loads(input)
        payload_path = captured["payload"].get("path") or ""
        result_path = terminal_path_in_result
        if result_path is None:
            result_path = payload_path.rsplit("\\", 1)[0] \
                if "\\" in payload_path else payload_path
        body = {
            "ok": True,
            "account": {
                "login": int(LOGIN), "server": SERVER, "trade_mode": 0,
                "name": "BrightFunded", "currency": "USD",
                "company": "BrightFunded", "balance": 1000.0,
                "equity": 1000.0, "trade_allowed": True,
            },
            "terminal": {
                "company": "BrightFunded", "name": "MetaTrader 5",
                "path": result_path, "connected": True,
                "trade_allowed": True,
            },
        }
        return SimpleNamespace(stdout=json.dumps(body), stderr="",
                               returncode=0)

    monkeypatch.setattr(onboarding.subprocess, "run", fake_run)
    probe = MT5Probe(enabled=True, script=script, repo_root=root)
    return probe, captured


def _verify(probe, **kwargs):
    return probe.verify(
        venue="mt5",
        credentials={"login": LOGIN, "password": "secret-pw-123", "server": SERVER},
        server=SERVER, **kwargs)


def test_dedicated_copy_is_resolved_and_sent_as_path(tmp_path, monkeypatch):
    exe = _make_terminal(tmp_path, f"mt5-bright{LOGIN}")
    probe, captured = _probe(tmp_path, monkeypatch)

    result = _verify(probe)

    assert result.ok is True
    assert captured["payload"]["path"] == str(exe)
    assert result.terminal_path == str(exe.parent)
    assert result.terminal_connected is True
    # The password travels only inside the stdin payload, never argv.
    assert "secret-pw-123" not in " ".join(captured["argv"])


def test_explicit_terminal_path_wins_over_convention(tmp_path, monkeypatch):
    _make_terminal(tmp_path, f"mt5-bright{LOGIN}")
    explicit = _make_terminal(tmp_path, "mt5-custom315246986")
    probe, captured = _probe(tmp_path, monkeypatch)

    result = _verify(probe, terminal_path=str(explicit))

    assert result.ok is True
    assert captured["payload"]["path"] == str(explicit)


def test_no_dedicated_copy_keeps_default_behaviour(tmp_path, monkeypatch):
    probe, captured = _probe(tmp_path, monkeypatch)

    result = _verify(probe)

    assert result.ok is True
    assert captured["payload"]["path"] == ""


def test_shared_terminal_path_is_refused_by_name(tmp_path, monkeypatch):
    shared = _make_terminal(tmp_path, "mt5-dev")
    probe, captured = _probe(tmp_path, monkeypatch)

    result = _verify(probe, terminal_path=str(shared))

    assert result.ok is False
    assert result.reason == "mt5_terminal_path_shared"
    assert result.probe_available is False
    assert captured == {}


def test_missing_terminal_path_is_refused_by_name(tmp_path, monkeypatch):
    probe, captured = _probe(tmp_path, monkeypatch)
    missing = tmp_path / f"mt5-bright{LOGIN}" / "terminal64.exe"

    result = _verify(probe, terminal_path=str(missing))

    assert result.ok is False
    assert result.reason == "mt5_terminal_path_missing"
    assert captured == {}


def test_ambiguous_dedicated_copies_are_refused(tmp_path, monkeypatch):
    _make_terminal(tmp_path, f"mt5-bright{LOGIN}")
    _make_terminal(tmp_path, f"mt5-other{LOGIN}")
    probe, captured = _probe(tmp_path, monkeypatch)

    result = _verify(probe)

    assert result.ok is False
    assert result.reason == "mt5_terminal_path_ambiguous"
    assert captured == {}


def test_probe_bound_to_other_terminal_is_not_identity_proof(
        tmp_path, monkeypatch):
    _make_terminal(tmp_path, f"mt5-bright{LOGIN}")
    other = str(tmp_path / "mt5-dec1556265")
    probe, _captured = _probe(
        tmp_path, monkeypatch, terminal_path_in_result=other)

    result = _verify(probe)

    assert result.ok is False
    assert result.reason == "mt5_terminal_path_mismatch"


def test_dedicated_terminal_path_convention(tmp_path):
    assert dedicated_terminal_path(LOGIN, tmp_path) == ("", "")
    exe = _make_terminal(tmp_path, f"mt5-bright{LOGIN}")
    assert dedicated_terminal_path(LOGIN, tmp_path) == (str(exe), "")
    # Non-numeric logins never resolve a folder by suffix guessing.
    assert dedicated_terminal_path("bright", tmp_path) == ("", "")


def test_verify_mt5_credentials_passes_terminal_path(monkeypatch):
    from accounts import live_authorization

    seen = {}

    class _Probe:
        def verify(self, *, venue, credentials, server, terminal_path=""):
            seen["terminal_path"] = terminal_path
            return SimpleNamespace(
                ok=True, login=LOGIN, server=SERVER, trade_mode=0,
                terminal_path=terminal_path, terminal_connected=True)

    monkeypatch.setattr(onboarding, "MT5Probe", _Probe)
    account = {"venue_login": LOGIN, "venue_server": SERVER}
    path = rf"C:\projac\TraderAIG\mt5-bright{LOGIN}\terminal64.exe"

    verified = live_authorization.verify_mt5_credentials(
        account, {"login": LOGIN, "password": "secret-pw-123", "server": SERVER},
        require_environment=True, terminal_path=path)

    assert seen["terminal_path"] == path
    assert verified["terminal_path"] == path
    assert verified["account_environment"] == "demo"


@pytest.mark.parametrize("folder", ["mt5", "mt5-portable"])
def test_template_folders_are_shared(tmp_path, monkeypatch, folder):
    shared = _make_terminal(tmp_path, folder)
    probe, captured = _probe(tmp_path, monkeypatch)

    result = _verify(probe, terminal_path=str(shared))

    assert result.reason == "mt5_terminal_path_shared"
    assert captured == {}
