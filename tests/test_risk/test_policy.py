"""Tests for per-user risk policy enforcement."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection
from core.state import AccountState, CanonicalState, MarketState
from decision.candidate import TradeCandidate
from governance.identity import RiskPolicy
from risk.governor import RiskDecisionKind, RiskGovernor


def make_state(equity: float = 10000.0, daily_pnl: float = 0.0,
               peak: float = None):
    s = CanonicalState()
    if peak is None:
        peak = equity
    # `set_account` only ever raises the peak, so the peak is set first
    # and the current equity second -- the live mirror's pattern.
    s.set_account(AccountState(login=1, balance=peak, equity=peak))
    s.set_account(AccountState(login=1, balance=equity, equity=equity))
    s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5,
                                spread=0.5, last_price=2000.25, last_tick_time=1.0,
                                tick_size=0.01, tick_value=1.0,
                                volume_min=0.01, volume_step=0.01, volume_max=100.0))
    s.risk.daily_pnl = daily_pnl
    return s


def make_candidate():
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol="XAUUSD",
        direction=TradeDirection.LONG, entry=2000.0, stop_loss=1990.0,
        take_profit=2020.0, size=0.1, risk_reward=2.0, confidence=0.8,
    )


def test_strict_user_policy_tightens_open_positions():
    g = RiskGovernor(make_state())
    strict = RiskPolicy(max_open_positions=1)

    # First position is fine under the strict policy (now 1 open).
    s = g._state
    from core.state import PositionState
    s.add_position(PositionState(
        position_id="p1", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=0.1, entry_price=2000.0, current_price=2000.0,
    ))

    d = g.veto_reason(make_candidate(), policy=strict)
    assert d.kind == RiskDecisionKind.VETOED
    assert "too many open positions" in d.reason


def test_default_policy_still_allows_one_open():
    g = RiskGovernor(make_state())
    from core.state import PositionState
    g._state.add_position(PositionState(
        position_id="p1", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=0.1, entry_price=2000.0, current_price=2000.0,
    ))
    d = g.veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.APPROVED


def test_daily_loss_limit_respected():
    g = RiskGovernor(make_state(daily_pnl=-500.0))
    # daily loss 500 / 10000 = 5% > default 3% cap -> veto
    d = g.veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "daily loss" in d.reason


def test_user_policy_can_be_looser_but_is_capped():
    # A user asking for 5% per trade is still capped at the 1% institutional max
    # (owner policy 2026-11-24; the code default used to be 2%).
    g = RiskGovernor(make_state())
    loose = RiskPolicy(max_risk_per_trade=0.05)
    limit = g._enforceable_limits(loose)
    assert limit["max_risk_per_trade"] == pytest.approx(0.01)


def test_institutional_defaults_match_the_owner_policy():
    """The code default is the owner policy: 1% / 3% / 10%.

    A fresh re-seed stores these defaults into the owner rows, so a
    drift here silently re-seeds the wrong numbers -- which is how the
    cloud dashboard read 2%/4% until the 2026-11-29 risk-read fix.
    """
    p = RiskPolicy()
    assert p.max_risk_per_trade == pytest.approx(0.01)
    assert p.max_daily_loss == pytest.approx(0.03)
    assert p.max_drawdown == pytest.approx(0.10)


def _uninitialized_state():
    """A state whose equity has never been mirrored (peak_equity == 0)."""
    s = CanonicalState()
    s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5,
                                spread=0.5, last_price=2000.25,
                                last_tick_time=1.0, tick_size=0.01,
                                tick_value=1.0, volume_min=0.01,
                                volume_step=0.01, volume_max=100.0))
    assert s.risk.peak_equity == 0.0
    return s


def test_uninitialized_equity_does_not_invent_a_daily_loss_on_a_paper_desk():
    """A flat account has taken no loss; the check must say "unverified".

    `peak_equity * ratio` is 0 before the first sync, so the old comparison
    (`daily_pnl > -0`) vetoed every candidate as if the daily limit had been
    breached. Paper fills cannot reach a broker, so the setup may proceed, but
    the check reports the truth instead of a pass.
    """
    d = RiskGovernor(_uninitialized_state()).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    check = next(c for c in d.checks if c["name"] == "daily_loss")
    assert check["passed"] is True
    assert check["detail"]["status"] == "uninitialized"
    assert check["detail"]["limit"] is None
    assert "daily loss limit reached" not in d.reason


def test_uninitialized_equity_vetoes_a_live_gate_with_an_explicit_reason():
    """The live path may not approve what it cannot measure."""
    d = RiskGovernor(_uninitialized_state(),
                     live_execution=True).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "daily loss limit unverified" in d.reason
    assert "daily loss limit reached" not in d.reason
    check = next(c for c in d.checks if c["name"] == "daily_loss")
    assert check["passed"] is False
    assert check["detail"]["status"] == "uninitialized"


def test_an_initialized_account_still_vetoes_a_real_daily_loss():
    d = RiskGovernor(make_state(daily_pnl=-500.0),
                     live_execution=True).veto_reason(make_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "daily loss limit reached" in d.reason
    check = next(c for c in d.checks if c["name"] == "daily_loss")
    # The daily limit is 3% of equity (300 on 10,000) under the owner policy.
    assert check["detail"]["limit"] == pytest.approx(300.0)


def test_drawdown_check_uses_full_10_percent_cap_without_0_8_margin():
    """§70: the effective drawdown cap is the configured 10%, not 8%.

    A 9% trailing retreat used to be refused by the hidden `*0.8` action
    margin even though max_drawdown is 10%. Removing that factor is a
    deliberate loosening, not a safety improvement. (November
    evaluation §3: the measure is the peak-to-current retreat, not the
    day's PnL -- a 9% daily loss at the peak is dd 0, not dd 0.09.)
    """
    g = RiskGovernor(make_state(equity=9100.0, peak=10000.0))  # 9% below peak
    reasons = []
    check = g._check_drawdown(g._enforceable_limits(None), reasons)
    assert check["detail"]["dd"] == pytest.approx(0.09)
    assert check["passed"] is True
    assert reasons == []

    at_cap = RiskGovernor(make_state(equity=9000.0, peak=10000.0))  # 10% == the cap
    reasons_at = []
    check_at = at_cap._check_drawdown(at_cap._enforceable_limits(None), reasons_at)
    assert check_at["passed"] is False
    assert any("drawdown too high" in r for r in reasons_at)
