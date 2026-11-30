"""Evaluation-halt persistence: one row per halt, open = no resume decision."""

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import EvaluationHaltRepository  # noqa: E402
from risk.evaluation import EvaluationHaltStore  # noqa: E402


def _store():
    return EvaluationHaltStore(session=bind_test_session())


def _account():
    return f"acct-halt-{uuid.uuid4().hex[:12]}"


def test_round_trip_and_open_halt():
    store = _store()
    account_id = _account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown",
                           daily_pnl=-200.0, peak_equity=100000.0,
                           current_equity=90000.0)
    assert halt["status"] == "open"
    assert halt["halt_id"].startswith("halt_")
    assert halt["drawdown_pct_at_halt"] is not None
    assert abs(halt["drawdown_pct_at_halt"] - 0.10) < 1e-9
    assert store.get_open_halt(account_id)["halt_id"] == halt["halt_id"]
    # The repository reads the same row back, independently of the store.
    row = EvaluationHaltRepository(bind_test_session()).get_halt(halt["halt_id"])
    assert row["account_id"] == account_id
    assert row["status"] == "open"


def test_open_halt_is_idempotent_per_account():
    store = _store()
    account_id = _account()
    first = store.open_halt(account_id, trigger="trailing_drawdown")
    second = store.open_halt(account_id, trigger="trailing_drawdown")
    assert first["halt_id"] == second["halt_id"]
    assert len(store.list_halts(account_id)) == 1


def test_resume_closes_and_allows_a_later_halt():
    store = _store()
    account_id = _account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown")
    resumed = store.resume(halt["halt_id"],
                           conditions={"max_risk_per_trade": 0.005},
                           decided_by="operator-1")
    assert resumed["status"] == "resumed"
    assert resumed["resume_decision"] == "resumed"
    assert resumed["resume_conditions"] == {"max_risk_per_trade": 0.005}
    assert resumed["decided_by"] == "operator-1"
    assert resumed["decided_at"] is not None
    assert store.get_open_halt(account_id) is None
    second = store.open_halt(account_id, trigger="trailing_drawdown")
    assert second["halt_id"] != halt["halt_id"]


def test_resume_twice_is_an_error():
    store = _store()
    account_id = _account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown")
    store.resume(halt["halt_id"], conditions={})
    with pytest.raises(ValueError, match="not open"):
        store.resume(halt["halt_id"], conditions={})


def test_unknown_resume_condition_field_rejected():
    store = _store()
    account_id = _account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown")
    with pytest.raises(ValueError, match="unknown resume condition"):
        store.resume(halt["halt_id"], conditions={"max_leverage": 5})
    assert store.get_open_halt(account_id) is not None  # still open


def test_facts_brief_and_judgements_recorded():
    store = _store()
    account_id = _account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown")
    brief = {"halt_id": halt["halt_id"], "diagnosis": {"primary": "strategy"}}
    store.record_facts_brief(halt["halt_id"], brief)
    store.record_judgements(halt["halt_id"], {"diagnosis": "strategy v3 lost"})
    store.record_learning_proposals(halt["halt_id"], [
        {"type": "quarantine_strategy", "target": "v3", "status": "proposed"}])
    stored = store.get_halt(halt["halt_id"])
    assert stored["facts_brief"] == brief
    assert len(stored["operator_judgements"]) == 1
    entry = stored["operator_judgements"][0]
    assert entry["judgements"] == {"diagnosis": "strategy v3 lost"}
    assert stored["learning_proposals"][0]["target"] == "v3"


def test_get_unknown_halt_returns_none():
    assert _store().get_halt("halt_does_not_exist") is None
    assert _store().get_open_halt(_account()) is None
