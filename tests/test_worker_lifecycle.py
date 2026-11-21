"""Tests for the observability-only worker lifecycle sidecar.

The subject is deliberately narrow: one JSON line per lifecycle event survives
on disk even when a native MT5 crash produces no Python traceback, and the
watchdog reports a recorded-but-dead worker without touching its runtime row.
No process is started or stopped and no account state is edited.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts import worker_lifecycle as wl  # noqa: E402


@pytest.fixture
def sidecar_dir(monkeypatch, tmp_path):
    """Redirect the sidecar log into a temp dir so tests never touch logs/."""
    monkeypatch.setattr(wl, "LOG_DIR", str(tmp_path))
    return tmp_path


def test_lifecycle_path_uses_short_id_only():
    path = wl.lifecycle_path("acct-abcdef1234567890")
    assert path.endswith("account-acct-abcdef1.lifecycle.log")
    # A full/credential-bearing id must never appear in the path.
    assert "abcdef1234567890" not in path


def test_record_writes_one_json_line_with_event_and_pid(sidecar_dir):
    entry = wl.record("acct-abcdef1234567890", "started", port=8100, watch=True)
    lines = (sidecar_dir / "account-acct-abcdef1.lifecycle.log").read_text(
        encoding="utf-8").splitlines()
    assert len(lines) == 1
    stored = json.loads(lines[0])
    assert stored["event"] == "started"
    assert stored["port"] == 8100
    assert stored["watch"] is True
    assert stored["pid"] == entry["pid"]
    assert stored["account_id"] == "acct-abcdef1234567890"
    assert "utc" in stored


def test_record_never_raises_on_bad_log_dir(monkeypatch, tmp_path):
    # Point the log dir at a path that cannot be created (a file, not a dir).
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(wl, "LOG_DIR", str(blocker / "child"))
    entry = wl.record("acct-1", "exit", return_code=0)  # must not raise
    assert entry["event"] == "exit"
    assert "write_error" in entry


class _Supervisor:
    def __init__(self, **view):
        self._view = {"known_connection": True, "pid": 4242, "port": 8100,
                      "process_alive": False, "status": "starting",
                      "last_heartbeat_at": None, "last_error": None}
        self._view.update(view)

    def runtime(self, account_id):
        return dict(self._view)


def test_watchdog_reports_dead_process_and_logs_reason(sidecar_dir, monkeypatch):
    monkeypatch.setattr(wl, "_port_listening", lambda port: False)
    report = wl.watchdog_report("acct-abcdef1234567890",
                                supervisor=_Supervisor(process_alive=False))
    assert report["status"] == "process_dead"
    assert report["pid"] == 4242
    assert report["logged"]["status"] == "process_dead"
    lines = (sidecar_dir / "account-acct-abcdef1.lifecycle.log").read_text(
        encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["event"] == "watchdog"


def test_watchdog_ok_does_not_write_a_line(sidecar_dir, monkeypatch):
    monkeypatch.setattr(wl, "_port_listening", lambda port: True)
    report = wl.watchdog_report(
        "acct-abcdef1234567890",
        supervisor=_Supervisor(process_alive=True))
    assert report["status"] == "ok"
    assert "logged" not in report
    path = sidecar_dir / "account-acct-abcdef1.lifecycle.log"
    assert not path.exists()


def test_watchdog_no_connection(sidecar_dir):
    report = wl.watchdog_report("acct-1", supervisor=_Supervisor(
        known_connection=False, pid=None, port=None))
    assert report["status"] == "no_connection"


def test_main_requires_account_id(capsys):
    assert wl.main([]) == 2
    assert "account-id is required" in capsys.readouterr().err


def test_main_returns_nonzero_when_worker_dead(sidecar_dir, monkeypatch, capsys):
    import accounts.supervisor as sup

    class _Realish:
        def runtime(self, account_id):
            return {"known_connection": True, "pid": 999999, "port": 65530,
                    "process_alive": False, "status": "starting",
                    "last_heartbeat_at": None, "last_error": None}

    monkeypatch.setattr(sup, "AccountSupervisor", _Realish)
    monkeypatch.setattr(wl, "_port_listening", lambda port: False)
    rc = wl.main(["--account-id", "acct-abcdef1234567890"])
    assert rc == 1
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "process_dead"
