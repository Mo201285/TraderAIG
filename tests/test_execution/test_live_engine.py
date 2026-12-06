"""Hermetic tests for the live MT5 executor and the LiveEngine, using a
fake adapter so no real terminal is ever touched."""
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, ".")
import core.contracts as contracts
from core.state import (
    AccountState,
    CanonicalState,
    MarketState,
    OrderStatus,
    PositionState,
    state,
)
from core.pipeline import TradingLoop
from decision.candidate import TradeCandidate
from execution.engine import ExecutionStatus
from execution.mt5_adapter import LiveMT5Executor
import execution.worker_client as worker_client_mod
from governance.identity import RiskPolicy
from risk.governor import RiskDecision, RiskDecisionKind


@pytest.fixture(autouse=True)
def _reset_canonical_state():
    """Hermetic tests: never bleed canonical positions/orders into other
    files via the module-global singleton `state`."""
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)
    yield
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)


def make_candidate() -> TradeCandidate:
    return TradeCandidate(
        candidate_id="cand-live-1",
        thesis_id="thesis-live-1",
        symbol="XAUUSD",
        direction=contracts.TradeDirection.LONG,
        entry=4350.0,
        stop_loss=4320.0,
        take_profit=4410.0,
        size=0.01,
        risk_reward=2.0,
        confidence=0.65,
        strategy_id="xauusd:ict_liquidity_sweep_reversal:v1",
        strategy_stage="paper",
    )


def approved_decision() -> RiskDecision:
    return RiskDecision(decision_id="d-live-1", candidate_id="cand-live-1",
                        kind=RiskDecisionKind.APPROVED, reason="ok")


class FakePos:
    position_id = "mt5-pos-77"
    entry_price = 4350.21
    volume = 0.01
    symbol = "XAUUSD"

    def as_dict(self):
        return {"position_id": self.position_id, "entry_price": self.entry_price,
                "volume": self.volume, "symbol": self.symbol}


class FakeAdapter:
    def __init__(self, result):
        self.result = result
        self.connected = False
        self._last_error = ""
        self.synced = 0
        self.positions = []
        self.history_days = []
        self.fetch_candles = MagicMock()

    @property
    def available(self):
        return True

    def status(self):
        return {"last_error": self._last_error, "positions": self.positions,
                "session_login": "123"}

    def connect(self):
        self.connected = True
        return True

    def _lazy_connect_if_possible(self):
        self.connected = True
        return True

    def sync_positions(self):
        self.synced += 1
        if self.result is not None:
            self.positions = [FakePos()]
        return self.positions

    def sync_account(self):
        account = AccountState(login=123, balance=10000.0, equity=10000.0)
        state.set_account(account)
        return account

    def sync_market(self, symbol):
        pass

    def sync_history(self, days=None):
        self.history_days.append(days)

    def place_position(self, candidate, decision_kind):
        if self.result is None:
            self._last_error = "AutoTrading disabled by client"
        return self.result


def test_live_executor_fills_and_syncs():
    adapter = FakeAdapter(FakePos())
    ex = LiveMT5Executor(adapter)

    ticket = ex.execute(make_candidate(), approved_decision())

    assert ticket.status == ExecutionStatus.FILLED
    assert "filled at 4350.21" in ticket.note
    assert adapter.synced >= 1
    order = state.get_order(ticket.order_id)
    assert order is not None and order.status.name == "FILLED"


def test_live_executor_filled_ticket_is_the_venue_position_id():
    """The filled ticket is the MT5 position id, so the pipeline's
    attribution lands under the key the manager looks up."""
    adapter = FakeAdapter(FakePos())
    ex = LiveMT5Executor(adapter)

    ticket = ex.execute(make_candidate(), approved_decision())

    assert ticket.status == ExecutionStatus.FILLED
    assert ticket.ticket == "mt5-pos-77"


def test_live_executor_worker_fill_ticket_is_the_venue_position_id(
        monkeypatch):
    """Worker fill: the same ticket rule as the local path."""

    class FakeWorkerClient:
        def __init__(self, endpoint):
            self.endpoint = endpoint

        def place_order(self, frame):
            return {"ok": True, "position": {
                "position_id": "61496576", "symbol": "BTCUSD",
                "direction": "long", "volume": 0.13,
                "entry_price": 45000.0, "current_price": 45000.0,
                "sl": 44000.0, "tp": 47000.0}}

    class FakeEndpoint:
        account_id = "acct-worker"

    adapter = FakeAdapter(FakePos())
    ex = LiveMT5Executor(adapter)
    monkeypatch.setattr(ex, "_resolve_worker", lambda: FakeEndpoint())
    monkeypatch.setattr(worker_client_mod, "WorkerClient",
                        FakeWorkerClient)

    ticket = ex.execute(make_candidate(), approved_decision())

    assert ticket.status == ExecutionStatus.FILLED
    assert ticket.ticket == "61496576"


def test_live_executor_rejects_on_broker_refusal():
    adapter = FakeAdapter(None)
    ex = LiveMT5Executor(adapter)

    ticket = ex.execute(make_candidate(), approved_decision())

    assert ticket.status == ExecutionStatus.REJECTED
    assert "AutoTrading disabled by client" in ticket.note
    order = state.get_order(ticket.order_id)
    assert order.status == OrderStatus.REJECTED


def test_live_executor_refuses_unapproved():
    adapter = FakeAdapter(FakePos())
    ex = LiveMT5Executor(adapter)
    dec = RiskDecision(decision_id="d2", candidate_id="cand-live-1",
                       kind=RiskDecisionKind.VETOED, reason="nope")
    assert ex.execute(make_candidate(), dec) is None
    assert adapter.synced == 0


def test_live_executor_returns_error_when_disconnect():
    adapter = FakeAdapter(FakePos())
    adapter.connect = lambda: False
    adapter._lazy_connect_if_possible = lambda: False
    ex = LiveMT5Executor(adapter)

    ticket = ex.execute(make_candidate(), approved_decision())

    assert ticket.status == ExecutionStatus.ERROR
    assert "not reachable" in ticket.note


def test_live_engine_cycle_feeds_pipeline():
    from operations.live_engine import LiveEngine
    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = [
        contracts.Candle(symbol="XAUUSD", timeframe="M15",
                         time=1000.0 + i * 900,
                         open=4300.0 + i, high=4301.0 + i,
                         low=4299.0 + i, close=4300.5 + i,
                         volume=100.0, tick_volume=10)
        for i in range(80)
    ]
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter)

    cycles = engine.cycle()

    assert cycles == 1
    assert len(engine.status()["errors"]) == 0


def test_live_engine_history_sync_uses_initial_window_then_throttles():
    from core.market_plane import MarketPlane
    from operations.live_engine import LiveEngine

    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = []
    engine = LiveEngine(
        symbols=["XAUUSD"],
        adapter=adapter,
        plane=MarketPlane(min_pull_interval=0.0),
        history_sync_enabled=True,
        history_sync_interval=60,
        history_initial_days=10000,
    )

    engine.cycle()
    assert adapter.history_days == [10000]

    engine.cycle()
    assert adapter.history_days == [10000]

    engine._history_last_sync -= 61
    engine.cycle()
    assert adapter.history_days == [10000, None]


def test_live_engine_keeps_evaluating_after_the_bar_window_fills():
    """New-bar detection must key on bar TIME, not buffer length.

    The engine reads a fixed 300-bar window, so once warm the buffer length is
    constant. A guard keyed on "the buffer grew" then fed the strategy pipeline
    exactly once and went silent for ever -- while `cycles` kept climbing and
    `errors` stayed empty. That is a healthy-looking engine that has stopped
    deciding anything, which is worse than one that reports it is down.
    """
    from core.market_plane import MarketPlane, MarketRead
    from operations.live_engine import LiveEngine

    adapter = FakeAdapter(FakePos())
    plane = MarketPlane(min_pull_interval=0.0)
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter, htf_timeframe=None,
                        use_school_board=False, plane=plane, poll_seconds=0.0)

    def window(last_time):
        return [contracts.Candle(
                    symbol="XAUUSD", timeframe="M15",
                    time=last_time - 900.0 * (299 - i),
                    open=4300.0, high=4301.0, low=4299.0, close=4300.5,
                    volume=100.0, tick_volume=10)
                for i in range(300)]

    bars = {"last": 5_000_000.0}

    class StubPlane:
        def read(self, sym, tf, count=300, **_kw):
            return MarketRead(symbol=sym, timeframe=tf,
                              candles=window(bars["last"]), source="mt5",
                              freshness="live")

    engine._plane = StubPlane()

    seen = []
    engine._loops["XAUUSD"].on_new_candle = lambda c: seen.append(c[-1].time)

    engine.cycle()                     # first bar of the window
    assert len(seen) == 1
    engine.cycle()                     # same bar still forming: no re-run
    assert len(seen) == 1
    bars["last"] += 900.0              # a new M15 bar closed
    engine.cycle()
    assert len(seen) == 2, "a new bar must reach the pipeline, not starve it"


def test_live_engine_reconciles_positions():
    from operations.live_engine import LiveEngine
    from core.pipeline import recon_engine
    from core.state import PositionState
    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = []
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter)
    for p in state.open_positions():
        state.close_position(p.position_id, p.entry_price)
    state.add_position(PositionState(
        position_id="mt5-pos-77", symbol="XAUUSD",
        direction=contracts.TradeDirection.LONG, volume=0.01,
        entry_price=4350.21, current_price=4350.21, venue="mt5"))

    assert engine.cycle() == 1
    assert recon_engine.verify(
        [p.as_dict() for p in adapter.sync_positions()]) is True


def test_live_engine_reconcile_uses_presync_baseline(monkeypatch):
    """E3 (appendix B): _reconcile verifies against a PRE-sync snapshot, so
    the reconcile result measures broker-vs-store divergence instead of being
    vacuously true after sync_positions rewrites the store to match."""
    from core.pipeline import recon_engine
    from operations.live_engine import LiveEngine
    from core.state import PositionState

    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = []
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter)
    for p in state.open_positions():
        state.close_position(p.position_id, p.entry_price)
    state.add_position(PositionState(
        position_id="mt5-pos-77", symbol="XAUUSD",
        direction=contracts.TradeDirection.LONG, volume=0.01,
        entry_price=4350.21, current_price=4350.21, venue="mt5"))

    captured = {}
    real_verify = recon_engine.verify

    def wrapped(remote, baseline=None):
        captured["baseline"] = dict(baseline or {})
        return real_verify(remote, baseline=baseline)

    monkeypatch.setattr(recon_engine, "verify", wrapped)

    assert engine.cycle() == 1
    assert "mt5-pos-77" in captured["baseline"]
    assert captured["baseline"]["mt5-pos-77"]["volume"] == 0.01


def test_live_engine_reconcile_excludes_simulated_positions(monkeypatch):
    """Simulated positions sharing the canonical state (paper desk, market
    exercise) are tagged venue="paper"/"" and can never exist at the venue;
    the reconciliation baseline must exclude them or every cycle records
    phantom missing_remote mismatches."""
    from core.pipeline import recon_engine
    from operations.live_engine import LiveEngine
    from core.state import PositionState

    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = []
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter)
    for p in state.open_positions():
        state.close_position(p.position_id, p.entry_price)
    state.add_position(PositionState(
        position_id="mt5-pos-77", symbol="XAUUSD",
        direction=contracts.TradeDirection.LONG, volume=0.01,
        entry_price=4350.21, current_price=4350.21, venue="mt5"))
    state.add_position(PositionState(
        position_id="paper-pos-1", symbol="XAUUSD",
        direction=contracts.TradeDirection.LONG, volume=0.01,
        entry_price=4350.21, current_price=4350.21, venue="paper"))

    captured = {}
    real_verify = recon_engine.verify

    def wrapped(remote, baseline=None):
        captured["baseline"] = dict(baseline or {})
        return real_verify(remote, baseline=baseline)

    monkeypatch.setattr(recon_engine, "verify", wrapped)

    assert engine.cycle() == 1
    assert "mt5-pos-77" in captured["baseline"]
    assert "paper-pos-1" not in captured["baseline"]
    state.close_position("paper-pos-1", 4350.21)


def test_live_cycle_detects_external_close_before_sync_mutates_state(monkeypatch):
    """A cycle must reconcile against its pre-sync snapshot, not one already
    rewritten by the initial venue sync."""
    from core.pipeline import recon_engine
    from core.state import PositionState
    from operations.live_engine import LiveEngine

    adapter = FakeAdapter(None)
    adapter.fetch_candles.return_value = []
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter)
    state.add_position(PositionState(
        position_id="externally-closed", symbol="XAUUSD",
        direction=contracts.TradeDirection.LONG, volume=0.01,
        entry_price=4350.21, current_price=4350.21, venue="mt5"))

    captured = {}
    verify = recon_engine.verify
    saved = (list(recon_engine._mismatches), recon_engine._checks,
             recon_engine._last_ok, recon_engine._last_at)

    def record_verify(remote, baseline=None):
        try:
            result = verify(remote, baseline=baseline)
            captured.update(result=result, remote=remote, baseline=baseline)
        finally:
            recon_engine._mismatches = saved[0]
            recon_engine._checks = saved[1]
            recon_engine._last_ok = saved[2]
            recon_engine._last_at = saved[3]
        return result

    monkeypatch.setattr(recon_engine, "verify", record_verify)

    assert engine.cycle() == 1
    assert captured["result"] is False
    assert "externally-closed" in captured["baseline"]
    assert captured["remote"] == []


@pytest.mark.parametrize("paper", [False, True])
def test_cycle_refuses_to_continue_when_account_sync_fails(paper):
    from operations.live_engine import LiveEngine

    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = []
    adapter.sync_account = lambda: None
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter, paper=paper)

    with pytest.raises(RuntimeError, match="MT5 account sync failed"):
        engine.cycle()

    assert adapter.synced == 0
    assert engine._paper_seeded is False


def test_live_cycle_refreshes_account_after_reconnect():
    from operations.live_engine import LiveEngine

    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = []
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter)
    assert engine.cycle() == 1

    adapter.connected = False

    def sync_reconnected_account():
        account = AccountState(login=123, balance=9000.0, equity=9100.0)
        state.set_account(account)
        return account

    adapter.sync_account = sync_reconnected_account
    assert engine.cycle() == 2
    assert state.get_account().balance == 9000.0
    assert state.get_account().equity == 9100.0


def test_paper_cycle_refreshes_account_after_reconnect():
    from operations.live_engine import LiveEngine

    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = []
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter, paper=True)
    assert engine.cycle() == 1
    assert engine._paper_seeded is True

    adapter.connected = False

    def sync_reconnected_account():
        account = AccountState(login=123, balance=8000.0, equity=8200.0)
        state.set_account(account)
        return account

    adapter.sync_account = sync_reconnected_account
    assert engine.cycle() == 2
    assert state.get_account().balance == 8000.0
    assert state.get_account().equity == 8200.0


def test_trading_loop_uses_injected_executor():
    adapter = FakeAdapter(FakePos())
    ex = LiveMT5Executor(adapter)
    loop = TradingLoop("XAUUSD", "M15", enable_execution=True, executor=ex)

    captured = {}
    loop._run_full_pipeline = lambda candles, ctx: captured.update(
        {"ticket": ex.execute(make_candidate(), approved_decision())})

    loop._run_full_pipeline([], None)

    assert captured["ticket"].status == ExecutionStatus.FILLED


class PaperFeedAdapter:
    """Fake live feed: growing candle window + live bid/ask market state."""

    def __init__(self, candles):
        self.candles = list(candles)
        self.connected = False
        self._last_error = ""
        self.i = 0
        self.placed = 0

    @property
    def available(self):
        return True

    def status(self):
        return {"last_error": self._last_error, "session_login": "paper"}

    def connect(self):
        self.connected = True
        return True

    def disconnect(self):
        self.connected = False

    def sync_account(self):
        account = AccountState(login=1, balance=10000.0, equity=10000.0)
        state.set_account(account)
        return account

    def sync_market(self, symbol):
        c = self.candles[min(max(self.i, 0), len(self.candles) - 1)]
        state.upsert_market(MarketState(symbol=symbol, bid=c.close,
                                        ask=c.close + 0.05, spread=0.05,
                                        last_price=c.close,
                                        last_tick_time=c.time))

    def fetch_candles(self, symbol, timeframe, count):
        self.i = min(self.i + 1, len(self.candles))
        return list(self.candles[:self.i])

    def place_position(self, *a, **k):
        self.placed += 1
        return None


def _paper_trend_series():
    """Deterministic rising BOS chain; constant enough to fill the paper desk."""
    candles = []
    price = 2300.0
    t = 300000.0
    for cyc in range(10):
        for i in range(18):
            o = price
            c = o + 8.0
            candles.append(contracts.Candle(
                symbol="XAUUSD", timeframe="M15", time=t, open=o,
                high=c + 2.0, low=o - 3.0, close=c,
                volume=100.0, tick_volume=50.0))
            t += 900.0
            price = c
        for i in range(3):  # sharp pullback retest
            o = price
            c = o - 10.0
            candles.append(contracts.Candle(
                symbol="XAUUSD", timeframe="M15", time=t, open=o,
                high=o + 1.0, low=c - 1.0, close=c,
                volume=80.0, tick_volume=40.0))
            t += 900.0
            price = c
    return candles


class _RaisingCloudFeed:
    """Stand-in for CloudFeed: always fails so the plane falls back to MT5.

    The live cloud feed serves real bars whenever the bridge env is set
    (TRADERAIG_LIVE_STATE_TOKEN + TRADERAIG_LIVE_STATE_CLOUD_URL), which
    would replace the tests' synthetic adapter series. Neutralizing it
    here keeps these tests hermetic; the feed itself is covered by
    tests/test_operations/test_cloud_feed.py.
    """

    def __call__(self, *args, **kwargs):
        raise RuntimeError("cloud feed disabled for this test")


def test_live_engine_paper_watch_fills_desk_without_orders(monkeypatch):
    from operations.live_engine import LiveEngine
    from core.market_plane import MarketPlane
    from learning.experience import ledger

    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)
    adapter = PaperFeedAdapter(_paper_trend_series())
    # The plane caches on a real clock, so a 180-cycle simulation gets its own
    # plane with the pull floor removed: each cycle is a fresh terminal read.
    plane = MarketPlane(min_pull_interval=0.0)
    monkeypatch.setattr("operations.live_engine.CloudFeed", _RaisingCloudFeed)
    engine = LiveEngine(symbols=["XAUUSD"], timeframe="M15", adapter=adapter,
                        learn_every=2, paper=True, htf_timeframe=None,
                        poll_seconds=0.0, plane=plane)

    for _ in range(180):
        engine.cycle()

    status = engine.status()
    assert status["paper"] is True
    assert len(status["errors"]) == 0
    stats = status["paper_stats"]["XAUUSD"]
    assert stats["trades"] >= 1
    assert adapter.placed == 0  # broker was never touched

    paper_recs = [r for r in ledger.all() if r.record_id.startswith("paper:")]
    assert len(paper_recs) >= stats["trades"]
    assert all(r.metadata.get("filled") is True for r in paper_recs)


def test_live_engine_live_mode_is_not_paper():
    from operations.live_engine import LiveEngine
    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles.return_value = [
        contracts.Candle(symbol="XAUUSD", timeframe="M15",
                         time=1000.0 + i * 900, open=4300.0 + i,
                         high=4301.0 + i, low=4299.0 + i, close=4300.5 + i,
                         volume=100.0, tick_volume=10)
        for i in range(80)
    ]
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter)
    assert engine.status()["paper"] is False
    assert "paper_stats" not in engine.status()


def test_live_engine_cycle_reads_market_through_the_canonical_plane(monkeypatch):
    """One cycle = one shared plane read per symbol, with provenance.

    Before the plane, the engine called `fetch_candles` directly while the
    quote came from a separate `sync_market`, so nothing tied the two to one
    source or version.
    """
    from core.market_plane import MarketPlane, current_bar_start
    from operations.live_engine import LiveEngine

    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles = MagicMock(
        return_value=[contracts.Candle(
            symbol="XAUUSD", timeframe="M15",
            time=current_bar_start("M15") - 900.0 * i, open=4300.0 + i,
            high=4301.0 + i, low=4299.0 + i, close=4300.5 + i,
            volume=100.0, tick_volume=10) for i in range(80)])
    plane = MarketPlane(min_pull_interval=0.0)
    monkeypatch.setattr("operations.live_engine.CloudFeed", _RaisingCloudFeed)
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter, htf_timeframe=None,
                        use_school_board=False, plane=plane, poll_seconds=0.0)

    assert plane.feeds() == ["cex", "cloud", "mt5", "twelvedata"], \
        "the engine wires all four feeds into the plane"
    assert engine.cycle() == 1
    assert adapter.fetch_candles.call_count == 1, "one shared read, not one per consumer"

    win = plane.window("XAUUSD", "M15")
    assert win is not None and win.source == "mt5" and len(win.bars) == 80
    read = plane.read("XAUUSD", "M15", count=10, allow_pull=False)
    assert read.provenance["source"] == "mt5"
    assert read.provenance["version"] == win.version
    assert len(read.candles) == 10


def test_live_engine_cycle_does_not_pull_when_there_is_no_terminal(monkeypatch):
    """A dead terminal must degrade to an honest gap, not an exception."""
    from core.market_plane import MarketPlane
    from operations.live_engine import LiveEngine

    adapter = FakeAdapter(FakePos())
    adapter.fetch_candles = MagicMock(side_effect=RuntimeError("no terminal"))
    plane = MarketPlane(min_pull_interval=0.0)
    monkeypatch.setattr("operations.live_engine.CloudFeed", _RaisingCloudFeed)
    engine = LiveEngine(symbols=["XAUUSD"], adapter=adapter, htf_timeframe=None,
                        use_school_board=False, plane=plane, poll_seconds=0.0)

    assert engine.cycle() == 1          # the cycle completed
    win = plane.window("XAUUSD", "M15")
    assert win is not None and not win.bars
    assert any("no terminal" in err for err in win.errors)
    snap = plane.snapshot()
    assert snap["summary"]["live"] is False

# -- One-position guard on paper (The5ers gate 3, rehearsal) --------------
# The paper desk resolves the account's policy through the same resolver
# the live engine uses, so a one_position_only account is governed on
# paper exactly as it is live. The shared canonical state already carries
# paper fills (PaperExecutor records them via state.add_position) and the
# paper cycle syncs the account (login != 0), so the guard's fail-closed
# "never synced" branch does not fire spuriously here.

_ONE_POSITION_ONLY = RiskPolicy(one_position_only=True)


def _paper_engine_with_policy(*, policy, account_id="the5ers-rehearsal",
                              seed_open=0):
    """A paper LiveEngine resolving `policy` for `account_id`.

    `seed_open` pre-opens that many positions in the shared state (the
    same fixture shape the governor-level guard tests use): they are real
    open positions as far as the guard is concerned, and the paper desk
    never touches them (they hold no paper ticket), so they stay open
    for the whole run.
    """
    from core.market_plane import MarketPlane
    from learning.experience import ExperienceLedger
    from operations.live_engine import LiveEngine
    from schools.board import SchoolBoard

    for i in range(seed_open):
        state.add_position(PositionState(
            position_id=f"seeded-{i}", symbol="XAUUSD",
            direction=contracts.TradeDirection.LONG, volume=0.01,
            entry_price=2300.0, current_price=2300.0))
    adapter = PaperFeedAdapter(_paper_trend_series())
    plane = MarketPlane(min_pull_interval=0.0)
    # Fresh learning state: the global school board / ledger carry what
    # earlier tests learned (a full paper run teaches the board), and a
    # second paper run in the same process then produces no candidates
    # at all. Fresh instances keep each test a fresh process.
    #
    # The learned *statistical* state lives outside the board, in the
    # global quant governor: learn_from_ledger feeds every paper fill
    # into its per-pattern PnL stats, and its gate then rejects the
    # same patterns (negative expectancy / suspension) on the next run.
    # Reset those stats -- and each school's learned policy, which the
    # governor's refresh writes -- to fresh-construction state, so each
    # test starts where a fresh process starts. Pre-existing isolation
    # gap: no test ever ran two full paper cycles in one process before.
    from schools.base import SchoolPolicy
    from schools.quant import quant_governor
    from schools.registry import schools as _registry_schools

    quant_governor._patterns.clear()
    for _school in _registry_schools:
        _school.policy = SchoolPolicy(_school.school_id, _school.tier)
    return LiveEngine(symbols=["XAUUSD"], timeframe="M15", adapter=adapter,
                      account_id=account_id, learn_every=2, paper=True,
                      htf_timeframe=None, poll_seconds=0.0, plane=plane,
                      school_board_ref=SchoolBoard(timeframe="M15"),
                      ledger_ref=ExperienceLedger(),
                      risk_policy_resolver=lambda aid: policy)


def _one_position_vetoes():
    return [v for v in state.risk.vetoes
            if "one open position already held" in str(v.get("reason", ""))]


def test_paper_engine_refuses_second_position_while_one_is_open():
    """(a) Paper refuses a new position while one is open (flag on).

    The deterministic trend series produces an approved candidate late in
    the run; with a position already open the guard must veto it, so the
    paper desk never fills a second position.
    """
    engine = _paper_engine_with_policy(policy=_ONE_POSITION_ONLY, seed_open=1)
    for _ in range(180):
        engine.cycle()

    status = engine.status()
    assert status["paper"] is True
    assert len(status["errors"]) == 0
    assert status["paper_stats"]["XAUUSD"]["trades"] == 0
    assert not engine._paper_desks["XAUUSD"].trades
    assert _one_position_vetoes(), (
        "expected a one-position veto while a position was open")
    assert len(state.open_positions()) == 1  # the seeded one, still open


def test_paper_engine_allows_first_position_when_flat_under_one_position_guard():
    """(b) Paper allows the first position when flat (flag on).

    The guard must not block a flat account: the same series that fills
    the unguarded paper desk still fills under a one_position_only
    policy, and the broker is never touched.
    """
    from learning.experience import ledger

    engine = _paper_engine_with_policy(policy=_ONE_POSITION_ONLY)
    for _ in range(180):
        engine.cycle()

    status = engine.status()
    assert status["paper"] is True
    assert len(status["errors"]) == 0
    stats = status["paper_stats"]["XAUUSD"]
    assert stats["trades"] >= 1
    assert engine._adapter.placed == 0  # broker was never touched

    # PaperExecutor records closed fills into the module-global ledger,
    # not the engine's ledger_ref, so read them there (as the existing
    # fill test does). Record ids are unique per fill, so earlier runs'
    # records only add to the count.
    paper_recs = [r for r in ledger.all() if r.record_id.startswith("paper:")]
    assert len(paper_recs) >= stats["trades"]
    assert all(r.metadata.get("filled") is True for r in paper_recs)


def test_paper_engine_fills_with_an_open_position_when_guard_is_off():
    """Control for (a): with the flag off, the same seeded open position
    does not stop the paper desk from filling -- the refusal above is
    the guard, not the seeded position breaking the pipeline.
    """
    engine = _paper_engine_with_policy(policy=RiskPolicy(), seed_open=1)
    max_open = 1
    for _ in range(180):
        engine.cycle()
        max_open = max(max_open, len(state.open_positions()))

    status = engine.status()
    assert status["paper"] is True
    assert len(status["errors"]) == 0
    # A fill that is still open at cycle 180 is not a closed trade, so
    # count fills as closed + currently-open desk trades -- and the
    # high-water mark proves a second position opened alongside the
    # seeded one.
    desk = engine._paper_desks["XAUUSD"]
    assert status["paper_stats"]["XAUUSD"]["trades"] + len(desk.trades) >= 1
    assert max_open == 2
    assert not _one_position_vetoes()
