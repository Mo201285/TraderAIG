"""Generation sync with per-execution learning (design phase 4).

Scorecard evidence triggers a generation proposal only -- no lab
run, no promotion, no clearance -- behind TRADERAIG_GENERATION_SYNC
(default off), with caps, the resource guard, December
monitor-only, and the Sunday audit retained.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.generation_sync import (  # noqa: E402
    GenerationSync, GenerationSyncError, evaluate_triggers,
    generation_sync_enabled_by_env)
from operations.per_execution_learning import (  # noqa: E402
    PerExecutionLearning)
from operations.per_execution_wiring import (  # noqa: E402
    record_paper_close)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import (  # noqa: E402
    ExecutionScorecardDB, GenerationProposalDB)

NOW = 1767225600.0


@pytest.fixture()
def session():
    s = bind_test_session()
    s.query(GenerationProposalDB).delete()
    s.query(ExecutionScorecardDB).delete()
    s.commit()
    yield s
    s.query(GenerationProposalDB).delete()
    s.query(ExecutionScorecardDB).delete()
    s.commit()
    s.close()


def _card(i, **over):
    card = {
        "account_id": "acct-1", "trade_ref": "rt-%d" % i,
        "strategy_id": "btcusd:ict:v3", "symbol": "BTCUSD",
        "mode": "monitor_only", "deviations": [],
        "stages": {
            "signal": {"evidence": {"timeframe": "M15"}},
            "gates": {"evidence": {
                "signals_evaluated": 20,
                "rejections": ["risk_line"]}},
        },
    }
    card.update(over)
    return card


def _seed(session, count, **over):
    learning = PerExecutionLearning(session, enabled=True)
    for i in range(count):
        ev = {
            "account_id": "acct-1", "trade_ref": "rt-%d" % i,
            "strategy_id": "btcusd:ict:v3", "symbol": "BTCUSD",
            "bar_age_seconds": 120.0, "timeframe": "M15",
            "exit_reason": "tp", "realized_pnl": 10.0,
            "recorded_pnl": 10.0,
        }
        ev.update(over)
        learning.record(ev, now=NOW + i)


def test_flag_defaults_off_and_evaluation_refuses(
        session, monkeypatch):
    monkeypatch.delenv("TRADERAIG_GENERATION_SYNC", raising=False)
    assert generation_sync_enabled_by_env() is False
    with pytest.raises(GenerationSyncError) as exc:
        GenerationSync(session).evaluate_account_family(
            "acct-1", "btcusd:ict:v3", "BTCUSD")
    assert exc.value.code == "generation_sync_disabled"
    assert session.query(GenerationProposalDB).count() == 0


def test_below_threshold_is_insufficient_sample_named():
    verdict = evaluate_triggers([_card(i) for i in range(29)])
    assert verdict["triggers_fired"] == []
    assert verdict["sample_state"] == "insufficient_sample"
    assert verdict["sunday_audit"] == "retained"
    assert verdict["live_effect"] == "none"


def test_thirty_tagged_trades_fire_closed_trades_trigger():
    verdict = evaluate_triggers([_card(i) for i in range(30)])
    assert verdict["triggers_fired"] == ["closed_trades_threshold"]
    assert verdict["tagged_closed_trades"] == 30


def test_untagged_legacy_cards_never_trigger():
    cards = [_card(i, stages={"signal": {"evidence": {}},
                              "gates": {"evidence": {}}})
             for i in range(40)]
    verdict = evaluate_triggers(cards)
    assert verdict["tagged_closed_trades"] == 0
    assert verdict["triggers_fired"] == []


def test_cost_and_gate_triggers_fire_on_registered_evidence():
    cost = [_card(i, deviations=["cost_model_underestimate"])
            for i in range(10)]
    assert "cost_deviation_threshold" in \
        evaluate_triggers(cost)["triggers_fired"]
    gates = [_card(0, stages={
        "signal": {"evidence": {"timeframe": "M15"}},
        "gates": {"evidence": {
            "signals_evaluated": 20,
            "rejections": ["geometry"] * 17}}})]
    verdict = evaluate_triggers(gates)
    assert "gate_rejection_threshold" in verdict["triggers_fired"]
    assert verdict["gate_rejection_ratio"] == pytest.approx(0.85)


def test_combined_accounts_and_families_refused_by_name():
    with pytest.raises(GenerationSyncError) as exc:
        evaluate_triggers([_card(0), _card(1, account_id="a2")])
    assert exc.value.code == "generation_never_combined"
    with pytest.raises(GenerationSyncError) as exc:
        evaluate_triggers([_card(0), _card(1, symbol="ETHUSD")])
    assert exc.value.code == "generation_family_required"


def test_december_cards_never_fire(session):
    _seed(session, 30, december_protected=True)
    result = GenerationSync(session, enabled=True) \
        .evaluate_account_family(
            "acct-1", "btcusd:ict:v3", "BTCUSD",
            free_memory_mb=500.0, now=NOW + 100)
    assert result["mode"] == "december_monitor_only"
    assert result["triggers_fired"] == []
    assert result["deferred"] == "december_monitor_only"
    assert result["proposal"] is None
    assert session.query(GenerationProposalDB).count() == 0


def test_fired_trigger_records_proposal_only_idempotent(session):
    _seed(session, 30)
    sync = GenerationSync(session, enabled=True)
    result = sync.evaluate_account_family(
        "acct-1", "btcusd:ict:v3", "BTCUSD",
        free_memory_mb=500.0, now=NOW + 100)
    proposal = result["proposal"]
    assert proposal["status"] == "proposed"
    assert proposal["triggers"] == ["closed_trades_threshold"]
    assert proposal["auto_promotion"] is False
    assert proposal["auto_clearance"] is False
    assert proposal["live_effect"] == "none"
    assert proposal["sunday_audit"] == "retained"
    again = sync.evaluate_account_family(
        "acct-1", "btcusd:ict:v3", "BTCUSD",
        free_memory_mb=500.0, now=NOW + 200)
    assert again["proposal"]["already_recorded"] is True
    assert session.query(GenerationProposalDB).count() == 1
    assert len(sync.proposals_for_account("acct-1")) == 1
    assert sync.proposals_for_account("acct-2") == []


def test_resource_guard_and_caps_defer_by_name(session):
    _seed(session, 30)
    sync = GenerationSync(session, enabled=True)
    low = sync.evaluate_account_family(
        "acct-1", "btcusd:ict:v3", "BTCUSD",
        free_memory_mb=60.0, now=NOW + 100)
    assert low["deferred"] == "resource_guard_deferred"
    assert low["proposal"] is None
    unmeasured = sync.evaluate_account_family(
        "acct-1", "btcusd:ict:v3", "BTCUSD",
        free_memory_mb=None, now=NOW + 100)
    assert unmeasured["deferred"] == "unmeasurable_named"
    assert session.query(GenerationProposalDB).count() == 0
    ok = sync.evaluate_account_family(
        "acct-1", "btcusd:ict:v3", "BTCUSD",
        free_memory_mb=500.0, now=NOW + 100)
    assert ok["proposal"] is not None
    _seed(session, 31)
    interval = sync.evaluate_account_family(
        "acct-1", "btcusd:ict:v3", "BTCUSD",
        free_memory_mb=500.0, now=NOW + 200)
    assert interval["deferred"] == "generation_min_interval"


def test_forbidden_action_refused_by_name(session):
    with pytest.raises(GenerationSyncError) as exc:
        GenerationSync(session, enabled=True) \
            .evaluate_account_family(
                "acct-1", "btcusd:ict:v3", "BTCUSD",
                requested_action="stage_promotion")
    assert exc.value.code == "generation_forbidden_action"


def test_paper_close_syncs_only_behind_flag(session, monkeypatch):
    monkeypatch.delenv("TRADERAIG_GENERATION_SYNC", raising=False)
    outcome = {"ticket": 7, "pattern": "btcusd:ict:v3",
               "symbol": "BTCUSD", "reason": "tp", "pnl": 10.0,
               "fees": 0.1}
    off = record_paper_close(
        outcome, "acct-1", session=session, enabled=True,
        december_protected=False, now=NOW)
    assert off["recorded"] is True
    assert off["generation_sync"]["state"] == \
        "generation_sync_disabled"
    assert session.query(GenerationProposalDB).count() == 0
    monkeypatch.setenv("TRADERAIG_GENERATION_SYNC", "1")
    on = record_paper_close(
        dict(outcome, ticket=8), "acct-1", session=session,
        enabled=True, december_protected=False, now=NOW + 1)
    assert on["recorded"] is True
    assert on["generation_sync"]["state"] == "insufficient_sample"
    assert on["generation_sync"]["proposal"] is None
    assert on["live_effect"] == "none"
