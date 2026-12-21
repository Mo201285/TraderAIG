"""Real-account evaluation cycle: risk/governor.py + risk/evaluation.py.

A real account that retreats 10% from its equity peak halts pending a
comprehensive evaluation -- even when the day's loss is small. The halt
survives the midnight-UTC daily reset, vetoes every new candidate, and only
an explicit operator resume closes it. Competition accounts are unchanged:
no trailing halt, auto-resume at midnight UTC, existing gates untouched.
"""

import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection  # noqa: E402
from core.state import AccountState, CanonicalState, MarketState, PositionState  # noqa: E402
from decision.candidate import TradeCandidate  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from risk.evaluation import (  # noqa: E402
    EvaluationHaltStore,
    resolve_account_is_real,
    trailing_drawdown_pct,
)
from risk.governor import RiskDecisionKind, RiskGovernor  # noqa: E402


def _unique_account():
    return f"acct-eval-{uuid.uuid4().hex[:12]}"


def _state(peak=100000.0, equity=100000.0, daily_pnl=0.0, n_open=0):
    s = CanonicalState()
    s.set_account(AccountState(login=1394844, balance=peak, equity=peak))
    s.set_account(AccountState(login=1394844, balance=equity, equity=equity))
    s.risk.daily_pnl = daily_pnl
    s.upsert_market(MarketState(symbol="BTCUSD", bid=97000.0, ask=97010.0,
                                spread=10.0, last_price=97005.0, last_tick_time=1.0,
                                tick_size=0.1, tick_value=1.0,
                                volume_min=0.01, volume_step=0.01, volume_max=100.0))
    for i in range(n_open):
        s.add_position(PositionState(
            position_id=f"p{i}", symbol="BTCUSD", direction=TradeDirection.LONG,
            volume=0.01, entry_price=97000.0, current_price=97000.0))
    return s


def _candidate():
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol="BTCUSD",
        direction=TradeDirection.LONG, entry=97005.0, stop_loss=96000.0,
        take_profit=99000.0, size=0.01, risk_reward=2.0, confidence=0.8)


def _governor(state, account_id, is_real, store):
    return RiskGovernor(
        state_ref=state,
        evaluation_scope_resolver=lambda: {"account_id": account_id,
                                           "is_real": is_real},
        evaluation_halt_store=store)


def _store():
    return EvaluationHaltStore(session=bind_test_session())


def _halt_check(decision):
    return next(c for c in decision.checks if c["name"] == "evaluation_halt")


def _open_halt(store, account_id):
    return store.open_halt(account_id, trigger="trailing_drawdown",
                           daily_pnl=-200.0, peak_equity=100000.0,
                           current_equity=90000.0)


def test_trailing_drawdown_pct():
    assert abs(trailing_drawdown_pct(100000.0, 90000.0) - 0.10) < 1e-9
    assert trailing_drawdown_pct(100000.0, 100000.0) == 0.0
    assert abs(trailing_drawdown_pct(100000.0, 110000.0) + 0.10) < 1e-9
    assert trailing_drawdown_pct(0.0, 0.0) is None
    assert trailing_drawdown_pct(100000.0, None) is None


def test_resolve_account_is_real_reads_verified_environment():
    class _Service:
        def __init__(self, env):
            self._env = env

        def status(self, account_id):
            return {"account_environment": self._env}

    assert resolve_account_is_real("a", _Service("real")) is True
    assert resolve_account_is_real("a", _Service("demo")) is False
    assert resolve_account_is_real("a", _Service("contest")) is False
    assert resolve_account_is_real("a", _Service(None)) is False

    class _Broken:
        def status(self, account_id):
            raise RuntimeError("authorization store down")

    assert resolve_account_is_real("a", _Broken()) is False


def test_trailing_drawdown_trigger_fires_at_10pct_from_peak_with_small_daily_loss():
    # The day's loss is -200 (0.2%): the same-day gates see nothing, but the
    # account is 10% below its peak -- that is the halt.
    account_id = _unique_account()
    store = _store()
    state = _state(peak=100000.0, equity=90000.0, daily_pnl=-200.0)
    governor = _governor(state, account_id, True, store)
    decision = governor.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.VETOED
    assert "account halted pending evaluation" in decision.reason
    check = _halt_check(decision)
    assert check["passed"] is False
    assert check["detail"]["trigger"] == "trailing_drawdown"
    halt = store.get_open_halt(account_id)
    assert halt is not None
    assert halt["trigger"] == "trailing_drawdown"
    assert halt["peak_equity_at_halt"] == 100000.0
    assert halt["current_equity_at_halt"] == 90000.0
    assert halt["daily_pnl_at_halt"] == -200.0
    assert abs(halt["drawdown_pct_at_halt"] - 0.10) < 1e-9


def test_no_trigger_on_daily_loss_below_trailing_threshold():
    # A 2% daily loss on a 1% trailing retreat: within every limit, no halt.
    account_id = _unique_account()
    store = _store()
    state = _state(peak=100000.0, equity=99000.0, daily_pnl=-2000.0)
    governor = _governor(state, account_id, True, store)
    decision = governor.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.APPROVED
    assert store.get_open_halt(account_id) is None


def test_halted_account_candidates_vetoed_with_halt_reason():
    account_id = _unique_account()
    store = _store()
    halt = _open_halt(store, account_id)
    governor = _governor(_state(), account_id, True, store)
    decision = governor.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.VETOED
    assert "account halted pending evaluation" in decision.reason
    assert halt["halt_id"] in decision.reason
    # Short-circuit: the halt is the whole decision, not one reason among many.
    # (The governance block check runs first and passes -- the candidate
    # carries no blocked strategy -- so it is listed, but adds no reason.
    # The shadow trading-windows measurement is likewise appended, always
    # passes, and adds no veto reason.)
    assert [c["name"] for c in decision.checks] == ["strategy_blocked",
                                                    "evaluation_halt",
                                                    "trading_windows_shadow"]


def test_halt_survives_roll_risk_day():
    account_id = _unique_account()
    store = _store()
    _open_halt(store, account_id)
    state = _state(daily_pnl=-200.0)
    state.risk.last_day_epoch = int(time.time() // 86400) - 1
    governor = _governor(state, account_id, True, store)
    decision = governor.veto_reason(_candidate())
    assert state.risk.daily_pnl == 0.0  # the reset happened
    assert decision.kind == RiskDecisionKind.VETOED
    assert "account halted pending evaluation" in decision.reason
    assert store.get_open_halt(account_id) is not None


def test_resume_is_explicit_only():
    account_id = _unique_account()
    store = _store()
    halt = _open_halt(store, account_id)
    state = _state()
    governor = _governor(state, account_id, True, store)
    # No resume after the daily reset.
    state.risk.last_day_epoch = int(time.time() // 86400) - 1
    assert governor.veto_reason(_candidate()).kind == RiskDecisionKind.VETOED
    # No resume on engine restart: a fresh governor on the same store.
    restarted = _governor(_state(), account_id, True, store)
    assert restarted.veto_reason(_candidate()).kind == RiskDecisionKind.VETOED
    # Only the explicit resume closes it.
    store.resume(halt["halt_id"], conditions={"max_risk_per_trade": 0.005},
                 decided_by="operator")
    assert store.get_open_halt(account_id) is None
    fresh = _governor(_state(), account_id, True, store)
    assert fresh.veto_reason(_candidate()).kind == RiskDecisionKind.APPROVED


def test_competition_account_still_auto_resumes_at_midnight():
    # A competition account 1% below its peak (well inside the 10%
    # trailing cap, so the corrected drawdown gate does not veto it):
    # no trailing halt, and trading continues after the reset. The
    # 10%-below-peak figures of the real-account trigger would now
    # veto via the drawdown gate itself -- that is the corrected gate
    # doing its job, not a halt -- so this test keeps its retreat
    # small to prove the point it is about: no halt, auto-resume.
    account_id = _unique_account()
    store = _store()
    state = _state(peak=100000.0, equity=99000.0, daily_pnl=-200.0)
    governor = _governor(state, account_id, False, store)
    assert governor.veto_reason(_candidate()).kind == RiskDecisionKind.APPROVED
    assert store.get_open_halt(account_id) is None
    state.risk.last_day_epoch = int(time.time() // 86400) - 1
    assert governor.veto_reason(_candidate()).kind == RiskDecisionKind.APPROVED
    assert state.risk.daily_pnl == 0.0
    assert store.get_open_halt(account_id) is None


def test_competition_daily_loss_gate_unchanged():
    # The existing 3% daily-loss gate still bites for competition accounts.
    store = _store()
    state = _state(daily_pnl=-3500.0)
    governor = _governor(state, _unique_account(), False, store)
    decision = governor.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.VETOED
    assert "daily loss limit reached" in decision.reason


def test_open_positions_keep_existing_rules_while_halted():
    # The halt refuses NEW candidates; it never touches an open position --
    # no force-close authority, and TP/SL/time-stop keep running elsewhere.
    account_id = _unique_account()
    store = _store()
    halt = store.open_halt(account_id, trigger="trailing_drawdown",
                           daily_pnl=-200.0, peak_equity=100000.0,
                           current_equity=90000.0,
                           open_positions=1, open_symbols=["BTCUSD"])
    state = _state(n_open=1)
    governor = _governor(state, account_id, True, store)
    decision = governor.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.VETOED
    assert "account halted pending evaluation" in decision.reason
    assert len(state.open_positions()) == 1
    assert halt["open_positions_at_halt"] == 1
    assert halt["open_symbols_at_halt"] == ["BTCUSD"]


def test_default_governor_has_no_halt_check():
    # No scope resolver, no store: the feature is inert, existing behaviour.
    # The retreat is 1% (inside the 10% trailing cap) so the corrected
    # drawdown gate does not veto: this test is about the halt being
    # inert, not about the gate, and the old 10%-below-peak setup is
    # exactly what the corrected gate now vetoes.
    state = _state(peak=100000.0, equity=99000.0, daily_pnl=-200.0)
    decision = RiskGovernor(state_ref=state).veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.APPROVED
    check = _halt_check(decision)
    assert check["passed"] is True
    assert check["detail"] == {"active": False}


def test_fail_closed_when_halt_store_errors():
    class _BrokenStore:
        def get_open_halt(self, account_id):
            raise RuntimeError("database unavailable")

        def open_halt(self, *args, **kwargs):
            raise RuntimeError("database unavailable")

    governor = _governor(_state(), _unique_account(), True, _BrokenStore())
    decision = governor.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.VETOED
    assert "evaluation halt status unavailable" in decision.reason


def test_pending_halt_vetoes_when_persistence_fails_then_records():
    class _FailOnceStore:
        def __init__(self):
            self._halt = None
            self.fail_open = True

        def get_open_halt(self, account_id):
            return self._halt

        def open_halt(self, account_id, **kwargs):
            if self.fail_open:
                self.fail_open = False
                raise RuntimeError("database unavailable")
            self._halt = {"halt_id": "halt_test",
                          "trigger": kwargs.get("trigger"),
                          "status": "open"}
            return self._halt

    account_id = _unique_account()
    store = _FailOnceStore()
    governor = _governor(_state(peak=100000.0, equity=90000.0, daily_pnl=-200.0),
                         account_id, True, store)
    first = governor.veto_reason(_candidate())
    assert first.kind == RiskDecisionKind.VETOED
    assert "account halted pending evaluation" in first.reason
    assert governor._pending_evaluation_halt is not None
    second = governor.veto_reason(_candidate())
    assert second.kind == RiskDecisionKind.VETOED
    assert governor._pending_evaluation_halt is None
    assert store.get_open_halt(account_id) is not None
