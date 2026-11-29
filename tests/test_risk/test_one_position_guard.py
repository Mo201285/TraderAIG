"""One-position guard (The5ers gate 3): risk/governor.py.

The guard is a governor gate, enabled per account by the
`one_position_only` flag on the account's effective RiskPolicy. It refuses
a new position while the account holds one open, allows one when flat, and
refuses when the open-position state was never established (fail-closed).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection
from core.state import AccountState, CanonicalState, MarketState, PositionState
from decision.candidate import TradeCandidate
from governance.identity import RiskPolicy
from risk.governor import RiskGovernor, RiskDecisionKind


_ONE_POSITION = RiskPolicy(one_position_only=True)


def _state(n_open=0, login=1, equity=10000.0):
    s = CanonicalState()
    if login:
        s.set_account(AccountState(login=login, balance=equity, equity=equity))
    s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5,
                                spread=0.5, last_price=2000.25, last_tick_time=1.0,
                                tick_size=0.01, tick_value=1.0,
                                volume_min=0.01, volume_step=0.01, volume_max=100.0))
    for i in range(n_open):
        s.add_position(PositionState(
            position_id=f"p{i}", symbol="XAUUSD", direction=TradeDirection.LONG,
            volume=0.1, entry_price=2000.0, current_price=2000.0))
    return s


def _candidate():
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol="XAUUSD",
        direction=TradeDirection.LONG, entry=2000.0, stop_loss=1990.0,
        take_profit=2020.0, size=0.1, risk_reward=2.0, confidence=0.8)


def _one_position_check(decision):
    return next(c for c in decision.checks if c["name"] == "one_position")


def test_refuses_new_position_while_one_is_open():
    g = RiskGovernor(state_ref=_state(n_open=1))
    d = g.veto_reason(_candidate(), policy=_ONE_POSITION)
    assert d.kind == RiskDecisionKind.VETOED
    assert "one open position already held" in d.reason
    check = _one_position_check(d)
    assert check["passed"] is False
    assert check["detail"]["open"] == 1
    assert check["detail"]["reason"] == "position_open"


def test_allows_position_when_flat():
    g = RiskGovernor(state_ref=_state(n_open=0))
    d = g.veto_reason(_candidate(), policy=_ONE_POSITION)
    assert d.kind == RiskDecisionKind.APPROVED
    check = _one_position_check(d)
    assert check["passed"] is True
    assert check["detail"] == {"active": True, "open": 0}


def test_allows_position_after_the_open_one_closes():
    s = _state(n_open=1)
    s.close_position("p0", 2010.0)
    g = RiskGovernor(state_ref=s)
    d = g.veto_reason(_candidate(), policy=_ONE_POSITION)
    assert d.kind == RiskDecisionKind.APPROVED
    assert _one_position_check(d)["detail"]["open"] == 0


def test_fail_closed_when_position_state_was_never_established():
    # No account sync ever happened (login 0): the empty position list
    # proves nothing, so the candidate is refused, not read as flat.
    g = RiskGovernor(state_ref=_state(n_open=0, login=0))
    d = g.veto_reason(_candidate(), policy=_ONE_POSITION)
    assert d.kind == RiskDecisionKind.VETOED
    assert "one-position state unverified" in d.reason
    check = _one_position_check(d)
    assert check["passed"] is False
    assert check["detail"]["reason"] == "state_unverified"


def test_per_account_isolation():
    # Account A holds a position; account B is flat. Same flag-on policy.
    s_a = _state(n_open=1)
    s_b = _state(n_open=0)
    g_a = RiskGovernor(state_ref=s_a)
    g_b = RiskGovernor(state_ref=s_b)
    d_a = g_a.veto_reason(_candidate(), policy=_ONE_POSITION)
    d_b = g_b.veto_reason(_candidate(), policy=_ONE_POSITION)
    assert d_a.kind == RiskDecisionKind.VETOED
    assert d_b.kind == RiskDecisionKind.APPROVED
    # And B's state was never touched by A's veto.
    assert len(s_b.open_positions()) == 0


def test_flag_off_leaves_existing_behaviour_unchanged():
    # Default policy: one open position is fine (max_open_positions is 5).
    g = RiskGovernor(state_ref=_state(n_open=1))
    d = g.veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    check = _one_position_check(d)
    assert check["passed"] is True
    assert check["detail"] == {"active": False}
    # And the pre-existing count gate still bites at five.
    g5 = RiskGovernor(state_ref=_state(n_open=5))
    d5 = g5.veto_reason(_candidate())
    assert d5.kind == RiskDecisionKind.VETOED
    assert "too many open positions" in d5.reason
