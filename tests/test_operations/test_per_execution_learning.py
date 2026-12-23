"""Per-execution learning phase 1 (design adopted 2026-12-16).

Scorecard per settled trade over seven truth-chain stages, named
verdicts, safety alerts visibility-only, pattern alerts by
pre-registered sample, December monitor-only, no auto changes,
behind TRADERAIG_PER_EXECUTION_LEARNING (default off).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.per_execution_learning import (  # noqa: E402
    STAGES, PerExecutionError, PerExecutionLearning, evaluate_trade,
    pattern_alerts, per_execution_enabled_by_env)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import ExecutionScorecardDB  # noqa: E402
from persistence.models_trades import (  # noqa: E402
    RoundTripRecord, TradeDealRecord)

NOW = 1767225600.0


@pytest.fixture()
def session():
    s = bind_test_session()
    s.query(ExecutionScorecardDB).delete()
    s.query(RoundTripRecord).delete()
    s.query(TradeDealRecord).delete()
    s.commit()
    yield s
    s.query(ExecutionScorecardDB).delete()
    s.query(RoundTripRecord).delete()
    s.query(TradeDealRecord).delete()
    s.commit()
    s.close()


@pytest.fixture()
def learning(session):
    return PerExecutionLearning(session, enabled=True)


def _evidence(**over):
    ev = {
        "account_id": "acct-1", "trade_ref": "rt-1",
        "strategy_id": "btcusd:ict:v3", "symbol": "BTCUSD",
        "bar_age_seconds": 120.0, "bar_source": "venue",
        "expected_bar_source": "venue", "timeframe": "M15",
        "gate_rejections": ["risk_line"], "signals_evaluated": 20,
        "order_latency_seconds": 5.0, "size_risk_pct": 0.8,
        "computed_size": 0.10, "actual_size": 0.10,
        "has_order": True, "has_fill": True,
        "slippage_actual": 0.0002, "slippage_assumed": 0.0002,
        "cost_actual": 0.10, "cost_model": 0.10,
        "management_deviation": False, "guard_intervention": False,
        "exit_reason": "tp", "realized_r": 2.0,
        "realized_pnl": 200.0, "recorded_pnl": 200.0,
    }
    ev.update(over)
    return ev


def test_flag_defaults_off_and_recording_refuses(session, monkeypatch):
    monkeypatch.delenv("TRADERAIG_PER_EXECUTION_LEARNING",
                       raising=False)
    assert per_execution_enabled_by_env() is False
    off = PerExecutionLearning(session)
    assert off.enabled is False
    with pytest.raises(PerExecutionError) as exc:
        off.record(_evidence(), now=NOW)
    assert exc.value.code == "per_execution_learning_disabled"
    assert session.query(ExecutionScorecardDB).count() == 0


def test_clean_trade_scores_as_designed_on_all_seven_stages():
    card = evaluate_trade(_evidence())
    assert tuple(card["stages"]) == STAGES
    assert {s["verdict"] for s in card["stages"].values()} == {
        "as_designed"}
    assert card["deviations"] == [] and card["alerts"] == []
    assert card["live_effect"] == "none"
    assert card["auto_changes"] == [] and card["proposals"] == []


def test_missing_measurement_is_named_never_success():
    card = evaluate_trade({"account_id": "a", "trade_ref": "t"})
    assert {s["verdict"] for s in card["stages"].values()} == {
        "unmeasurable_named"}
    assert sorted(card["unmeasurable"]) == sorted(STAGES)
    assert card["alerts"] == []


def test_card_requires_trade_reference():
    with pytest.raises(PerExecutionError) as exc:
        evaluate_trade({"account_id": "a"})
    assert exc.value.code == "scorecard_trade_reference_required"


def test_safety_deviations_alert_immediately_visibility_only():
    card = evaluate_trade(_evidence(
        bar_age_seconds=7200.0, size_risk_pct=2.5,
        has_order=False, recorded_pnl=150.0))
    codes = {a["code"] for a in card["alerts"]}
    assert codes == {"signal_on_stale_bars", "size_over_risk_limit",
                     "fill_without_order", "settlement_mismatch"}
    assert {a["authority"] for a in card["alerts"]} == {
        "visibility_only"}
    assert {a["kind"] for a in card["alerts"]} == {
        "safety_immediate"}
    assert card["auto_changes"] == []


def test_pattern_deviations_are_named_per_stage():
    card = evaluate_trade(_evidence(
        bar_source="cloud", gate_rejections=["x"] * 19,
        order_latency_seconds=600.0, actual_size=0.20,
        slippage_actual=0.001, cost_actual=0.50,
        management_deviation=True, exit_reason="mystery"))
    assert card["stages"]["signal"]["deviation_code"] == \
        "signal_source_mismatch"
    assert card["stages"]["gates"]["deviation_code"] == \
        "gate_rejection_spike"
    # size deviation is reported before latency (both present)
    assert card["stages"]["order"]["deviation_code"] == \
        "size_deviation"
    assert card["stages"]["fill"]["deviation_code"] == \
        "fill_slippage_breach"
    assert card["stages"]["management"]["deviation_code"] == \
        "management_deviation"
    assert card["stages"]["exit"]["deviation_code"] == \
        "exit_reason_unexpected"
    assert card["alerts"] == []  # patterns never alert on one trade


def test_pattern_alerts_need_sample_or_three_consecutive():
    def card(i, dev):
        return evaluate_trade(_evidence(
            trade_ref=f"rt-{i}", cost_actual=0.50 if dev else 0.10,
            slippage_actual=0.0002))
    few = [card(1, True), card(2, False)]
    out = pattern_alerts(few)
    assert out["sample_state"] == "insufficient_sample"
    assert out["alerts"] == []
    three = [card(i, True) for i in range(3)]
    out = pattern_alerts(three)
    assert [a["code"] for a in out["alerts"]] == [
        "cost_model_underestimate"]
    assert out["alerts"][0]["trigger"] == "consecutive"
    ten = [card(i, i % 3 == 0) for i in range(10)]
    out = pattern_alerts(ten)
    assert out["sample_state"] == "sufficient"
    assert out["alerts"][0]["trigger"] == "sample_threshold"
    assert out["live_effect"] == "none"


def test_pattern_alerts_refuse_combined_accounts():
    a = evaluate_trade(_evidence(account_id="a"))
    b = evaluate_trade(_evidence(account_id="b", trade_ref="rt-2"))
    with pytest.raises(PerExecutionError) as exc:
        pattern_alerts([a, b])
    assert exc.value.code == "scorecards_never_combined"


def test_december_is_monitor_only_with_no_proposals():
    card = evaluate_trade(_evidence(december_protected=True,
                                    bar_age_seconds=7200.0))
    assert card["mode"] == "december_monitor_only"
    assert card["proposals"] == [] and card["auto_changes"] == []
    assert card["alerts"][0]["authority"] == "visibility_only"


def test_record_is_idempotent_per_account_trade(learning, session):
    first = learning.record(_evidence(), now=NOW)
    second = learning.record(_evidence(), now=NOW + 60)
    assert first["already_recorded"] is False
    assert second["already_recorded"] is True
    assert first["scorecard_id"] == second["scorecard_id"]
    assert session.query(ExecutionScorecardDB).count() == 1
    cards = learning.cards_for_account("acct-1")
    assert len(cards) == 1 and cards[0]["live_effect"] == "none"
    assert learning.cards_for_account("other") == []


def test_record_round_trip_derives_from_truth_chain(
        learning, session):
    session.add(TradeDealRecord(
        deal_id="deal-exit", account_id="acct-1", venue="mt5",
        symbol="BTCUSD", side="sell", deal_kind="fill",
        close_reason="tp", close_reason_raw=5, pnl=200.0))
    session.add(RoundTripRecord(
        round_trip_id="rt-hist", account_id="acct-1", venue="mt5",
        symbol="BTCUSD", side="buy", strategy_id="btcusd:ict:v3",
        entry_deal_id="deal-entry", exit_deal_id="deal-exit",
        net_pnl=200.0, duration_seconds=3600.0, status="closed"))
    session.commit()
    card = learning.record_round_trip(
        "rt-hist", december_protected=True, now=NOW)
    assert card["mode"] == "december_monitor_only"
    assert card["stages"]["exit"]["verdict"] == "as_designed"
    assert card["stages"]["settlement"]["verdict"] == "as_designed"
    # stages the records do not cover stay named-unmeasurable
    assert card["stages"]["signal"]["verdict"] == \
        "unmeasurable_named"
    assert card["alerts"] == []


def test_record_round_trip_unknown_refuses_by_name(learning):
    with pytest.raises(PerExecutionError) as exc:
        learning.record_round_trip("rt-missing", now=NOW)
    assert exc.value.code == "round_trip_not_found"

def test_exit_reason_vocabulary_correct_mt5_and_unknown_named():
    for reason in ("client", "mobile", "web", "expert", "sl", "tp",
                   "so", "rollover", "vmargin", "split"):
        card = evaluate_trade(_evidence(exit_reason=reason))
        assert card["stages"]["exit"]["verdict"] == "as_designed", reason
    card = evaluate_trade(_evidence(exit_reason="unknown_99"))
    assert card["stages"]["exit"]["deviation_code"] == \
        "exit_reason_unexpected"
