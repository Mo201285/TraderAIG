"""Veto-row completeness: every refusal writes a complete, strategy-linked row.

The veto-row fix (2026-12-07) closes the Dec 5 gap: 6 approved BTCUSD
shorts were refused by the broker ("Invalid stops") with NO veto row
anywhere, because only the governor-veto path wrote rows and the
post-approval execution-refusal funnel did not.

(a) each refusal reason produces a complete row -- the governor checks
    (parametrized over every deterministically triggerable check), every
    `VetoReasonCode` through the single writer, and the executor / school /
    pipeline refusal paths;
(b) the Dec-5-shaped case: a broker "Invalid stops" refusal on an approved
    BTCUSD short (strategy v3, 0.13 lots) writes a complete row;
(c) the row -> strategy linkage query: per-strategy veto counts by reason.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import execution.mt5_adapter as adapter_mod  # noqa: E402
from core.contracts import Candle, TradeDirection  # noqa: E402
from core.pipeline import TradingLoop  # noqa: E402
from core.rejection import RejectionReason  # noqa: E402
from core.state import AccountState, CanonicalState, MarketState, PositionState, state  # noqa: E402
from decision.candidate import TradeCandidate  # noqa: E402
from decision.opportunity import Opportunity  # noqa: E402
from execution.engine import ExecutionStatus  # noqa: E402
from execution.mt5_adapter import LiveMT5Executor  # noqa: E402
from governance.identity import RiskPolicy  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import RiskVetoRepository  # noqa: E402
from risk.governor import RiskDecision, RiskDecisionKind, RiskGovernor  # noqa: E402
from risk.veto_record import COMPLETE_ROW_FIELDS, VetoReasonCode, record_refusal  # noqa: E402

ACCOUNT = "TEST-ACCT-A"
STRATEGY_V3 = "btcusd:ict_liquidity_sweep_reversal:v3"
STRATEGY_V1 = "btcusd:ict_liquidity_sweep_reversal:v1"


@pytest.fixture(autouse=True)
def _clean_state():
    store = CanonicalState()
    state.__dict__.clear()
    state.__dict__.update(store.__dict__)
    yield
    state.__dict__.clear()
    state.__dict__.update(store.__dict__)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _assert_complete_row(row, *, kind, reason_code, strategy_id,
                         account_id, symbol, thesis_id, size):
    """Every field of a complete row is present and non-blank."""
    for field in COMPLETE_ROW_FIELDS:
        assert field in row, f"missing field {field}"
    assert isinstance(row["decision_id"], str) and row["decision_id"]
    assert row["kind"] == kind
    assert isinstance(row["reason"], str) and row["reason"]
    assert row["reason_code"] == reason_code
    assert row["reason_code"] != "unspecified"
    assert row["strategy_id"] == strategy_id
    assert row["account_id"] == account_id
    assert row["symbol"] == symbol
    assert row["thesis_id"] == thesis_id
    assert row["proposed_size"] == pytest.approx(size)
    assert isinstance(row["guard_values"], dict) and row["guard_values"]
    assert isinstance(row["checks"], list)
    assert row["recorded_at"] > 0


def _governor_state(equity=10000.0, login=1556265, spread=0.5):
    s = CanonicalState()
    s.set_account(AccountState(login=login, balance=equity, equity=equity))
    s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.0 + spread,
                                spread=spread, last_price=2000.25,
                                last_tick_time=1.0, tick_size=0.01,
                                tick_value=1.0, volume_min=0.01,
                                volume_step=0.01, volume_max=100.0))
    return s


def _candidate(**overrides):
    fields = dict(candidate_id="c1", thesis_id="t1", symbol="XAUUSD",
                  direction=TradeDirection.LONG, entry=2000.0,
                  stop_loss=1990.0, take_profit=2020.0, size=0.1,
                  risk_reward=2.0, confidence=0.8,
                  strategy_id="xauusd:ict_liquidity_sweep_reversal:v1",
                  strategy_stage="paper")
    fields.update(overrides)
    return TradeCandidate(**fields)


def _add_positions(s, n, symbol="XAUUSD"):
    for i in range(n):
        s.add_position(PositionState(
            position_id=f"p{i}", symbol=symbol,
            direction=TradeDirection.LONG, volume=0.1,
            entry_price=2000.0, current_price=2000.0))


# ---------------------------------------------------------------------------
# (a) governor checks: each veto writes a complete row
# ---------------------------------------------------------------------------

# (setup, expected_code, expected_guard_keys)
GOVERNOR_CASES = [
    ("stop_loss", {"stop_loss": 0.0}, "stop_loss", {"sl"}),
    ("sl_distance", {"stop_loss": 1999.99}, "sl_distance",
     {"sl_distance", "floor", "spread"}),
    ("position_count", {}, "position_count", {"open", "max"}),
    ("one_position", {}, "one_position", {"active", "open"}),
    ("daily_loss", {}, "daily_loss", {"daily_pnl", "limit"}),
    ("drawdown", {}, "drawdown", {"dd"}),
    ("symbol_exposure", {}, "symbol_exposure", {"current", "proposed", "max"}),
    ("size", {"size": 3.0}, "size", {"size", "max"}),
    # Spread-ratio shape: feed-health (step 2) refuses first -- it runs
    # before price_quality on the same bound -- so the row code is
    # feed_health; price_quality still runs and its detail stays in
    # guard_values["price_quality"].
    ("feed_health", {"stop_loss": 1900.0}, "feed_health",
     {"spread", "ratio", "limit"}),
    ("strategy_gate", {"strategy_stage": "research"}, "strategy_gate",
     {"strategy_id", "stage", "floor"}),
]


def _setup_case(name, s):
    policy = None
    if name == "position_count":
        _add_positions(s, 5)
    elif name == "one_position":
        _add_positions(s, 1)
        policy = RiskPolicy(one_position_only=True)
    elif name == "daily_loss":
        s.risk.peak_equity = 10000.0
        s.risk.daily_pnl = -500.0
    elif name == "drawdown":
        s.set_account(AccountState(login=1556265, balance=89000.0, equity=89000.0))
        s.risk.peak_equity = 100000.0
    elif name == "symbol_exposure":
        s.risk.exposure_by_symbol = {"XAUUSD": 6.0}
    elif name == "feed_health":
        s.upsert_market(MarketState(symbol="XAUUSD", bid=2000.0, ask=2010.0,
                                    spread=10.0, last_price=2000.25,
                                    last_tick_time=1.0, tick_size=0.01,
                                    tick_value=1.0, volume_min=0.01,
                                    volume_step=0.01, volume_max=100.0))
    return policy


@pytest.mark.parametrize("name,overrides,code,guard_keys",
                         GOVERNOR_CASES,
                         ids=[c[0] for c in GOVERNOR_CASES])
def test_governor_veto_writes_complete_row(name, overrides, code, guard_keys):
    s = _governor_state()
    policy = _setup_case(name, s)
    g = RiskGovernor(state_ref=s)
    decision = g.veto_reason(_candidate(**overrides), policy=policy)
    assert decision.kind == RiskDecisionKind.VETOED, decision.reason
    assert len(s.risk.vetoes) == 1
    row = s.risk.vetoes[0]
    _assert_complete_row(row, kind="vetoed", reason_code=code,
                         strategy_id="xauusd:ict_liquidity_sweep_reversal:v1",
                         account_id="1556265", symbol="XAUUSD",
                         thesis_id="t1", size=overrides.get("size", 0.1))
    failed = [c for c in row["checks"] if not c.get("passed", True)]
    assert failed and failed[0]["name"] == code
    assert guard_keys <= set(row["guard_values"][code].keys())
    if name == "feed_health":
        # The downstream price-quality guard still measured the same
        # spread shape; feed-health is simply the first refusal.
        assert "price_quality" in row["guard_values"]


def test_governor_veto_uses_explicit_account_id():
    s = _governor_state()
    _add_positions(s, 5)
    g = RiskGovernor(state_ref=s)
    g.veto_reason(_candidate(), account_id="REGISTRY-ACC-9")
    assert s.risk.vetoes[0]["account_id"] == "REGISTRY-ACC-9"


# ---------------------------------------------------------------------------
# (a) every reason code through the single writer
# ---------------------------------------------------------------------------

def test_every_reason_code_produces_complete_row():
    s = _governor_state()
    for code in VetoReasonCode:
        if code == VetoReasonCode.UNSPECIFIED:
            continue
        row = record_refusal(
            s, _candidate(), kind="refused",
            reason=f"probe refusal for {code.value}",
            reason_code=code.value, account_id=ACCOUNT,
            guard_values={"probe": True})
        _assert_complete_row(row, kind="refused", reason_code=code.value,
                             strategy_id="xauusd:ict_liquidity_sweep_reversal:v1",
                             account_id=ACCOUNT, symbol="XAUUSD",
                             thesis_id="t1", size=0.1)
    assert len(s.risk.vetoes) == len(VetoReasonCode) - 1
    codes = {r["reason_code"] for r in s.risk.vetoes}
    assert codes == {c.value for c in VetoReasonCode if c != VetoReasonCode.UNSPECIFIED}


def test_unknown_reason_code_coerces_to_unspecified_but_row_stays_complete():
    s = _governor_state()
    row = record_refusal(s, _candidate(), reason="something unheard of",
                         reason_code="not_a_real_code", account_id=ACCOUNT,
                         guard_values={"probe": True})
    assert row["reason_code"] == "unspecified"
    assert row["reason"] == "something unheard of"
    for field in COMPLETE_ROW_FIELDS:
        assert field in row


# ---------------------------------------------------------------------------
# (b) the Dec-5-shaped case: broker refuses an approved BTCUSD short
# ---------------------------------------------------------------------------

def _make_fake_mt5():
    mt5 = SimpleNamespace()
    mt5.TRADE_ACTION_DEAL = 1
    mt5.ORDER_TYPE_BUY = 0
    mt5.ORDER_TYPE_SELL = 1
    mt5.ORDER_TIME_GTC = 0
    mt5.ORDER_FILLING_IOC = 1
    mt5.ORDER_FILLING_FOK = 0
    mt5.ORDER_FILLING_RETURN = 2
    mt5.ORDER_FILLING_BOC = 3
    mt5.TIMEFRAME_M1 = 1
    mt5.TIMEFRAME_M5 = 5
    mt5.TIMEFRAME_M15 = 15
    mt5.TIMEFRAME_H1 = 16385
    mt5.TRADE_RETCODE_DONE = 10009
    mt5.last_error = lambda: (10011, "no error")
    mt5.initialize = lambda **kw: True
    mt5.shutdown = lambda: None
    mt5.symbol_select = lambda sym, select: True
    mt5.terminal_info = lambda: SimpleNamespace(name="fake",
                                                trade_allowed=True,
                                                connected=True)
    return mt5


class _PermissiveGate:
    """A local gate that approves, so the venue is the only thing left to refuse."""

    def veto_reason(self, candidate, policy=None,
                    spread_ratio_limit=None, *, account_id=None):
        return RiskDecision(decision_id="gate-1",
                            candidate_id=candidate.candidate_id,
                            kind=RiskDecisionKind.APPROVED, reason="ok")


def _dec5_candidate():
    # The Dec 5 shape: an approved BTCUSD short, 0.13 lots, stop above entry.
    return TradeCandidate(
        candidate_id="cand-dec5", thesis_id="thesis-dec5", symbol="BTCUSD",
        direction=TradeDirection.SHORT, entry=44422.84, stop_loss=45063.58,
        take_profit=43000.0, size=0.13, risk_reward=2.0, confidence=0.8,
        strategy_id=STRATEGY_V3, strategy_stage="paper")


def _approved_decision(candidate):
    return RiskDecision(decision_id="d-dec5", candidate_id=candidate.candidate_id,
                        kind=RiskDecisionKind.APPROVED, reason="ok")


def test_dec5_shaped_broker_refusal_writes_complete_row(monkeypatch):
    """Dec 5: the broker refused 6 approved shorts ("Invalid stops") and no
    veto row existed for any of them. The refusal must now write a row."""
    fake = _make_fake_mt5()
    fake.symbol_info = lambda sym: SimpleNamespace(volume_min=0.01,
                                                   volume_max=10.0,
                                                   trade_stops_level=0)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(ask=44423.0, bid=44422.84)
    fake.order_send = lambda request: SimpleNamespace(
        retcode=10019, comment="Invalid stops", order=0, price=0.0)
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)

    adapter = adapter_mod.MT5Adapter(account_id=ACCOUNT)
    adapter._initialized = True
    monkeypatch.setattr(adapter, "_gate", _PermissiveGate())
    monkeypatch.setattr(adapter, "_live_execution_refusal", lambda: None)

    candidate = _dec5_candidate()
    assert adapter.place_position(candidate, RiskDecisionKind.APPROVED) is None
    assert adapter.status()["last_rejection"]["code"] == "invalid_stops"

    rows = [r for r in state.risk.vetoes
            if r.get("candidate_id") == "cand-dec5"]
    assert len(rows) == 1, "the broker refusal must write exactly one veto row"
    _assert_complete_row(rows[0], kind="refused", reason_code="invalid_stops",
                         strategy_id=STRATEGY_V3, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-dec5", size=0.13)
    assert rows[0]["guard_values"]["rejection_class"] == "venue_send"


def test_dec5_shaped_refusal_through_executor_writes_row(monkeypatch):
    """Same refusal through the live executor funnel: the ticket is REJECTED
    with the venue code AND the veto row exists (Dec 5 had the ticket but
    no row)."""
    fake = _make_fake_mt5()
    fake.symbol_info = lambda sym: SimpleNamespace(volume_min=0.01,
                                                   volume_max=10.0,
                                                   trade_stops_level=0)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(ask=44423.0, bid=44422.84)
    fake.order_send = lambda request: SimpleNamespace(
        retcode=10019, comment="Invalid stops", order=0, price=0.0)
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)

    adapter = adapter_mod.MT5Adapter(account_id=ACCOUNT)
    adapter._initialized = True
    monkeypatch.setattr(adapter, "_gate", _PermissiveGate())
    monkeypatch.setattr(adapter, "_live_execution_refusal", lambda: None)
    executor = LiveMT5Executor(adapter, account_id=ACCOUNT)

    candidate = _dec5_candidate()
    ticket = executor.execute(candidate, _approved_decision(candidate))

    assert ticket is not None
    assert ticket.status == ExecutionStatus.REJECTED
    assert ticket.rejection_code == "invalid_stops"
    rows = [r for r in state.risk.vetoes
            if r.get("candidate_id") == "cand-dec5"]
    assert len(rows) == 1
    _assert_complete_row(rows[0], kind="refused", reason_code="invalid_stops",
                         strategy_id=STRATEGY_V3, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-dec5", size=0.13)


# ---------------------------------------------------------------------------
# (a) executor refusal paths
# ---------------------------------------------------------------------------

class _RefusingAdapter:
    """A terminal that answers and refuses, like a broker with a min-stop rule."""

    connected = True

    def __init__(self, reason: str = "Invalid stops") -> None:
        self.reason = reason
        self._last_rejection: RejectionReason | None = None
        self._last_error = reason

    def _lazy_connect_if_possible(self) -> bool:
        return True

    def place_position(self, candidate, decision_kind, **kwargs):
        self._last_rejection = RejectionReason.venue_send(self.reason)
        return None

    def status(self):
        return {"last_error": self._last_error}

    def sync_positions(self):
        return []


class _UnreachableAdapter(_RefusingAdapter):
    def _lazy_connect_if_possible(self) -> bool:
        return False


def _btc_candidate(**overrides):
    fields = dict(candidate_id="cand-1", thesis_id="thesis-1", symbol="BTCUSD",
                  direction=TradeDirection.LONG, entry=100.0, stop_loss=99.0,
                  take_profit=102.0, size=0.1, risk_reward=2.0, confidence=0.8,
                  strategy_id=STRATEGY_V1, strategy_stage="paper")
    fields.update(overrides)
    return TradeCandidate(**fields)


def _approved() -> RiskDecision:
    return RiskDecision(decision_id="d1", candidate_id="cand-1",
                        kind=RiskDecisionKind.APPROVED, reason="ok")


def test_executor_non_approved_decision_writes_row():
    executor = LiveMT5Executor(_RefusingAdapter(), account_id=ACCOUNT)
    vetoed = RiskDecision(decision_id="d-veto", candidate_id="cand-1",
                          kind=RiskDecisionKind.VETOED, reason="too many open positions")
    assert executor.execute(_btc_candidate(), vetoed) is None
    rows = [r for r in state.risk.vetoes if r.get("candidate_id") == "cand-1"]
    assert len(rows) == 1
    _assert_complete_row(rows[0], kind="refused", reason_code="not_approved",
                         strategy_id=STRATEGY_V1, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-1", size=0.1)
    assert rows[0]["guard_values"]["governor_decision_id"] == "d-veto"


def test_executor_no_linkage_abstention_writes_row():
    executor = LiveMT5Executor(_RefusingAdapter(), account_id=ACCOUNT)
    candidate = _btc_candidate(strategy_id="", strategy_stage=None)
    ticket = executor.execute(candidate, _approved())
    assert ticket is not None
    assert ticket.status == ExecutionStatus.REJECTED
    rows = [r for r in state.risk.vetoes if r.get("candidate_id") == "cand-1"]
    assert len(rows) == 1
    row = rows[0]
    assert row["reason_code"] == "no_live_strategy_linkage"
    assert row["kind"] == "refused"
    assert row["strategy_id"] is None  # no strategy was ever resolved
    assert row["symbol"] == "BTCUSD" and row["account_id"] == ACCOUNT
    assert row["guard_values"]["governor_decision_id"] == "d1"


def test_executor_terminal_unreachable_writes_row():
    executor = LiveMT5Executor(_UnreachableAdapter(), account_id=ACCOUNT)
    ticket = executor.execute(_btc_candidate(), _approved())
    assert ticket is not None
    assert ticket.status == ExecutionStatus.ERROR
    rows = [r for r in state.risk.vetoes if r.get("candidate_id") == "cand-1"]
    assert len(rows) == 1
    _assert_complete_row(rows[0], kind="refused",
                         reason_code="terminal_unreachable",
                         strategy_id=STRATEGY_V1, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-1", size=0.1)


def test_executor_worker_missing_writes_row():
    executor = LiveMT5Executor(_RefusingAdapter(), account_id=ACCOUNT,
                               require_worker=True)
    ticket = executor.execute(_btc_candidate(), _approved())
    assert ticket is not None
    assert ticket.status == ExecutionStatus.ERROR
    rows = [r for r in state.risk.vetoes if r.get("candidate_id") == "cand-1"]
    assert len(rows) == 1
    _assert_complete_row(rows[0], kind="refused", reason_code="worker_missing",
                         strategy_id=STRATEGY_V1, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-1", size=0.1)


def _worker_executor(monkeypatch, client):
    import execution.worker_client as worker_client_mod
    monkeypatch.setattr(worker_client_mod, "WorkerClient", client)
    endpoint = SimpleNamespace(account_id=ACCOUNT)
    executor = LiveMT5Executor(_RefusingAdapter(), account_id=ACCOUNT,
                               endpoint_resolver=lambda account_id: endpoint)
    monkeypatch.setattr(executor, "_reask_worker_order",
                        lambda *a, **k: None)
    return executor


def test_executor_worker_transport_failure_writes_row(monkeypatch):
    from execution.worker_client import WorkerError

    class _FailingClient:
        def __init__(self, endpoint):
            pass

        def place_order(self, frame):
            raise WorkerError("connection refused")

    executor = _worker_executor(monkeypatch, _FailingClient)
    ticket = executor.execute(_btc_candidate(), _approved())
    assert ticket is not None
    assert ticket.status == ExecutionStatus.ERROR
    rows = [r for r in state.risk.vetoes if r.get("candidate_id") == "cand-1"]
    assert len(rows) == 1
    _assert_complete_row(rows[0], kind="refused",
                         reason_code="worker_unreachable",
                         strategy_id=STRATEGY_V1, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-1", size=0.1)


def test_executor_worker_rejection_writes_row(monkeypatch):
    class _RejectingClient:
        def __init__(self, endpoint):
            pass

        def place_order(self, frame):
            return {"ok": False, "error": "Invalid stops"}

    executor = _worker_executor(monkeypatch, _RejectingClient)
    ticket = executor.execute(_btc_candidate(), _approved())
    assert ticket is not None
    assert ticket.status == ExecutionStatus.REJECTED
    rows = [r for r in state.risk.vetoes if r.get("candidate_id") == "cand-1"]
    assert len(rows) == 1
    _assert_complete_row(rows[0], kind="refused", reason_code="invalid_stops",
                         strategy_id=STRATEGY_V1, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-1", size=0.1)
    assert rows[0]["guard_values"]["rail"] == "worker"


def test_executor_worker_inconsistent_reply_writes_row(monkeypatch):
    class _InconsistentClient:
        def __init__(self, endpoint):
            pass

        def place_order(self, frame):
            return {"ok": True, "position": {}}

    executor = _worker_executor(monkeypatch, _InconsistentClient)
    ticket = executor.execute(_btc_candidate(), _approved())
    assert ticket is not None
    assert ticket.status == ExecutionStatus.ERROR
    rows = [r for r in state.risk.vetoes if r.get("candidate_id") == "cand-1"]
    assert len(rows) == 1
    _assert_complete_row(rows[0], kind="refused",
                         reason_code="worker_inconsistent_reply",
                         strategy_id=STRATEGY_V1, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-1", size=0.1)


# ---------------------------------------------------------------------------
# (a) pipeline refusal paths: governor error + school block
# ---------------------------------------------------------------------------

class _Board:
    """A durable board stand-in that remembers what was written to it."""

    def __init__(self, opportunities=None) -> None:
        self._items = list(opportunities or [])
        self.updated = []
        self.attempts = []
        self.outcomes = []

    def ready_to_execute(self, symbol=None):
        return list(self._items)

    def update(self, opp):
        self.updated.append(opp)
        return opp

    def record_episode_attempt(self, opp):
        self.attempts.append(opp)
        return opp

    def record_episode_outcome(self, opp, outcome, rejection_class=None,
                               rejection_code=None):
        self.outcomes.append((opp, outcome, rejection_class, rejection_code))
        return opp


class _Ledger:
    def __init__(self) -> None:
        self.records = []

    def record(self, record):
        self.records.append(record)


def _opportunity() -> Opportunity:
    opp = Opportunity(
        opportunity_id="OPP-TEST-1", symbol="BTCUSD", direction="long",
        source="schools:institutional", session_key="s",
        thesis_id="thesis-1", candidate_id="cand-1",
        strategy_id=STRATEGY_V1, strategy_stage="paper",
        entry=100.0, stop_loss=99.0, take_profit=102.0,
        size=0.1, risk_reward=2.0, confidence=0.8, priority=90, score=90.0)
    opp.approve(note="operator approved")
    return opp


class _RaisingGovernor:
    def veto_reason(self, candidate, policy=None, spread_ratio_limit=None,
                    account_id=None):
        raise RuntimeError("governor store unavailable")


def _loop_with(monkeypatch, governor, board, ledger_ref, school_board=None):
    from execution.bridge import MT5Bridge
    monkeypatch.setattr(MT5Bridge, "send_signal",
                        lambda bridge, candidate: True)
    return TradingLoop("BTCUSD", enable_execution=True,
                       opportunity_board_ref=board, governor_ref=governor,
                       ledger_ref=ledger_ref, account_id=ACCOUNT,
                       school_board_ref=school_board)


def test_pipeline_governor_error_writes_row(monkeypatch):
    monkeypatch.setenv("TRADERAIG_OPPORTUNITY_GATE", "1")
    board = _Board([_opportunity()])
    loop = _loop_with(monkeypatch, _RaisingGovernor(), board, _Ledger())
    loop._execute_approved_opportunities(
        [], context=SimpleNamespace(user_policy=None))
    assert board.updated == []  # still pending, never executed
    rows = [r for r in state.risk.vetoes if r.get("candidate_id") == "cand-1"]
    assert len(rows) == 1
    _assert_complete_row(rows[0], kind="refused", reason_code="governor_error",
                         strategy_id=STRATEGY_V1, account_id=ACCOUNT,
                         symbol="BTCUSD", thesis_id="thesis-1", size=0.1)
    assert "governor store unavailable" in rows[0]["reason"]


def test_pipeline_school_block_writes_row(monkeypatch):
    delib = SimpleNamespace(
        blocked=True, blocked_by="schools:confluence",
        blocked_reason="no confluence", timestamp=1000.0,
        regime_key="bearish",
        selected=SimpleNamespace(school_id="ict", pattern="liquidity_sweep",
                                 meta={}))

    class _BlockedBoard:
        def deliberate(self, candles, symbol, now, htf):
            return delib

    loop = _loop_with(monkeypatch, _RaisingGovernor(), _Board(), _Ledger(),
                      school_board=_BlockedBoard())
    candle = Candle(symbol="BTCUSD", timeframe="M15", time=1000.0,
                    open=100.0, high=101.0, low=99.0, close=100.5,
                    volume=10.0, tick_volume=10.0)
    loop._run_school_board([candle], context=SimpleNamespace(user_policy=None))
    rows = state.risk.vetoes
    assert len(rows) == 1
    row = rows[0]
    assert row["reason_code"] == "school_blocked"
    assert row["kind"] == "refused"
    assert row["symbol"] == "BTCUSD" and row["account_id"] == ACCOUNT
    # No candidate existed at the block: strategy/size stay explicitly None.
    assert row["strategy_id"] is None
    assert row["proposed_size"] is None
    assert row["guard_values"]["school_id"] == "ict"
    assert row["guard_values"]["blocked_by"] == "schools:confluence"


# ---------------------------------------------------------------------------
# (a) fail-closed persistence: a storage error is loud, never silent
# ---------------------------------------------------------------------------

def test_persist_failure_is_loud_and_keeps_row_in_memory(monkeypatch):
    import persistence.db
    import persistence.repositories

    class FakeSession:
        def close(self):
            pass

    class FailingRepo:
        def save(self, veto):
            raise RuntimeError("store unavailable")

    monkeypatch.setattr(persistence.db, "persistence_enabled", lambda: True)
    monkeypatch.setattr(persistence.db, "make_live_session", FakeSession)
    monkeypatch.setattr(persistence.repositories, "RiskVetoRepository",
                        lambda session: FailingRepo())

    import logging

    # core.logging loggers do not propagate to root, so caplog sees
    # nothing; attach a handler to the "core.state" logger directly.
    messages = []

    class _Capture(logging.Handler):
        def emit(self, record):
            messages.append(record.getMessage())

    logger = logging.getLogger("core.state")
    handler = _Capture(level=logging.ERROR)
    logger.addHandler(handler)
    try:
        row = record_refusal(CanonicalState(), _candidate(),
                             reason="probe", reason_code="position_count",
                             account_id=ACCOUNT,
                             guard_values={"probe": True})
    finally:
        logger.removeHandler(handler)
    # The row is in memory (the state the record was written to keeps it);
    # the failure counter and the error log say so out loud.
    assert row["reason_code"] == "position_count"
    assert any("Veto persistence FAILED" in m for m in messages)


def test_persist_failure_increments_counter(monkeypatch):
    import persistence.db
    import persistence.repositories

    class FakeSession:
        def close(self):
            pass

    class FailingRepo:
        def save(self, veto):
            raise RuntimeError("store unavailable")

    monkeypatch.setattr(persistence.db, "persistence_enabled", lambda: True)
    monkeypatch.setattr(persistence.db, "make_live_session", FakeSession)
    monkeypatch.setattr(persistence.repositories, "RiskVetoRepository",
                        lambda session: FailingRepo())

    s = CanonicalState()
    assert s.risk.veto_persist_failures == 0
    record_refusal(s, _candidate(), reason="probe",
                   reason_code="position_count", account_id=ACCOUNT,
                   guard_values={"probe": True})
    assert s.risk.veto_persist_failures == 1
    assert len(s.risk.vetoes) == 1  # kept in memory either way


# ---------------------------------------------------------------------------
# (c) the row -> strategy linkage query
# ---------------------------------------------------------------------------

def _repo_row(decision_id, strategy_id, reason_code, size=0.13):
    return {
        "decision_id": decision_id,
        "candidate_id": f"c-{decision_id}",
        "kind": "vetoed",
        "reason": f"probe {reason_code}",
        "checks": [{"name": reason_code, "passed": False}],
        "recorded_at": 1000.0,
        "strategy_id": strategy_id,
        "strategy_stage": "paper",
        "account_id": "acc-1",
        "symbol": "BTCUSD",
        "thesis_id": "t-1",
        "proposed_size": size,
        "reason_code": reason_code,
        "guard_values": {"open": 5, "max": 5},
    }


def test_linkage_query_counts_vetoes_per_strategy_by_reason():
    repo = RiskVetoRepository(bind_test_session())
    repo.save(_repo_row("d-v3-pos-1", STRATEGY_V3, "position_count"))
    repo.save(_repo_row("d-v3-pos-2", STRATEGY_V3, "position_count"))
    repo.save(_repo_row("d-v3-stops", STRATEGY_V3, "invalid_stops"))
    repo.save(_repo_row("d-v1-stops", STRATEGY_V1, "invalid_stops"))
    unattributed = _repo_row("d-none", None, "position_count")
    repo.save(unattributed)

    counts = {(c["strategy_id"], c["reason_code"]): c["count"]
              for c in repo.by_strategy()}
    assert counts == {
        (STRATEGY_V3, "position_count"): 2,
        (STRATEGY_V3, "invalid_stops"): 1,
        (STRATEGY_V1, "invalid_stops"): 1,
    }

    v3 = repo.list_by_strategy(STRATEGY_V3)
    assert len(v3) == 3
    assert all(r["strategy_id"] == STRATEGY_V3 for r in v3)
    assert v3[0]["guard_values"] == {"open": 5, "max": 5}
    assert v3[0]["proposed_size"] == pytest.approx(0.13)
    assert v3[0]["reason_code"] in ("position_count", "invalid_stops")

    # The unattributed row is stored and listable, but never counted as a
    # strategy's veto.
    all_rows = repo.list(limit=10)
    assert any(r["decision_id"] == "d-none" and r["strategy_id"] is None
               for r in all_rows)
