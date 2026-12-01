"""Unit tests for the Risk Governor gate."""

import sys
from pathlib import Path

import pytest
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection
from core.state import AccountState, CanonicalState, MarketState, PositionState
from decision.candidate import TradeCandidate
from risk.governor import RiskGovernor, RiskDecisionKind


def make_governor_with_positions(n_open: int = 0, equity: float = 10000.0):
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=equity, equity=equity))
    s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5,
                                spread=0.5, last_price=2000.25, last_tick_time=1.0,
                                tick_size=0.01, tick_value=1.0,
                                volume_min=0.01, volume_step=0.01, volume_max=100.0))
    for i in range(n_open):
        s.add_position(PositionState(
            position_id=f"p{i}", symbol="XAUUSD", direction=TradeDirection.LONG,
            volume=0.1, entry_price=2000.0, current_price=2000.0,
        ))
    g = RiskGovernor(state_ref=s)
    return g, s


def make_candidate():
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol="XAUUSD",
        direction=TradeDirection.LONG, entry=2000.0, stop_loss=1990.0,
        take_profit=2020.0, size=0.1, risk_reward=2.0, confidence=0.8,
    )


def test_approves_valid_candidate():
    g, _ = make_governor_with_positions(n_open=0)
    d = g.veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.APPROVED


def test_vetoes_when_capacity_reached():
    g, _ = make_governor_with_positions(n_open=5)
    d = g.veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "too many open positions" in d.reason


def test_veto_recorded_in_state():
    g, s = make_governor_with_positions(n_open=5)
    g.veto_reason(make_candidate())
    assert len(s.risk.vetoes) == 1
    assert s.risk.vetoes[0]["candidate_id"] == "c1"


def test_compute_volume_from_risk_budget():
    g, _ = make_governor_with_positions(n_open=0, equity=10000.0)
    c = make_candidate()

    # XAU tick-aware: 10.0 price / 0.01 tick = 1000 ticks, $1 per tick =>
    # $1000 risk per lot, so $100 risk budget sizes to 0.10 lots.
    vol = g.compute_volume(c, max_risk_fraction=0.01)
    assert vol == pytest.approx(0.10, abs=0.01)


def test_compute_volume_caps_xau_size():
    g, s = make_governor_with_positions(n_open=0, equity=1_000_000.0)
    c = make_candidate()
    c.stop_loss = 1999.9
    vol = g.compute_volume(c, max_risk_fraction=0.01)
    assert vol <= 3.0


def test_compute_volume_caps_btc_size():
    g, s = make_governor_with_positions(n_open=0, equity=1_000_000.0)
    s.upsert_market(MarketState(symbol="BTCUSD", bid=60000.0, ask=60010.0,
                                spread=10.0, last_price=60005.0, last_tick_time=1.0,
                                tick_size=0.01, tick_value=0.01,
                                volume_min=0.01, volume_step=0.01, volume_max=100.0))
    c = TradeCandidate(
        candidate_id="c2", thesis_id="t2", symbol="BTCUSD",
        direction=TradeDirection.LONG, entry=60000.0, stop_loss=59900.0,
        take_profit=60300.0, size=0.1, risk_reward=3.0, confidence=0.8,
    )
    vol = g.compute_volume(c, max_risk_fraction=0.01)
    assert vol <= 2.0


def test_default_spread_limit_tolerates_medium_spread():
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    # ratio 3.0 / 2000 = 0.0015 < institutional 0.002
    s.upsert_market(MarketState(symbol="XAUUSD", bid=1998.5, ask=2001.5,
                                spread=3.0, last_price=2000.0, last_tick_time=1.0))
    g = RiskGovernor(state_ref=s)
    d = g.veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.APPROVED


def test_scalp_spread_limit_vetoes_medium_spread():
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    # ratio 0.0015 is fine for M15 but kills an M1 scalp with limit 0.0008
    s.upsert_market(MarketState(symbol="XAUUSD", bid=1998.5, ask=2001.5,
                                spread=3.0, last_price=2000.0, last_tick_time=1.0))
    g = RiskGovernor(state_ref=s)
    d = g.veto_reason(make_candidate(), spread_ratio_limit=0.0008)
    assert d.kind == RiskDecisionKind.VETOED
    assert "spread too wide for execution" in d.reason
    quality = next(c for c in d.checks if c["name"] == "price_quality")
    assert quality["detail"]["limit"] == 0.0008


def test_daily_pnl_resets_on_new_day():
    s = CanonicalState()
    day = int(time.time()) // 86400
    s.risk.daily_pnl = -50.0
    s.risk.last_day_epoch = day - 1
    assert s.roll_risk_day() is True
    assert s.risk.daily_pnl == 0.0
    assert s.risk.last_day_epoch == day
    # Same-day call is a no-op.
    assert s.roll_risk_day() is False
    assert s.risk.daily_pnl == 0.0


def test_governor_rolls_stale_daily_pnl_defensively():
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5,
                                spread=0.5, last_price=2000.25, last_tick_time=1.0,
                                tick_size=0.01, tick_value=1.0, volume_min=0.01,
                                volume_step=0.01, volume_max=100.0))
    g = RiskGovernor(state_ref=s)
    s.risk.daily_pnl = -500.0
    s.risk.last_day_epoch = int(time.time()) // 86400 - 1
    d = g.veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.APPROVED


def test_close_position_rolls_day_then_counts_realized_pnl():
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    s.add_position(PositionState(
        position_id="p9", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=1.0, entry_price=2000.0, current_price=2000.0,
    ))
    s.risk.daily_pnl = -100.0
    s.risk.last_day_epoch = int(time.time()) // 86400 - 1
    s.close_position("p9", 2010.0)
    assert s.risk.daily_pnl == pytest.approx(10.0)


def test_exposure_updated_on_add_partial_and_close():
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    s.add_position(PositionState(
        position_id="x1", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=1.0, entry_price=2000.0, current_price=2000.0,
    ))
    s.add_position(PositionState(
        position_id="x2", symbol="XAUUSD", direction=TradeDirection.SHORT,
        volume=0.5, entry_price=2000.0, current_price=2000.0,
    ))
    assert s.risk.exposure_by_symbol["XAUUSD"] == pytest.approx(1.5)

    partial = s.get_position("x1")
    partial.volume = 0.5
    s.update_position(partial)
    assert s.risk.exposure_by_symbol["XAUUSD"] == pytest.approx(1.0)

    s.close_position("x2", 2001.0)
    assert s.risk.exposure_by_symbol["XAUUSD"] == pytest.approx(0.5)


def test_symbol_exposure_vetoes_aggregate_volume():
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5,
                                spread=0.5, last_price=2000.25, last_tick_time=1.0,
                                tick_size=0.01, tick_value=1.0, volume_min=0.01,
                                volume_step=0.01, volume_max=100.0))
    s.add_position(PositionState(
        position_id="z1", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=4.4, entry_price=2000.0, current_price=2000.0,
    ))
    # Default max_leverage=10 -> per-symbol cap 5.0 lots; 4.4 + 1.5 => veto.
    c = make_candidate()
    c.size = 1.5
    g = RiskGovernor(state_ref=s)
    d = g.veto_reason(c)
    assert d.kind == RiskDecisionKind.VETOED
    assert "symbol exposure" in d.reason


def test_veto_reason_names_the_rung_that_actually_refused():
    """A satisfied informational rung must never speak for the one that halted.

    The challenge verdict lists `trading_days` (permission `allow`, detail
    "minimum trading days satisfied") before `weekend_close_window` (permission
    `halt`). The reason shown to the operator reported the first detail it met,
    so an XAUUSD veto read "challenge policy halt: minimum trading days
    satisfied" while the real blocker was the unreadable Friday close. The
    message named a satisfied rule and hid the one that bit.
    """
    from risk.governor import _first_detail

    result = {"decision": {"checks": [
        {"check": "trading_days", "permission": "allow",
         "detail": "minimum trading days satisfied"},
        {"check": "weekend_close_window", "permission": "halt",
         "detail": "XAUUSD: its Friday close could not be read from MT5, so "
                   "the close window cannot be placed; closed"},
    ]}}
    assert "Friday close" in _first_detail(result)
    assert "minimum trading days satisfied" not in _first_detail(result)


def test_veto_reason_falls_back_when_no_rung_is_marked():
    """With no refusing rung the first detail is still used, not dropped."""
    from risk.governor import _first_detail

    result = {"decision": {"checks": [
        {"check": "note", "permission": "allow", "detail": "only detail here"},
    ]}}
    assert _first_detail(result) == "only detail here"
    assert _first_detail({"decision": {"checks": []}}) == ""

# -- True trailing drawdown gate (November evaluation §3) ----------------
# The drawdown gate measures the peak-to-current retreat, not the day's
# PnL: `trailing_drawdown_pct(peak_equity, account.equity)`.
# `set_account` only ever raises the peak, so the peak is set first
# and the current equity second -- the same two-call pattern the live
# mirror produces over successive cycles.


def _state_with_peak(peak: float, equity: float, daily_pnl: float = 0.0):
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=peak, equity=peak))
    s.set_account(AccountState(login=1, balance=equity, equity=equity))
    s.risk.daily_pnl = daily_pnl
    s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5,
                                spread=0.5, last_price=2000.25, last_tick_time=1.0,
                                tick_size=0.01, tick_value=1.0,
                                volume_min=0.01, volume_step=0.01, volume_max=100.0))
    return s


def _drawdown_check(decision):
    return next(c for c in decision.checks if c["name"] == "drawdown")


def test_drawdown_gate_vetoes_multi_day_decline_within_daily_cap():
    # The exact case the old gate missed: peak 100,000, current 89,000
    # after several days of small losses. Today's loss is -500 (0.5% of
    # peak, inside the 3% daily cap), but the account is 11% below its
    # peak -- the trailing drawdown vetoes.
    s = _state_with_peak(peak=100000.0, equity=89000.0, daily_pnl=-500.0)
    d = RiskGovernor(state_ref=s).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "drawdown too high (11.00%)" in d.reason
    check = _drawdown_check(d)
    assert check["passed"] is False
    assert check["detail"]["dd"] == pytest.approx(0.11)
    daily = next(c for c in d.checks if c["name"] == "daily_loss")
    assert daily["passed"] is True  # the veto is the drawdown, not the day


def test_drawdown_gate_vetoes_at_exactly_10pct_from_peak():
    # At the cap, to within float noise (1 - 90000/100000 is
    # 0.09999999999999998): the gate and the evaluation halt agree.
    s = _state_with_peak(peak=100000.0, equity=90000.0, daily_pnl=-200.0)
    d = RiskGovernor(state_ref=s).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "drawdown too high (10.00%)" in d.reason
    assert _drawdown_check(d)["detail"]["dd"] == pytest.approx(0.10)


def test_drawdown_gate_passes_small_single_day_loss_within_peak():
    # A 1% single-day loss on a 1% trailing retreat: within every limit.
    s = _state_with_peak(peak=100000.0, equity=99000.0, daily_pnl=-1000.0)
    d = RiskGovernor(state_ref=s).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    check = _drawdown_check(d)
    assert check["passed"] is True
    assert check["detail"]["dd"] == pytest.approx(0.01)


def test_daily_loss_gate_still_vetoes_breach_without_trailing_drawdown():
    # -4,500 on the day (4.5% > 4% cap) with equity at the peak: the
    # daily-loss gate bites, and the drawdown check itself passes (dd 0).
    # NOTE: this branch's institutional daily cap is the older 4%
    # (governance/identity.py), not main's 3% owner policy -- the breach
    # figure is set against this branch's cap.
    s = _state_with_peak(peak=100000.0, equity=100000.0, daily_pnl=-4500.0)
    d = RiskGovernor(state_ref=s).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "daily loss limit reached" in d.reason
    assert "drawdown too high" not in d.reason
    assert _drawdown_check(d)["passed"] is True
    daily = next(c for c in d.checks if c["name"] == "daily_loss")
    assert daily["passed"] is False


def test_drawdown_gate_passes_with_uninitialized_baseline():
    # No equity has ever been mirrored (peak 0): the gate passes, as now.
    g = RiskGovernor(state_ref=CanonicalState())
    check = g._check_drawdown(g._enforceable_limits(None), [])
    assert check == {"name": "drawdown", "passed": True,
                    "detail": {"dd": 0.0}}


def test_new_equity_peak_resets_drawdown():
    # Current equity at the peak: dd 0, the gate passes. A higher peak
    # (110,000) raises the baseline and also reads dd 0 at the new peak.
    s = _state_with_peak(peak=100000.0, equity=100000.0)
    d = RiskGovernor(state_ref=s).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    assert _drawdown_check(d)["detail"]["dd"] == pytest.approx(0.0)
    s.set_account(AccountState(login=1, balance=110000.0, equity=110000.0))
    assert s.risk.peak_equity == pytest.approx(110000.0)
    d = RiskGovernor(state_ref=s).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    assert _drawdown_check(d)["detail"]["dd"] == pytest.approx(0.0)
