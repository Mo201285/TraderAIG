"""Scorecard operator surface route (2026-12-16).

GET /device/accounts/{id}/scorecards is read-only, one account only
(totals never combined), alerts visibility only, December accounts
monitor-only, and a disabled flag is a named state -- never zero
cards pretending to be a measurement.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import operations.api as api_module  # noqa: E402
import operations.per_execution_wiring as wiring  # noqa: E402
import persistence.db as db_module  # noqa: E402
from operations.per_execution_learning import (  # noqa: E402
    PerExecutionLearning)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import ExecutionScorecardDB  # noqa: E402

NOW = 1767225600.0


@pytest.fixture()
def session(monkeypatch):
    s = bind_test_session()
    s.query(ExecutionScorecardDB).delete()
    s.commit()
    monkeypatch.setattr(db_module, "make_live_session", lambda: s)
    monkeypatch.setattr(
        api_module, "_device_account_context",
        lambda account_id: {
            "ok": True, "source": "device-persistence",
            "account_id": account_id, "account_login": "1556265",
            "venue": "mt5", "as_of": "2026-12-16T00:00:00Z"})
    yield s
    s.query(ExecutionScorecardDB).delete()
    s.commit()
    s.close()


def _seed(session, account_id, trade_ref, now, **over):
    evidence = {
        "account_id": account_id, "trade_ref": trade_ref,
        "strategy_id": "btcusd:ict:v3", "symbol": "BTCUSD",
        "exit_reason": "tp", "december_protected": True,
    }
    evidence.update(over)
    return PerExecutionLearning(session, enabled=True).record(
        evidence, now=now)


def test_flag_off_is_named_state_not_zero_cards(session, monkeypatch):
    monkeypatch.delenv("TRADERAIG_PER_EXECUTION_LEARNING",
                       raising=False)
    monkeypatch.setattr(wiring, "is_december_protected",
                        lambda account_id: True)
    body = api_module.device_account_scorecards("acct-1")
    assert body["enabled"] is False
    assert body["state"] == "per_execution_learning_disabled"
    assert body["scorecards"] == []
    assert body["december_monitor_only"] is True
    assert body["authority"] == "visibility_only"
    assert body["live_effect"] == "none"


def test_cards_one_account_login_key_merged_alerts_visible(
        session, monkeypatch):
    monkeypatch.setenv("TRADERAIG_PER_EXECUTION_LEARNING", "1")
    monkeypatch.setattr(wiring, "is_december_protected",
                        lambda account_id: True)
    _seed(session, "acct-1", "paper:1", NOW)
    _seed(session, "1556265", "recommendation:a-1", NOW + 60,
          bar_age_seconds=3600.0, timeframe="M15")
    _seed(session, "other-acct", "paper:9", NOW + 120)
    body = api_module.device_account_scorecards("acct-1")
    assert body["enabled"] is True
    assert body["state"] == "december_monitor_only"
    assert body["scorecard_keys"] == ["acct-1", "1556265"]
    refs = [c["trade_ref"] for c in body["scorecards"]]
    assert refs == ["recommendation:a-1", "paper:1"]
    assert all(c["live_effect"] == "none"
               for c in body["scorecards"])
    assert all(c["proposals"] == [] for c in body["scorecards"])
    safety = body["safety_alerts"]
    assert [a["code"] for a in safety] == ["signal_on_stale_bars"]
    assert safety[0]["authority"] == "visibility_only"
    assert body["pattern"]["trades_in_window"] == 2
    assert body["pattern"]["sample_state"] == "insufficient_sample"
    assert body["pattern"]["alerts"] == []


def test_route_is_registered_read_only_get():
    methods = set()
    for route in api_module.app.routes:
        if getattr(route, "path", "") == \
                "/device/accounts/{account_id}/scorecards":
            methods |= set(getattr(route, "methods", set()) or set())
    assert methods == {"GET"}
