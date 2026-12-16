"""Per-execution wiring: paper + recommendations first (2026-12-16).

The scorecard caller fires only on a paper close (desk carrying an
account id) and on a settled recommendation, behind
TRADERAIG_PER_EXECUTION_LEARNING (default off). December accounts
are monitor-only with no proposal; every card is visibility only.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.per_execution_wiring import (  # noqa: E402
    is_december_protected, record_paper_close,
    record_recommendation_settlement)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import ExecutionScorecardDB  # noqa: E402

NOW = 1767225600.0


@pytest.fixture()
def session():
    s = bind_test_session()
    s.query(ExecutionScorecardDB).delete()
    s.commit()
    yield s
    s.query(ExecutionScorecardDB).delete()
    s.commit()
    s.close()


def _paper_outcome(**over):
    outcome = {
        "ticket": "t-1", "symbol": "BTCUSD", "direction": "long",
        "entry": 100.0, "exit": 110.0, "reason": "tp", "size": 0.1,
        "sl": 95.0, "tp": 110.0, "pnl": 99.0, "fees": 1.0,
        "bars_held": 4, "school": "ict", "pattern": "btcusd:ict:v3",
        "regime_key": "trend", "timestamp": NOW,
    }
    outcome.update(over)
    return outcome


def _settled(**over):
    record = {
        "alert_id": "a-1", "account": "acct-9",
        "strategy_id": "btcusd:ict:v3", "symbol": "BTCUSD",
        "timeframe": "M15", "venue": "mt5", "status": "won",
        "risk_usd": 100.0,
        "outcome": {"status": "won", "r": 2.0, "entry_bar": NOW,
                    "path": ["entry", "tp1", "tp2"]},
    }
    record.update(over)
    return record


def test_flag_off_records_nothing(session, monkeypatch):
    monkeypatch.delenv("TRADERAIG_PER_EXECUTION_LEARNING",
                       raising=False)
    paper = record_paper_close(_paper_outcome(), "acct-1",
                               session=session, now=NOW)
    rec = record_recommendation_settlement(_settled(),
                                           session=session, now=NOW)
    assert paper == {"recorded": False,
                     "reason": "per_execution_learning_disabled",
                     "live_effect": "none"}
    assert rec["recorded"] is False
    assert session.query(ExecutionScorecardDB).count() == 0


def test_paper_close_records_card_when_enabled(session):
    result = record_paper_close(_paper_outcome(), "acct-1",
                                session=session, enabled=True,
                                december_protected=False, now=NOW)
    assert result["recorded"] is True
    card = result["card"]
    assert card["account_id"] == "acct-1"
    assert card["trade_ref"] == "paper:t-1"
    assert card["mode"] == "monitor_only"
    assert card["live_effect"] == "none"
    assert card["proposals"] == [] and card["auto_changes"] == []
    assert card["stages"]["exit"]["verdict"] == "as_designed"
    # settlement honestly unmeasurable: one number, not two
    assert card["stages"]["settlement"]["verdict"] == \
        "unmeasurable_named"
    assert session.query(ExecutionScorecardDB).count() == 1


def test_paper_close_without_account_records_nothing(session):
    # the backtest desk: replay never writes scorecards
    result = record_paper_close(_paper_outcome(), "",
                                session=session, enabled=True,
                                now=NOW)
    assert result["recorded"] is False
    assert result["reason"] == "scorecard_account_required"
    assert session.query(ExecutionScorecardDB).count() == 0


def test_paper_close_is_idempotent_per_ticket(session):
    first = record_paper_close(_paper_outcome(), "acct-1",
                               session=session, enabled=True,
                               december_protected=False, now=NOW)
    second = record_paper_close(_paper_outcome(), "acct-1",
                                session=session, enabled=True,
                                december_protected=False, now=NOW)
    assert first["card"]["already_recorded"] is False
    assert second["card"]["already_recorded"] is True
    assert session.query(ExecutionScorecardDB).count() == 1


def test_december_paper_close_is_monitor_only_no_proposal(session):
    result = record_paper_close(_paper_outcome(), "1556265",
                                session=session, enabled=True,
                                now=NOW)
    assert result["recorded"] is True
    assert result["card"]["mode"] == "december_monitor_only"
    assert result["card"]["proposals"] == []


def test_settled_recommendation_records_card(session):
    result = record_recommendation_settlement(
        _settled(), session=session, enabled=True,
        december_protected=False, now=NOW)
    assert result["recorded"] is True
    card = result["card"]
    assert card["trade_ref"] == "recommendation:a-1"
    assert card["stages"]["exit"]["verdict"] == "as_designed"
    # advisory: no order exists, so no fill_without_order alert
    assert card["alerts"] == []
    assert session.query(ExecutionScorecardDB).count() == 1


@pytest.mark.parametrize("status", ["open", "entered", "revoked"])
def test_unsettled_recommendation_is_never_scored(session, status):
    result = record_recommendation_settlement(
        _settled(status=status), session=session, enabled=True,
        december_protected=False, now=NOW)
    assert result["recorded"] is False
    assert result["reason"] == "recommendation_not_settled"
    assert session.query(ExecutionScorecardDB).count() == 0


def test_december_recommendation_is_monitor_only(session):
    result = record_recommendation_settlement(
        _settled(account="1848210"), session=session, enabled=True,
        now=NOW)
    assert result["recorded"] is True
    assert result["card"]["mode"] == "december_monitor_only"
    assert result["card"]["proposals"] == []


def test_december_protection_reads_clearance_file():
    assert is_december_protected("1556265") is True
    assert is_december_protected("1848210") is True
    assert is_december_protected("acct-1") is False
    assert is_december_protected("") is False


def test_december_protection_fails_closed_on_unreadable_file():
    assert is_december_protected(
        "acct-1", clearance_path="/nonexistent/cleared.json") is True


def test_record_failure_is_named_never_raised(session):
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise RuntimeError("db down")

    result = record_paper_close(_paper_outcome(), "acct-1",
                                session=BrokenSession(), enabled=True,
                                december_protected=False, now=NOW)
    assert result["recorded"] is False
    assert result["reason"] == "scorecard_record_failed"
