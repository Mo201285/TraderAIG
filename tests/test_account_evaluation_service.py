"""Account evaluation service: briefs, judgements, proposals, resume/refuse.

The service is the operator's side of the cycle. Evidence gathering is
stubbed here: the service test proves the service's decisions, not the
ledger read -- `gather_facts_evidence` is covered by its own caller tests.
"""

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest  # noqa: E402
from accounts.evaluation import AccountEvaluationService, EvaluationError  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from risk.evaluation import EvaluationHaltStore  # noqa: E402

_EVIDENCE = {
    "round_trips": [
        {"round_trip_id": "rt1", "symbol": "BTCUSD", "strategy_id": "v1",
         "status": "closed", "net_pnl": 120.0, "fees": 4.0, "swap": 0.0},
        {"round_trip_id": "rt2", "symbol": "BTCUSD", "strategy_id": "v3",
         "status": "closed", "net_pnl": -300.0, "fees": 4.0, "swap": -2.0},
        {"round_trip_id": "rt3", "symbol": "BTCUSD", "strategy_id": "v3",
         "status": "closed", "net_pnl": -250.0, "fees": 4.0, "swap": 0.0},
        {"round_trip_id": "rt4", "symbol": "BTCUSD", "strategy_id": "v3",
         "status": "closed", "net_pnl": -200.0, "fees": 4.0, "swap": 0.0},
    ],
    "vetoes": [{"reason": "daily loss limit reached",
                "recorded_at": 1700000000.0}],
    "limits": {"max_risk_per_trade": 0.01, "max_daily_loss": 0.03,
               "max_drawdown": 0.10},
    "open_positions": [],
    "notes": [],
}


def _setup():
    store = EvaluationHaltStore(session=bind_test_session())
    service = AccountEvaluationService(store=store)
    account_id = f"acct-svc-{uuid.uuid4().hex[:12]}"
    halt = store.open_halt(account_id, trigger="trailing_drawdown",
                           daily_pnl=-200.0, peak_equity=100000.0,
                           current_equity=90000.0)
    return service, account_id, halt


def _brief(service, account_id, halt_id, monkeypatch):
    monkeypatch.setattr("accounts.evaluation.gather_facts_evidence",
                        lambda account_id, halt, **kwargs: _EVIDENCE)
    return service.generate_facts_brief(account_id, halt_id,
                                        decided_by="operator")


def test_generate_facts_brief_from_evidence(monkeypatch):
    service, account_id, halt = _setup()
    brief = _brief(service, account_id, halt["halt_id"], monkeypatch)
    assert brief["axes"]["quantitative"]["closed_round_trips"] == 4
    assert brief["axes"]["quantitative"]["realized_total"] == -630.0
    assert brief["diagnosis"]["primary"] == "strategy"
    stored = service.get_halt(account_id, halt["halt_id"])
    assert stored["facts_brief"]["diagnosis"]["primary"] == "strategy"


def test_learning_proposals_require_brief_first():
    service, account_id, halt = _setup()
    with pytest.raises(EvaluationError) as exc:
        service.generate_learning_proposals(account_id, halt["halt_id"])
    assert exc.value.code == "facts_brief_required"


def test_learning_proposals_are_proposals_only(monkeypatch):
    service, account_id, halt = _setup()
    _brief(service, account_id, halt["halt_id"], monkeypatch)
    proposals = service.generate_learning_proposals(account_id, halt["halt_id"])
    quarantine = [p for p in proposals if p["type"] == "quarantine_strategy"]
    assert quarantine and quarantine[0]["target"] == "v3"
    assert all(p["status"] == "proposed" for p in proposals)
    assert any(p["type"] == "lesson" for p in proposals)
    stored = service.get_halt(account_id, halt["halt_id"])
    assert stored["learning_proposals"][0]["type"] == "quarantine_strategy"


def test_record_judgements(monkeypatch):
    service, account_id, halt = _setup()
    recorded = service.record_judgements(
        account_id, halt["halt_id"],
        {"quantitative": "losses concentrated in v3",
         "diagnosis": "strategy v3 lost 750 over 3 trips"},
        decided_by="operator")
    assert len(recorded["operator_judgements"]) == 1
    entry = recorded["operator_judgements"][0]
    assert entry["judgements"]["diagnosis"] == "strategy v3 lost 750 over 3 trips"
    assert entry["decided_by"] == "operator"


def test_record_judgements_rejects_bad_axis_and_empty_text():
    service, account_id, halt = _setup()
    with pytest.raises(EvaluationError) as exc:
        service.record_judgements(account_id, halt["halt_id"],
                                  {"nonsense": "x"})
    assert exc.value.code == "invalid_judgements"
    with pytest.raises(EvaluationError):
        service.record_judgements(account_id, halt["halt_id"],
                                  {"diagnosis": "   "})


def test_resume_with_conditions():
    service, account_id, halt = _setup()
    resumed = service.resume(
        account_id, halt["halt_id"],
        {"max_risk_per_trade": 0.005, "excluded_strategy_ids": ["v3"],
         "probationary_until": "2026-12-15", "monitoring": True,
         "notes": "watch v3"},
        decided_by="operator")
    assert resumed["status"] == "resumed"
    assert resumed["resume_conditions"]["excluded_strategy_ids"] == ["v3"]
    assert resumed["resume_conditions"]["probationary_until"] == "2026-12-15"


def test_resume_rejects_unknown_field_and_widened_risk():
    service, account_id, halt = _setup()
    with pytest.raises(EvaluationError) as exc:
        service.resume(account_id, halt["halt_id"], {"surprise": 1})
    assert exc.value.code == "invalid_conditions"
    with pytest.raises(EvaluationError):
        service.resume(account_id, halt["halt_id"],
                       {"max_risk_per_trade": 0.02})
    assert service.get_halt(account_id, halt["halt_id"])["status"] == "open"


def test_resume_twice_fails():
    service, account_id, halt = _setup()
    service.resume(account_id, halt["halt_id"], {})
    with pytest.raises(EvaluationError) as exc:
        service.resume(account_id, halt["halt_id"], {})
    assert exc.value.code == "halt_not_open"


def test_refuse_keeps_halt_open():
    service, account_id, halt = _setup()
    recorded = service.refuse(account_id, halt["halt_id"],
                              "needs more evidence", decided_by="operator")
    assert recorded["status"] == "open"
    entry = recorded["operator_judgements"][0]
    assert entry["judgements"]["decision"].startswith("refused:")
    assert service.get_halt(account_id, halt["halt_id"])["status"] == "open"


def test_get_halt_wrong_account_is_not_found():
    service, account_id, halt = _setup()
    with pytest.raises(EvaluationError) as exc:
        service.get_halt("acct-someone-else", halt["halt_id"])
    assert exc.value.code == "halt_not_found"
    assert exc.value.status_code == 404


def test_list_halts_summary():
    service, account_id, halt = _setup()
    summaries = service.list_halts(account_id)
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary["halt_id"] == halt["halt_id"]
    assert summary["status"] == "open"
    assert summary["has_facts_brief"] is False
    assert summary["judgements"] == 0
    assert service.list_halts("acct-nobody-here") == []
