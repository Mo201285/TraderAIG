"""Tests for the minimum stop-loss distance guard (SL-distance bundle).

The sweep pattern sets SL = zone edge ∓ 0.5×FVG size, so a razor-thin FVG
yields an SL at the entry itself (trip #16: BTCUSD long 60177.8, SL
~60177.75, distance ~0.05, closed at breakeven -0.37). The guard is a
governor veto: SL distance must be at least max(SPREADS × spread,
TICKS × tick_size), from the live market state.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection
from core.state import AccountState, CanonicalState, MarketState
from decision.candidate import TradeCandidate
from risk.governor import RiskGovernor, RiskDecisionKind


def _governor(spread=12.9, tick_size=0.1, symbol="BTCUSD", price=60373.45):
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=100000.0, equity=100000.0))
    s.upsert_market(MarketState(symbol=symbol, bid=price - spread / 2,
                                ask=price + spread / 2, spread=spread,
                                last_price=price, last_tick_time=1.0,
                                tick_size=tick_size, tick_value=0.1,
                                volume_min=0.01, volume_step=0.01,
                                volume_max=100.0))
    return RiskGovernor(state_ref=s)


def _candidate(symbol="BTCUSD", entry=60373.45, stop_loss=60250.0,
               direction=TradeDirection.LONG):
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol=symbol,
        direction=direction, entry=entry, stop_loss=stop_loss,
        take_profit=entry + 150.0, size=0.1, risk_reward=2.0, confidence=0.8,
    )


def _sl_check(decision):
    return next(c for c in decision.checks if c["name"] == "sl_distance")


def test_vetoes_trip_16_regression(monkeypatch):
    """Trip #16's numbers (entry 60177.8, SL 60177.75) must be vetoed."""
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10")
    g = _governor(spread=12.9, tick_size=0.1)
    d = g.veto_reason(_candidate(entry=60177.8, stop_loss=60177.75))
    assert d.kind == RiskDecisionKind.VETOED
    assert "sl distance below floor" in d.reason
    check = _sl_check(d)
    assert check["passed"] is False
    # floor = max(2×12.9, 10×0.1) = 25.8; distance 0.05
    assert check["detail"]["floor"] == pytest.approx(25.8)
    assert check["detail"]["sl_distance"] == pytest.approx(0.05)


def test_approves_normal_distance(monkeypatch):
    """Trip #11's numbers (distance 114.8) pass comfortably."""
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10")
    g = _governor(spread=12.9, tick_size=0.1)
    d = g.veto_reason(_candidate(entry=61283.7, stop_loss=61168.9))
    assert d.kind == RiskDecisionKind.APPROVED
    assert _sl_check(d)["passed"] is True


def test_spread_missing_is_vetoed_by_feed_health(monkeypatch):
    """No spread read: the feed-health precondition refuses the decision
    before the SL guard is evaluated (spread unreadable -- the Dec 5
    shape). The tick term's arithmetic is unchanged: the SL-distance row
    still shows floor 10×0.01 = 0.1, and a clearly-distanced SL still
    passes the guard's own row -- the refusal comes from feed health,
    not from the guard."""
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10")
    g = _governor(spread=0.0, tick_size=0.01, symbol="XAUUSD", price=3635.68)
    near = _candidate(symbol="XAUUSD", entry=3635.68, stop_loss=3635.63)
    d_near = g.veto_reason(near)
    assert d_near.kind == RiskDecisionKind.VETOED
    assert "spread unreadable" in d_near.reason
    assert "sl distance below floor" in d_near.reason
    clear = _candidate(symbol="XAUUSD", entry=3635.68, stop_loss=3635.0)
    d_clear = g.veto_reason(clear)
    assert d_clear.kind == RiskDecisionKind.VETOED
    assert "spread unreadable" in d_clear.reason
    assert "sl distance below floor" not in d_clear.reason
    check = _sl_check(d_clear)
    assert check["passed"] is True
    assert check["detail"]["floor"] == pytest.approx(0.1)


def test_unmeasurable_floor_is_vetoed_by_feed_health(monkeypatch):
    """Neither spread nor tick size is measurable: the SL guard's own
    arithmetic is still fail-open (floor 0.0, its row passes), but the
    decision is refused by the feed-health precondition -- the market
    data itself is absent, so no guard downstream may pass the trade."""
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10")
    g = _governor(spread=0.0, tick_size=0.0)
    d = g.veto_reason(_candidate(entry=60177.8, stop_loss=60177.75))
    assert d.kind == RiskDecisionKind.VETOED
    assert "spread unreadable" in d.reason
    assert _sl_check(d)["detail"]["floor"] == 0.0
    assert _sl_check(d)["passed"] is True


def test_zero_distance_is_vetoed(monkeypatch):
    """SL exactly at the entry is below any positive floor."""
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10")
    g = _governor(spread=12.9, tick_size=0.1)
    d = g.veto_reason(_candidate(entry=60177.8, stop_loss=60177.8))
    assert d.kind == RiskDecisionKind.VETOED
    assert "sl distance below floor" in d.reason


def test_env_override_changes_the_floor(monkeypatch):
    """A 1.0-spread multiplier (floor 12.9) passes the 14-point SL that
    2.0 (floor 25.8) vetoes — the multiplier is the live decision.
    (Trip #1's numbers: a short, entry 60845.0, SL 60859.0.)"""
    g = _governor(spread=12.9, tick_size=0.1)
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "1.0")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10")

    def _short():
        return _candidate(entry=60845.0, stop_loss=60859.0,
                          direction=TradeDirection.SHORT)

    assert g.veto_reason(_short()).kind == RiskDecisionKind.APPROVED
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0")
    assert g.veto_reason(_short()).kind == RiskDecisionKind.VETOED


def test_malformed_env_falls_back_to_defaults(monkeypatch):
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "not-a-number")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "also-bad")
    g = _governor(spread=12.9, tick_size=0.1)
    d = g.veto_reason(_candidate(entry=60177.8, stop_loss=60177.75))
    assert d.kind == RiskDecisionKind.VETOED
    assert _sl_check(d)["detail"]["floor"] == pytest.approx(25.8)


def test_sl_detail_carries_no_tick_reason(monkeypatch):
    """A tick-less market is named in the SL-distance check detail."""
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10")
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=100000.0, equity=100000.0))
    s.upsert_market(MarketState(symbol="BTCUSD", bid=60367.0, ask=60379.9,
                                spread=12.9, last_price=60373.45,
                                last_tick_time=1.0, tick_size=0.0,
                                tick_value=0.0, unmeasurable_reason="no_tick",
                                volume_min=0.01, volume_step=0.01,
                                volume_max=100.0))
    g = RiskGovernor(state_ref=s)
    # Distance 0.05 is below the spread floor (2 x 12.9 = 25.8): vetoed,
    # and the detail names the hollow market.
    d = g.veto_reason(_candidate(entry=60177.8, stop_loss=60177.75))
    assert d.kind == RiskDecisionKind.VETOED
    check = _sl_check(d)
    assert check["detail"]["unmeasurable_reason"] == "no_tick"
    assert check["detail"]["floor"] == pytest.approx(25.8)


def test_sl_detail_reason_none_on_healthy_market(monkeypatch):
    """A healthy market carries no reason in the SL-distance detail."""
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0")
    monkeypatch.setenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10")
    g = _governor(spread=12.9, tick_size=0.1)
    d = g.veto_reason(_candidate(entry=60177.8, stop_loss=60177.75))
    check = _sl_check(d)
    assert check["detail"]["unmeasurable_reason"] is None
