"""December engine -> Recommendation emission (recommendations system,
step 2).

Covers the builder (``operations/december_recommendation.py``) and
its wiring into the pipeline (``core/pipeline.py``): an APPROVED
candidate emits exactly one valid Recommendation (attached to the
decision record and emitted on the bus); a vetoed candidate emits
none; engine order behaviour is unchanged (the existing
``test_pipeline_produces_positions`` still proves executions happen,
and the integration test below asserts the fake executor still
receives the approved candidates).
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import Candle, TradeDirection
from core.events import EventType, bus
from core.state import AccountState, CanonicalState, MarketState, state
from core.pipeline import TradingLoop
from decision.thesis import Thesis, ThesisStatus, TradeCandidate
from execution.engine import ExecutionStatus, OrderTicket
from learning.experience import ExperienceLedger
from operations.alert_push import validate_alert_event
from operations.december_recommendation import (
    build_december_recommendation,
)
from operations.recommendation_schema import validate_recommendation
from risk.governor import RiskDecision, RiskDecisionKind
from main import make_demo_candles

SID = "xauusd:ict_liquidity_sweep_reversal:v1"
BASE_T = 1796670000  # a UTC minute boundary


def _edge(**over):
    edge = {
        "strategy_id": SID,
        "family": "ict_liquidity_sweep_reversal",
        "asset": "xauusd",
        "stage": "paper",
        "expected_value": 0.3636,
        "win_rate": 0.523,
        "samples": 44,
        "oos_ev": 0.3933,
        "survival": 0.944,
        "passed": True,
        "live_eligible": True,
        "regime_edge": {},
        "session_edge": {},
        "regimes_allowed": [],
        "sessions_allowed": [],
        "venue": "mt5",
    }
    edge.update(over)
    return edge


def _candidate(**over):
    kw = dict(
        candidate_id="cand-1",
        thesis_id="thesis-1",
        symbol="XAUUSD",
        direction=TradeDirection.LONG,
        entry=2000.0,
        stop_loss=1990.0,
        take_profit=2010.0,
        size=0.5,
        risk_reward=2.0,
        confidence=0.7,
        strategy_id=SID,
        strategy_stage="paper",
        strategy_edge=_edge(),
    )
    kw.update(over)
    return TradeCandidate(**kw)


def _thesis(**over):
    kw = dict(
        thesis_id="thesis-1",
        timestamp=float(BASE_T),
        symbol="XAUUSD",
        direction=TradeDirection.LONG,
        entry_zone=[1999.0, 2001.0],
        stop_loss=1990.0,
        take_profit=[2010.0, 2020.0],
        invalidation=[1990.0],
        confidence=0.7,
        risk_reward=2.0,
        status=ThesisStatus.ACTIVE,
    )
    kw.update(over)
    return Thesis(**kw)


def _market(**over):
    kw = dict(
        symbol="XAUUSD",
        bid=2000.0,
        ask=2000.05,
        spread=0.05,
        last_price=2000.0,
        last_tick_time=float(BASE_T),
        tick_size=1.0,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
    )
    kw.update(over)
    return MarketState(**kw)


def _account(**over):
    kw = dict(
        login=1556265,
        broker="FTTrading",
        server="FTTrading-Server",
        balance=101631.02,
        equity=101631.02,
    )
    kw.update(over)
    return AccountState(**kw)


def _candles(n=60):
    return [
        Candle(symbol="XAUUSD", timeframe="M15",
               time=float(BASE_T + i * 900),
               open=2000.0, high=2000.0, low=2000.0, close=2000.0,
               volume=10.0, tick_volume=10.0)
        for i in range(n)
    ]


def _build(**over):
    kw = dict(candidate=_candidate(), thesis=_thesis(),
              market=_market(), account=_account(),
              candles=_candles(), now=float(BASE_T + 60 * 900))
    kw.update(over)
    return build_december_recommendation(**kw)


# -- the builder ---------------------------------------------------------

def test_approved_candidate_emits_one_valid_recommendation():
    rec = _build()
    assert rec is not None
    problems, _notes = validate_recommendation(rec)
    assert problems == []
    assert rec["strategy_id"] == SID
    assert rec["symbol"] == "XAUUSD"
    assert rec["direction"] == "long"
    assert rec["entry"] == 2000.0
    assert rec["stop_loss"] == 1990.0
    assert rec["sl_distance"] == 10.0
    # tick_size 1.0 / tick_value 1.0: $10 per lot over the SL move.
    assert rec["sl_distance_usd_per_lot"] == 10.0
    assert rec["lots"] == 0.5
    assert rec["risk_usd"] == 5.0
    assert rec["risk_pct_equity"] == round(5.0 / 101631.02 * 100, 4)
    assert rec["take_profit_1"] == 2010.0
    assert rec["take_profit_2"] == 2020.0
    assert rec["commission_usd"] == 0.0
    assert "commission_note" in rec
    assert rec["net_ev_usd"] == pytest.approx(0.3636 * 5.0, abs=0.01)
    assert rec["key"] == f"{SID}:long:{BASE_T + 59 * 900}"
    assert rec["alert_id"] == rec["key"]
    assert rec["entry_bar_time"] == "2026-12-08T09:45:00Z"
    assert rec["bar_window_ref"]["bars"] == 60
    assert rec["bar_window_ref"]["timeframe"] == "M15"
    assert rec["account"] == "1556265"
    assert rec["venue"] == "mt5"
    assert rec["server"] == "FTTrading-Server"
    # -- the six step-2 fields, mandatory from step 2 ----------------
    assert rec["broker"] == "FTTrading"
    assert rec["family"] == "ict_liquidity_sweep_reversal"
    assert rec["version"] == "v1"
    assert rec["variant_hash"] is None
    assert rec["status"] == "open"
    assert rec["source"] == "evaluator-chain:december"


def test_short_candidate_mirrors_ordering():
    rec = _build(
        candidate=_candidate(
            direction=TradeDirection.SHORT,
            entry=2000.0, stop_loss=2010.0, take_profit=1990.0),
        thesis=_thesis(
            direction=TradeDirection.SHORT,
            entry_zone=[1999.0, 2001.0], stop_loss=2010.0,
            take_profit=[1990.0, 1980.0]),
    )
    assert rec is not None
    problems, _notes = validate_recommendation(rec)
    assert problems == []
    assert rec["direction"] == "short"
    assert rec["take_profit_1"] == 1990.0
    assert rec["take_profit_2"] == 1980.0
    assert rec["key"].startswith(f"{SID}:short:")


def test_one_thesis_tp_derives_tp2_at_2r():
    rec = _build(thesis=_thesis(take_profit=[2010.0]))
    assert rec is not None
    assert rec["take_profit_1"] == 2010.0
    assert rec["take_profit_2"] == 2020.0  # entry + 2 x sl_dist


def test_no_thesis_uses_candidate_tp1():
    rec = _build(thesis=None)
    assert rec is not None
    assert rec["take_profit_1"] == 2010.0
    assert rec["take_profit_2"] == 2020.0


def test_missing_strategy_id_emits_nothing():
    assert _build(candidate=_candidate(strategy_id=None)) is None


def test_missing_tick_economics_emits_nothing():
    assert _build(market=_market(tick_size=0.0)) is None
    assert _build(market=_market(tick_value=0.0)) is None
    assert _build(market=None) is None


def test_missing_lab_ev_emits_nothing():
    edge = _edge()
    del edge["expected_value"]
    assert _build(
        candidate=_candidate(strategy_edge=edge)) is None


def test_missing_broker_emits_nothing():
    assert _build(account=_account(broker="")) is None
    assert _build(account=None) is None


def test_invalid_tp_ordering_emits_nothing():
    # Thesis TPs on the wrong side of the entry for a long.
    assert _build(
        thesis=_thesis(take_profit=[1990.0, 1980.0])) is None


def test_builder_never_raises():
    assert build_december_recommendation(
        candidate=None, thesis=None, market=None, account=None,
        candles=None) is None
    assert build_december_recommendation(
        candidate=object(), thesis=object(), market=object(),
        account=object(), candles=[object()]) is None


# -- the pipeline wiring -------------------------------------------------

class _FakeExecutor:
    BRIDGE_PUBLISH = True

    def __init__(self):
        self.executed = []

    def execute(self, candidate, decision):
        self.executed.append(candidate)
        return OrderTicket(ticket="T1", order_id="O1",
                           status=ExecutionStatus.FILLED)


def _fake_prior(symbol, regime=None, session=None):
    return SimpleNamespace(
        strategy_id=SID, stage="paper", is_live_eligible=True,
        as_dict=lambda: _edge())


def _reset_state():
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)
    state.set_account(_account())
    return state


def _run_loop(loop, candles):
    for i in range(50, len(candles)):
        # Realistic XAUUSD ticks (tick_size 0.01): the governor's SL
        # floor is max(2x spread, 10 ticks), so a 1.0 tick would veto
        # every demo-candle thesis on the floor.
        mk = _market(bid=candles[i].close, ask=candles[i].close + 0.05,
                     last_price=candles[i].close,
                     last_tick_time=candles[i].time,
                     tick_size=0.01, tick_value=1.0)
        state.upsert_market(mk)
        loop.on_new_candle(candles[:i + 1])


def test_pipeline_emits_recommendation_for_approved_candidate():
    _reset_state()
    fresh_ledger = ExperienceLedger()
    executor = _FakeExecutor()
    loop = TradingLoop(
        "XAUUSD", enable_execution=True, executor=executor,
        strategy_prior_resolver=_fake_prior,
        ledger_ref=fresh_ledger, account_id="dec-test-1")
    candles = make_demo_candles("XAUUSD", n=120)
    # 120 bars (70 driven): the first approval lands ~bar 51, so the
    # emission wiring is fully exercised; the repo's own 400-bar loop
    # covers the long run and the extra bars here only cost
    # wall-clock on the small device.
    _run_loop(loop, candles)

    # Engine behaviour unchanged: the approved candidates still reach
    # the executor.
    assert executor.executed
    recs = [r.metadata["recommendation"]
            for r in fresh_ledger.all()
            if isinstance(r.metadata, dict)
            and "recommendation" in r.metadata]
    assert recs, "no decision record carries a recommendation"
    for rec in recs:
        problems, _notes = validate_recommendation(rec)
        assert problems == []
        assert rec["strategy_id"] == SID
        assert rec["source"] == "evaluator-chain:december"
        assert rec["status"] == "open"
        assert rec["broker"] == "FTTrading"
        # Risk is the size times the per-lot SL risk, by construction.
        assert rec["risk_usd"] == pytest.approx(
            rec["lots"] * rec["sl_distance_usd_per_lot"], abs=0.01)


def test_pipeline_emits_bus_event_for_approved_candidate():
    _reset_state()
    fresh_ledger = ExperienceLedger()
    executor = _FakeExecutor()
    loop = TradingLoop(
        "XAUUSD", enable_execution=True, executor=executor,
        strategy_prior_resolver=_fake_prior,
        ledger_ref=fresh_ledger, account_id="dec-test-2")
    seen = []
    bus.subscribe(EventType.RECOMMENDATION_ISSUED, seen.append)
    try:
        candles = make_demo_candles("XAUUSD", n=120)
        _run_loop(loop, candles)
    finally:
        bus.unsubscribe(EventType.RECOMMENDATION_ISSUED, seen.append)
    assert seen, "no RECOMMENDATION_ISSUED event on the bus"
    assert seen[0].payload["recommendation"]["strategy_id"] == SID
    assert seen[0].payload["alert_event"]["status"] == "open"
    assert (seen[0].payload["alert_event"]["key"]
            == seen[0].payload["recommendation"]["key"])


class _VetoGovernor:
    def veto_reason(self, candidate, policy=None,
                    spread_ratio_limit=None, account_id=None):
        return RiskDecision(
            decision_id="d-veto", candidate_id=candidate.candidate_id,
            kind=RiskDecisionKind.VETOED, reason="test veto")

    def compute_volume(self, candidate):
        return 0.0


def test_pipeline_emits_nothing_for_vetoed_candidate():
    _reset_state()
    fresh_ledger = ExperienceLedger()
    executor = _FakeExecutor()
    loop = TradingLoop(
        "XAUUSD", enable_execution=True, executor=executor,
        governor_ref=_VetoGovernor(),
        strategy_prior_resolver=_fake_prior,
        ledger_ref=fresh_ledger, account_id="dec-test-3")
    candles = make_demo_candles("XAUUSD", n=120)
    _run_loop(loop, candles)

    assert not executor.executed
    for record in fresh_ledger.all():
        assert not (isinstance(record.metadata, dict)
                    and "recommendation" in record.metadata)


def test_pipeline_emit_carries_evaluation_candles():
    """The bus payload carries the very bars the record was built on.

    The December bridge pushes the alert with its evaluation window;
    re-fetching would be a different window, so the emit must carry
    the candles. Freshness is the pusher's check, not the emit's: the
    demo bars are anchored in the past, so this test asserts the
    structural match only.
    """
    from datetime import datetime

    def _parse_iso(text):
        return datetime.fromisoformat(
            text.replace("Z", "+00:00")).timestamp()

    _reset_state()
    executor = _FakeExecutor()
    loop = TradingLoop(
        "XAUUSD", enable_execution=True, executor=executor,
        strategy_prior_resolver=_fake_prior,
        ledger_ref=ExperienceLedger(), account_id="dec-test-3")
    seen = []
    bus.subscribe(EventType.RECOMMENDATION_ISSUED, seen.append)
    try:
        candles = make_demo_candles("XAUUSD", n=120)
        _run_loop(loop, candles)
    finally:
        bus.unsubscribe(EventType.RECOMMENDATION_ISSUED, seen.append)
    assert seen, "no RECOMMENDATION_ISSUED event on the bus"
    # The pipeline window grows as bars arrive (the first approval
    # lands ~bar 51), so the count is whatever the record was built
    # on -- the invariant is that the carried candles ARE that
    # window, for every emission.
    for event in seen:
        payload = event.payload
        assert "candles" in payload, \
            "emit must carry the evaluation candles"
        emitted = payload["candles"]
        ref = payload["recommendation"]["bar_window_ref"]
        assert len(emitted) == ref["bars"]
        assert len(emitted) >= 1
        # Demo bars carry fractional seconds; the ref is
        # second-precision (real venue bars are whole seconds).
        assert int(emitted[0].time) == _parse_iso(ref["from"])
        assert int(emitted[-1].time) == _parse_iso(ref["to"])
        for bar in emitted:
            for key in ("time", "open", "high", "low", "close",
                        "volume", "tick_volume"):
                assert hasattr(bar, key)
        assert validate_alert_event(payload["alert_event"]) is None

def test_build_emits_with_terminal_company_broker():
    """The terminal reports the broker as its company name
    ("FT Trading Ltd."), not the clearance file's "FTTrading"
    abbreviation; the builder only needs a non-empty broker, so the
    record emits carrying the terminal's value."""
    rec = _build(account=_account(broker="FT Trading Ltd."))
    assert rec is not None
    problems, _notes = validate_recommendation(rec)
    assert problems == []
    assert rec["broker"] == "FT Trading Ltd."


def test_recommendation_logger_is_the_core_logger():
    """The builder's lines must reach the worker logs: the module logger
    is the core AsyncLogger, not a plain stdlib logger (whose records
    the worker logging path drops)."""
    from core.logging import get_logger

    import operations.december_recommendation as rec_mod

    assert rec_mod.logger is get_logger("operations.december_recommendation")
