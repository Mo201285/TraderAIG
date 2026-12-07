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
