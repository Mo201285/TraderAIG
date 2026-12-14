"""Phase 9 API surface tests (M9.4 quality monitoring + M9.5 review loop)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest
from fastapi import HTTPException

from research.strategy_lab.contracts import (
    ExitReason,
    OosSplit,
    PromotionStage,
    SpreadBucket,
    StrategyFamily,
    TradeObservation,
    VolatilityBucket,
)
from research.strategy_lab.registry import StrategyRegistry
from research.strategy_lab.validation import ValidationLab

import operations.api as api
from operations.quality import (
    ReviewLoop,
    confluence_quality,
    macro_freshness,
    ownership_snapshot,
)

strategy_v0 = "xauusd:ict_liquidity_sweep_reversal:v0:m15"
strategy_v1 = "xauusd:ict_liquidity_sweep_reversal:v1:m15"


def _passing_report(strategy_id=strategy_v0):
    def _r(i):
        return -0.5 if i % 5 == 4 else 0.7

    obs = [
        TradeObservation(
            experiment_id="e", strategy_id=strategy_id,
            family=StrategyFamily.OB_MITIGATION, variant_hash="h",
            asset="XAUUSD", htf_tf="H1", setup_tf="M15", trigger_tf="M15",
            session="london", weekday=2, regime="bullish/normal",
            volatility_bucket=VolatilityBucket.MEDIUM,
            spread_bucket=SpreadBucket.NORMAL,
            entry_type="matrix_pool", sl_model="lt", tp_model="zt",
            pattern_geometry="", macro_state="",
            mfe_r=1.0, mae_r=-0.5,
            exit_reason=ExitReason.TARGET if _r(i) > 0 else ExitReason.STOP,
            oos_split=(OosSplit.OUT_OF_SAMPLE if i >= 30 else OosSplit.IN_SAMPLE),
            walkforward_window=i % 2,
            pnl=_r(i), r_multiple=_r(i))
        for i in range(40)
    ]
    return ValidationLab().evaluate(strategy_id, "XAUUSD", obs)


@pytest.fixture()
def lab_env(tmp_path, monkeypatch):
    """tmp lab data dir with a validated PAPER entry + a failing CANDIDATE."""
    registry = StrategyRegistry(str(tmp_path / "registry.json"))
    live = _passing_report(strategy_v0)
    registry.register(strategy_v0, "h",
                      StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL, "XAUUSD",
                      initial=PromotionStage.PAPER, validation=live,
                      instrument_type="commodity")
    notyet = _passing_report(strategy_v1)
    notyet.gates["positive_ev"] = False
    notyet.passed = False
    registry.register(strategy_v1, "h",
                      StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL, "XAUUSD",
                      initial=PromotionStage.CANDIDATE, validation=notyet)
    monkeypatch.setattr(api, "LAB_DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture()
def ledger_snapshot():
    """Restore the shared in-memory ledger after each mutating test."""
    saved = list(api.ledger._records)
    yield
    api.ledger._records[:] = saved


@pytest.fixture()
def board_history_snapshot():
    from schools.board import school_board
    saved = list(school_board._confluence_history)
    yield school_board
    school_board._confluence_history.clear()
    school_board._confluence_history.extend(saved)


# ---------------------------------------------------------------------------
# M9.4 monitors (pure functions)
# ---------------------------------------------------------------------------

def test_macro_freshness_verdicts():
    stale = macro_freshness({"configured": False})
    assert stale["status"] == "degraded" and stale["ok"] is False
    fresh = macro_freshness({"configured": True, "stale_seconds": 10,
                             "source_status": "env_runtime", "event_count": 2,
                             "risk_off": False, "risk_on": False})
    assert fresh["status"] == "healthy" and fresh["ok"] is True
    old = macro_freshness({"configured": True, "stale_seconds": 2000,
                           "source_status": "env_runtime", "event_count": 2,
                           "risk_off": False, "risk_on": False},
                          refresh_seconds=300.0)
    assert old["status"] == "watch" and old["ok"] is False


def test_ownership_snapshot_flags_integrity(lab_env, ledger_snapshot):
    from learning.experience import ExperienceRecord
    api.ledger.clear()
    api.ledger._records.append(ExperienceRecord(
        record_id="sys-1", decision_id="d", timestamp=0.0,
        actual_result={"filled": True, "pnl": 1.0, "origin": "system"}))
    api.ledger._records.append(ExperienceRecord(
        record_id="man-1", decision_id="d", timestamp=0.0,
        actual_result={"filled": True, "pnl": 2.0, "origin": "manual"}))
    ok = ownership_snapshot(api.ledger._records)
    assert ok["status"] == "healthy" and ok["by_origin"] == {"system": 1,
                                                             "manual": 1}
    api.ledger._records.append(ExperienceRecord(
        record_id="rogue-1", decision_id="d", timestamp=0.0,
        actual_result={"filled": True, "pnl": 3.0, "origin": "subscriber"}))
    bad = ownership_snapshot(api.ledger._records)
    assert bad["status"] == "degraded"
    assert any("unknown origin" in p for p in bad["problems"])


def test_confluence_quality_verdicts():
    empty = confluence_quality([])
    assert empty["status"] == "degraded" and empty["sampled"] == 0
    multi = [{"kind": "multi_source", "confidence": 0.8, "blocked": False}
             for _ in range(40)]
    multi.append({"kind": "multi_source", "confidence": 0.7, "blocked": False})
    good = confluence_quality(multi)
    assert good["status"] == "healthy" and good["multi_source_ratio"] == 1.0
    mixed = [{"kind": "single_source_exception", "confidence": 0.65,
              "blocked": False} for _ in range(9)]
    mixed.extend([{"kind": "multi_source", "confidence": 0.7, "blocked": False}
                  for _ in range(1)])
    weak = confluence_quality(mixed)
    assert weak["status"] == "degraded"
    assert any("single-source exception" in p for p in weak["problems"])


# ---------------------------------------------------------------------------
# M9.4 /monitoring/quality endpoint
# ---------------------------------------------------------------------------

def test_quality_endpoint_areas(lab_env, board_history_snapshot):
    board_history_snapshot._confluence_history.clear()
    out = api.quality_status()
    assert out["ok"] is True
    assert out["status"] in ("healthy", "watch", "degraded")
    assert set(out["areas"]) == {"macro_freshness", "ownership_integrity",
                                 "confluence_quality"}
    assert out["areas"]["confluence_quality"]["sampled"] == 0


def test_quality_endpoint_reads_board_history(lab_env, board_history_snapshot):
    board = board_history_snapshot
    board._confluence_history.clear()
    for _ in range(3):
        board._confluence_history.append(
            {"kind": "multi_source", "confidence": 0.8, "blocked": False,
             "symbol": "XAUUSD"})
    assert len(board.confluence_history()) == 3
    out = api.quality_status()
    assert out["areas"]["confluence_quality"]["sampled"] == 3
    assert out["areas"]["confluence_quality"]["status"] == "healthy"


# ---------------------------------------------------------------------------
# M9.5 review queue (read-only)
# ---------------------------------------------------------------------------

def test_review_queue_is_read_only(lab_env, ledger_snapshot):
    before = {e["strategy_id"]: e["stage"]
              for e in api.lab_strategies()}
    out = api.review_queue()
    assert out["ok"] is True
    assert out["count"] == 2
    assert out["promotion_candidates"] == 2
    by_id = {i["strategy_id"]: i for i in out["items"]}
    assert by_id[strategy_v0]["to_stage"] == "production"
    assert by_id[strategy_v0]["eligible"] is True
    assert by_id[strategy_v0]["engine_running"] is False
    assert by_id[strategy_v1]["eligible"] is False
    assert "passing validation" in by_id[strategy_v1]["reasons"][0]
    # queue must not mutate the registry
    after = {e["strategy_id"]: e["stage"]
             for e in api.lab_strategies()}
    assert before == after


def test_review_loop_vetoes_tokenized_equity_production_promotion():
    registry = StrategyRegistry()
    strategy_id = "okx:aapl:daily"
    registry.register(
        strategy_id, "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
        "AAPL", initial=PromotionStage.CANDIDATE,
        validation=_passing_report(strategy_id),
        instrument_type="tokenized_equity")
    loop = ReviewLoop(registry, engine_guard=lambda _asset: False)

    queue = loop.queue([])
    item = next(row for row in queue["items"]
                if row["strategy_id"] == strategy_id)
    assert item["to_stage"] == "validated"
    assert item["eligible"] is False
    assert item["reasons"] == ["tokenized_equity_research_only"]

    result = loop.apply("promote", strategy_id)
    assert result["applied"] is False
    assert result["reason"] == "tokenized_equity_research_only"
    assert registry.get(strategy_id).stage is PromotionStage.CANDIDATE


def test_review_loop_reports_tokenized_equity_reinstatement_veto():
    registry = StrategyRegistry()
    strategy_id = "okx:aapl:daily"
    report = _passing_report(strategy_id)
    registry.register(
        strategy_id, "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
        "AAPL", timeframe="M15")
    registry.promote(strategy_id)
    registry.promote(strategy_id, validation=report)
    registry.promote(strategy_id)
    registry.get(strategy_id).instrument_type = "tokenized_equity"
    registry.demote(strategy_id, reason="revalidation_failed")
    loop = ReviewLoop(registry, engine_guard=lambda _asset: False)

    result = loop.apply("reinstate", strategy_id)

    assert result["applied"] is False
    assert result["reason"] == "tokenized_equity_research_only"
    assert registry.get(strategy_id).stage is PromotionStage.QUARANTINED


def test_review_loop_vetoes_unknown_instrument_before_paper():
    registry = StrategyRegistry()
    strategy_id = "legacy:unknown"
    report = _passing_report(strategy_id)
    # "FOO" is not classifiable: register() derives the instrument type
    # from the asset, so XAUUSD would type itself "metal" and the entry
    # would stay eligible for paper instead of hitting the
    # unknown-instrument research-only guard.
    registry.register(
        strategy_id, "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
        "FOO", timeframe="M15")
    assert registry.promote(strategy_id)
    assert registry.promote(strategy_id, validation=report)
    loop = ReviewLoop(registry, engine_guard=lambda _asset: False)

    item = next(row for row in loop.queue([])["items"]
                if row["strategy_id"] == strategy_id)
    result = loop.apply("promote", strategy_id)

    assert item["to_stage"] == "paper"
    assert item["eligible"] is False
    assert item["reasons"] == ["instrument_type_unknown_research_only"]
    assert result["applied"] is False
    assert result["reason"] == "instrument_type_unknown_research_only"
    assert registry.get(strategy_id).stage is PromotionStage.VALIDATED


# ---------------------------------------------------------------------------
# M9.5 guarded apply
# ---------------------------------------------------------------------------

def test_review_apply_promote(lab_env, ledger_snapshot):
    out = api.review_apply({"kind": "promote", "strategy_id": strategy_v0})
    assert out["ok"] is True and out["applied"] is True
    assert out["from_stage"] == "paper" and out["to_stage"] == "production"
    assert any("promote#production" in h for h in out["history"])


def test_review_apply_quarantine(lab_env, ledger_snapshot):
    out = api.review_apply({"kind": "quarantine", "strategy_id": strategy_v0,
                            "reason": "sustained_drift"})
    assert out["ok"] is True and out["applied"] is True
    assert out["to_stage"] == "quarantined"
    assert any("quarantine#sustained_drift" in h for h in out["history"])


def test_review_apply_refuses_without_passing_validation(lab_env, ledger_snapshot):
    with pytest.raises(HTTPException) as exc:
        api.review_apply({"kind": "promote", "strategy_id": strategy_v1})
    assert exc.value.status_code == 409
    assert "registry refused" in exc.value.detail


def test_review_apply_unknown_strategy(lab_env, ledger_snapshot):
    with pytest.raises(HTTPException) as exc:
        api.review_apply({"kind": "promote", "strategy_id": "xauusd:ghost:v9"})
    assert exc.value.status_code == 404


def test_review_apply_deferred_while_engine_running(lab_env, ledger_snapshot,
                                                    monkeypatch):
    import operations.quality as quality
    monkeypatch.setattr(quality, "default_engine_guard", lambda asset: True)
    with pytest.raises(HTTPException) as exc:
        api.review_apply({"kind": "promote", "strategy_id": strategy_v0})
    assert exc.value.status_code == 409
    assert "under active engine execution" in exc.value.detail
    # nothing changed
    rows = {e["strategy_id"]: e for e in api.lab_strategies()}
    assert rows[strategy_v0]["stage"] == "paper"


def test_default_engine_guard_idle_is_false(lab_env):
    from operations.quality import default_engine_guard
    assert default_engine_guard("XAUUSD") is False


# ---------------------------------------------------------------------------
# M9.5 governed step-down (paper -> validated, ...)
# ---------------------------------------------------------------------------

def test_review_loop_apply_demote_records_from_to():
    registry = StrategyRegistry()
    registry.register(strategy_v0, "h",
                      StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL, "XAUUSD",
                      initial=PromotionStage.PAPER, validation=_passing_report(),
                      instrument_type="commodity")
    loop = ReviewLoop(registry, engine_guard=lambda _asset: False)
    result = loop.apply("demote", strategy_v0, reason="retest_failed")
    assert result["applied"] is True
    assert result["from_stage"] == "paper" and result["to_stage"] == "validated"
    assert registry.get(strategy_v0).stage is PromotionStage.VALIDATED
    assert any("demote#validated" in h for h in result["history"])
    applied_log = loop.queue([])["applied_log"]
    assert any(e["kind"] == "demote" and e["from_stage"] == "paper"
               and e["to_stage"] == "validated" for e in applied_log)


def test_review_loop_apply_demote_deferred_while_engine_running():
    registry = StrategyRegistry()
    registry.register(strategy_v0, "h",
                      StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL, "XAUUSD",
                      initial=PromotionStage.PAPER, validation=_passing_report(),
                      instrument_type="commodity")
    loop = ReviewLoop(registry, engine_guard=lambda _asset: True)
    result = loop.apply("demote", strategy_v0, reason="retest_failed")
    assert result["applied"] is False
    assert result["reason"] == "engine_running"
    assert registry.get(strategy_v0).stage is PromotionStage.PAPER


def test_review_apply_demote(lab_env, ledger_snapshot):
    out = api.review_apply({"kind": "demote", "strategy_id": strategy_v0,
                            "reason": "retest_failed"})
    assert out["ok"] is True and out["applied"] is True
    assert out["from_stage"] == "paper" and out["to_stage"] == "validated"
    assert any("demote#validated" in h for h in out["history"])


def test_review_apply_demote_refuses_at_research(lab_env, ledger_snapshot):
    out = api.review_apply({"kind": "demote", "strategy_id": strategy_v1})
    assert out["ok"] is True and out["to_stage"] == "research"
    with pytest.raises(HTTPException) as exc:
        api.review_apply({"kind": "demote", "strategy_id": strategy_v1})
    assert exc.value.status_code == 409
    assert "registry refused" in exc.value.detail


def test_review_apply_rejects_unknown_kind(lab_env, ledger_snapshot):
    with pytest.raises(HTTPException) as exc:
        api.review_apply({"kind": "explode", "strategy_id": strategy_v0})
    assert exc.value.status_code == 400
