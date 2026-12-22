"""Tests for the live-state bridge pusher (scripts/live_state_sync.py).

The snapshot's readiness checks resolve owners through the in-memory
identity mirror, and a fresh process starts with an empty one -- so the
pusher must rehydrate before building the snapshot, or the site card
reports the owner checks as failed for every account (2026-12-02: the
card showed `owner_can_trade` and `risk_policy` refused for the demo
account that traded 30 trips in November).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import live_state_sync  # noqa: E402


def _env(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_CLOUD_URL",
                       "https://example.invalid")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", "bridge-token")


class _Client:
    def __init__(self, *args, **kwargs):
        pass

    def push_snapshot(self, snapshot):
        return {"received_at": 1796171405.0}


def test_push_rehydrates_identity_before_building_snapshot(monkeypatch):
    _env(monkeypatch)
    calls = []

    def fake_rehydrate():
        calls.append("rehydrate")
        return 21

    monkeypatch.setattr("governance.identity.identity.rehydrate",
                        fake_rehydrate)
    built = {}

    def fake_build(account_id):
        built["account_id"] = account_id
        assert calls == ["rehydrate"]
        return {"account_id": account_id}

    monkeypatch.setattr(live_state_sync, "build_snapshot", fake_build)
    monkeypatch.setattr(live_state_sync, "LiveStateClient", _Client)

    assert live_state_sync.main(
        ["push", "--account-id", "acct-1"]) == 0
    assert calls == ["rehydrate"]
    assert built == {"account_id": "acct-1"}


def test_push_continues_when_rehydrate_fails(monkeypatch, capsys):
    """A failed rehydrate only warns: the snapshot still carries the
    other checks, and the card degrades to the previous (false-refusal)
    state rather than going missing."""
    _env(monkeypatch)

    def failing_rehydrate():
        raise RuntimeError("db down")

    monkeypatch.setattr("governance.identity.identity.rehydrate",
                        failing_rehydrate)
    pushed = {}
    monkeypatch.setattr(
        live_state_sync, "build_snapshot",
        lambda account_id: {"account_id": account_id})

    class _RecordingClient(_Client):
        def push_snapshot(self, snapshot):
            pushed.update(snapshot)
            return {"received_at": 1796171405.0}

    monkeypatch.setattr(live_state_sync, "LiveStateClient",
                        _RecordingClient)

    assert live_state_sync.main(
        ["push", "--account-id", "acct-1"]) == 0
    assert pushed == {"account_id": "acct-1"}
    assert "rehydrate skipped" in capsys.readouterr().err


def _push_all_setup(monkeypatch):
    """One healthy snapshot; mirror streams stubbed per test."""
    _env(monkeypatch)
    monkeypatch.setattr(
        "governance.identity.identity.rehydrate", lambda: 1)
    monkeypatch.setattr(
        live_state_sync, "build_snapshot",
        lambda account_id: {"account_id": account_id})
    monkeypatch.setattr(live_state_sync, "LiveStateClient", _Client)
    monkeypatch.setattr(
        live_state_sync, "_all_push_account_ids", lambda: ["acct-1"])
    records = []
    monkeypatch.setattr(
        live_state_sync, "record_push_outcome",
        lambda **kwargs: records.append(kwargs))
    monkeypatch.setattr(
        live_state_sync, "live_state_log_path",
        lambda name: Path(name))
    for name in ("_cmd_push_lab_summary", "_cmd_push_venue_candles",
                 "_cmd_push_account_trips",
                 "_cmd_push_execution_telemetry"):
        monkeypatch.setattr(live_state_sync, name, lambda args: 0)
    return records


def test_push_all_names_timed_out_stream_and_continues(
        monkeypatch, capsys):
    """2026-12-22 audit: a hung mirror stream must not stall the
    5-minute cadence, and its failure must be named in the mirror
    log and the summary instead of an anonymous exit 1."""
    import time

    records = _push_all_setup(monkeypatch)
    ran = []

    def slow_lab(args):
        time.sleep(0.3)
        return 0

    monkeypatch.setattr(
        live_state_sync, "_cmd_push_lab_summary", slow_lab)
    monkeypatch.setattr(
        live_state_sync, "_cmd_push_venue_candles",
        lambda args: ran.append("venue") or 0)

    assert live_state_sync.main(
        ["push", "--all-managed",
         "--stream-timeout-seconds", "0.05"]) == 1
    assert ran == ["venue"]  # later streams still ran
    out = capsys.readouterr()
    assert "snapshot_failures=0" in out.out
    assert "stream_failures=lab-summary" in out.out
    assert "live_state_stream_timeout:lab-summary" in out.err
    named = [r for r in records
             if r.get("account_id") == "stream-lab-summary"]
    assert len(named) == 1
    assert named[0]["outcome"] == "failed"
    assert named[0]["error"].startswith(
        "live_state_stream_timeout:lab-summary:")


def test_push_all_names_stream_exception(monkeypatch, capsys):
    records = _push_all_setup(monkeypatch)

    def boom(args):
        raise RuntimeError("calendar exploded")

    monkeypatch.setattr(
        live_state_sync, "_cmd_push_account_trips", boom)

    assert live_state_sync.main(["push", "--all-managed"]) == 1
    out = capsys.readouterr()
    assert "stream_failures=account-trips" in out.out
    named = [r for r in records
             if r.get("account_id") == "stream-account-trips"]
    assert named and "RuntimeError:calendar exploded" in named[0]["error"]


def test_push_all_clean_summary(monkeypatch, capsys):
    _push_all_setup(monkeypatch)
    assert live_state_sync.main(["push", "--all-managed"]) == 0
    out = capsys.readouterr()
    assert "snapshot_failures=0" in out.out
    assert "stream_failures=none" in out.out
