"""Tests for the live MT5 adapter (mocked terminal; no real connection)."""

from types import SimpleNamespace

import pytest

import execution.mt5_adapter as adapter_mod
from core.contracts import TradeDirection
from core.market_plane import MarketPlane, market_plane
from core.state import CanonicalState, PositionState, state
from decision.thesis import TradeCandidate
from execution.mt5_adapter import MT5Adapter
from learning.experience import ErrorType, ledger
from risk.governor import RiskDecisionKind


@pytest.fixture(autouse=True)
def _reset_canonical_state():
    """Hermetic tests: never bleed canonical positions/orders/ledger into
    other files via the module-global singleton `state`."""
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)
    yield
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)


def _no_creds(monkeypatch):
    monkeypatch.setattr(adapter_mod, "settings", SimpleNamespace(mt5=SimpleNamespace(
        login=0, password="", server="", terminal_path="")))


def _live_creds(monkeypatch):
    monkeypatch.setattr(adapter_mod, "settings", SimpleNamespace(mt5=SimpleNamespace(
        login=123456, password="secret", server="Broker-Demo",
        terminal_path="D:\\One\\mt5-portable\\terminal64.exe")))


def _authorize_live_orders(monkeypatch, fake):
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo", trade_mode=0, company="FakeBroker")
    monkeypatch.setattr(
        "accounts.live_authorization.account_live_authorizations.session_status",
        lambda identity: {"authorized": True, "reason": "", "account_id": "test"},
    )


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
    # Default live identity matches _live_creds: every sync path now
    # re-verifies it per cycle, so a fake with no account_info would
    # (correctly) quarantine. Tests override this to stage a foreign
    # or unreadable session.
    mt5.account_info = lambda: SimpleNamespace(
        login=123456, company="FakeBroker", balance=10000.0,
        equity=10000.0, margin=0.0, margin_free=10000.0, leverage=100,
        currency="USD", server="Broker-Demo", trade_mode=0)
    return mt5


def _candidate(**kwargs) -> TradeCandidate:
    base = {
        "candidate_id": "cand-1",
        "thesis_id": "thesis-1",
        "symbol": "XAUUSD",
        "direction": TradeDirection.LONG,
        "entry": 2000.0,
        "stop_loss": 1990.0,
        "take_profit": 2020.0,
        "size": 0.10,
        "risk_reward": 2.0,
        "confidence": 0.7,
    }
    base.update(kwargs)
    return TradeCandidate(**base)

def _publish_market():
    """Mirror the fake terminal's tick into canonical state.

    The adapter's local gate re-checks every candidate, and the
    feed-health precondition (build step 2) refuses a decision with no
    market data at all -- so a `place_position` test must publish the
    market the fake terminal would have synced, not just the account.
    The quote mirrors the fake tick (bid 1999.9 / ask 2000.1) and is
    stamped fresh, so the gate's live-only sub-checks pass.
    """
    import time

    from core.state import MarketState
    state.upsert_market(MarketState(
        symbol="XAUUSD", bid=1999.9, ask=2000.1, spread=0.2,
        last_price=2000.0, last_tick_time=1000,
        tick_size=0.01, tick_value=1.0, published_at=time.time(),
        volume_min=0.01, volume_step=0.01, volume_max=100.0))




@pytest.fixture
def adapter():
    return MT5Adapter()


def test_observer_mode_without_credentials(monkeypatch, adapter):
    """Without credentials and with no live terminal the adapter must
    degrade gracefully into read-only observer mode."""
    _no_creds(monkeypatch)
    monkeypatch.setattr(adapter, "_terminal_running", lambda: False)
    assert adapter.available is False
    assert adapter.connect() is False
    assert adapter.place_position(_candidate(), RiskDecisionKind.APPROVED) is None
    assert adapter.start_watcher() is False
    st = adapter.status()
    assert st["available"] is False
    assert "LOCKED" in st["last_error"]


def test_session_attach_without_credentials(monkeypatch, adapter):
    """A running portable terminal can be adopted without a password."""
    _no_creds(monkeypatch)
    adapter_mod.settings.mt5.terminal_path = "D:\\One\\mt5-portable\\terminal64.exe"
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(adapter, "_terminal_running", lambda: True)
    fake.account_info = lambda: SimpleNamespace(
        login=1363114, company="FakeBroker", balance=100000.0, equity=100000.0,
        margin=0.0, margin_free=100000.0, leverage=1, currency="USD",
        server="FTTrading-Server")

    assert adapter.connect() is True
    assert adapter.attach_mode is True
    acc = adapter.sync_account()
    assert acc is not None
    assert state.get_account().login == 1363114


def test_credential_connect_uses_configured_terminal_path(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    calls = []
    fake.initialize = lambda **kwargs: calls.append(kwargs) or True
    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo")
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    # No running terminal: credentials are the only method, so the
    # session-first order cannot pre-empt this path.
    monkeypatch.setattr(adapter, "_terminal_running", lambda: False)

    assert adapter.connect() is True
    assert adapter.attach_mode is False
    assert calls == [{
        "login": 123456,
        "password": "secret",
        "server": "Broker-Demo",
        "path": "D:\\One\\mt5-portable\\terminal64.exe",
    }]


def test_account_sync_mirrors_into_canonical_state(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.account_info = lambda: SimpleNamespace(
        login=123456, company="FakeBroker", balance=10000.0, equity=10100.0,
        margin=500.0, margin_free=9600.0, leverage=100, currency="USD",
        server="Broker-Demo")
    adapter._initialized = True

    acc = adapter.sync_account()
    assert acc is not None
    s = state.get_account()
    assert s.login == 123456
    assert s.balance == 10000.0
    assert s.equity == 10100.0
    assert s.leverage == 100
    assert s.currency == "USD"
    assert s.broker == "FakeBroker"


def test_fetch_candles_maps_real_rates(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.copy_rates_from_pos = lambda sym, tf, pos, count: [
        {"time": 1000 + i, "open": 2000.0, "high": 2000.5, "low": 1999.5,
         "close": 2000.2, "tick_volume": 10, "real_volume": 0}
        for i in range(5)
    ]

    monkeypatch.setattr(adapter, "_server_utc_offset_seconds",
                        lambda: 3600.0)
    candles = adapter.fetch_candles("XAUUSD")
    assert len(candles) == 5
    assert candles[0].symbol == "XAUUSD"
    assert candles[0].timeframe == "M15"
    assert candles[-1].close == 2000.2
    # Raw venue server epoch, labelled, NOT converted.
    assert candles[0].time == 1000
    assert candles[0].clock_source == "venue_server_raw"
    assert candles[0].server_utc_offset_seconds == 3600.0


def test_fetch_candles_uses_historical_start_position(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    seen = {}

    def copy_rates(sym, tf, pos, count):
        seen["pos"] = pos
        seen["count"] = count
        return [{"time": 1000, "open": 1.0, "high": 2.0, "low": 0.5,
                 "close": 1.5, "tick_volume": 1, "real_volume": 0}]

    fake.copy_rates_from_pos = copy_rates
    candles = adapter.fetch_candles("XAUUSD", "M1", count=25, start_pos=400)

    assert len(candles) == 1
    assert seen == {"pos": 400, "count": 25}


def test_fetch_candles_rejects_negative_start_position(adapter):
    with pytest.raises(ValueError, match="start_pos must be non-negative"):
        adapter.fetch_candles("XAUUSD", start_pos=-1)


def test_fetch_candles_normalizes_venue_timeframe_spelling(monkeypatch, adapter):
    """A window can never mix MT5 constants with venue interval strings."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    seen = {}

    def copy_rates(sym, tf, pos, count):
        seen["tf"] = tf
        return [{"time": 1000, "open": 1.0, "high": 2.0, "low": 0.5,
                 "close": 1.5, "tick_volume": 1, "real_volume": 0}]

    fake.copy_rates_from_pos = copy_rates
    candles = adapter.fetch_candles("BTC-USDT", "1h")
    assert candles[0].timeframe == "H1"
    assert candles[0].symbol == "BTCUSDT"
    assert seen["tf"] == fake.TIMEFRAME_H1


def test_missing_symbol_on_a_connected_terminal_is_not_a_connection_fault(
        monkeypatch, adapter):
    """The CEX paper loop asks this FX/metals terminal for BTCUSDT every cycle.

    `last_error` is what the operator reads as connection health, so "this book
    does not carry crypto" must not be written there -- it was, once per pass,
    and it buried the real `Call failed` lines it sat beside.
    """
    import logging

    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.copy_rates_from_pos = lambda sym, tf, pos, count: None
    fake.symbol_info = lambda sym: None  # unknown to this terminal
    fake.last_error = lambda: (-1, "Terminal: Call failed")

    lines = []

    class _Capture(logging.Handler):
        def emit(self, record):
            lines.append((record.levelno, record.getMessage()))

    handler = _Capture()
    adapter_logger = adapter_mod.log._logger
    adapter_logger.addHandler(handler)
    try:
        assert adapter.fetch_candles("BTCUSDT") == []
        assert adapter.fetch_candles("BTCUSDT") == []
    finally:
        adapter_logger.removeHandler(handler)

    assert adapter.status()["last_error"] == ""
    said = [m for lvl, m in lines if "BTCUSDT" in m]
    assert len(said) == 1, "the fact belongs in the log once, not once per pass"
    assert all(lvl < logging.WARNING for lvl, _ in lines)


def test_a_dropped_terminal_still_reports_the_candle_failure(
        monkeypatch, adapter):
    """`symbol_info() is None` is also what a disconnected terminal answers for
    every symbol, so absence alone must not be read as "the venue does not
    carry it"."""
    import logging

    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.copy_rates_from_pos = lambda sym, tf, pos, count: None
    fake.symbol_info = lambda sym: None
    fake.terminal_info = lambda: SimpleNamespace(name="fake",
                                                 trade_allowed=True,
                                                 connected=False)
    fake.last_error = lambda: (-1, "Terminal: Call failed")

    lines = []

    class _Capture(logging.Handler):
        def emit(self, record):
            lines.append((record.levelno, record.getMessage()))

    handler = _Capture()
    adapter_logger = adapter_mod.log._logger
    adapter_logger.addHandler(handler)
    try:
        assert adapter.fetch_candles("XAUUSD") == []
    finally:
        adapter_logger.removeHandler(handler)

    assert "Call failed" in adapter.status()["last_error"]
    assert any(lvl == logging.WARNING and "copy_rates failed" in m
               for lvl, m in lines)


def test_sync_market_publishes_the_quote_into_the_plane(monkeypatch, adapter):
    """MT5 is the plane's quote producer; state and the plane share one object."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(
        bid=2000.0, ask=2000.5, last=2000.2, time=1700)
    fake.symbol_info = lambda sym: SimpleNamespace(
        trade_tick_size=0.01, trade_tick_value=1.0, trade_contract_size=100.0,
        volume_min=0.01, volume_step=0.01, volume_max=10.0, trade_mode=4)
    adapter._initialized = True

    mk = adapter.sync_market("XAUUSD")
    assert mk is not None
    assert market_plane.quote("XAUUSD") is mk
    assert state.get_market("XAUUSD") is mk
    read = market_plane.quote_read("XAUUSD")
    assert read.quote_source == "mt5"
    assert read.derived_quote is False
    assert read.freshness in ("fresh", "stale")
    state.market.pop("XAUUSD", None)


def test_register_market_feed_makes_the_terminal_pullable(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.copy_rates_from_pos = lambda sym, tf, pos, count: [
        {"time": 1700000000 + 900 * i, "open": 1.0, "high": 2.0, "low": 0.5,
         "close": 1.5, "tick_volume": 1, "real_volume": 0} for i in range(3)]

    plane = MarketPlane()
    original = market_plane
    try:
        # point the adapter's publish/registration at the isolated plane
        monkeypatch.setattr(adapter_mod, "market_plane", plane)
        adapter.register_market_feed()
        assert plane.feeds() == ["mt5"]
        r = plane.read("XAUUSD", "M15", count=3)
        assert r.source == "mt5" and len(r.candles) == 3
    finally:
        monkeypatch.setattr(adapter_mod, "market_plane", original)
        plane.reset()


def test_positions_sync_and_reconcile(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    calls = {"n": 0}

    def positions_get():
        calls["n"] += 1
        if calls["n"] == 1:
            return [SimpleNamespace(
                ticket=9001, symbol="XAUUSD", type=0, volume=0.1,
                price_open=2000.0, price_current=2005.0, sl=1990.0, tp=2020.0,
                time=1000, profit=50.0, swap=-1.2)]
        return []

    fake.positions_get = positions_get

    adapter.sync_positions()
    assert state.get_position("9001") is not None
    assert len(state.open_positions()) == 1

    adapter.sync_positions()
    assert len(state.open_positions()) == 0
    closed = state.get_position("9001")
    assert closed is not None
    assert closed.unrealized_pnl == 0.0


def test_sync_does_not_close_paper_positions_as_mt5(monkeypatch, adapter):
    """Paper/simulated positions never exist at the venue: a sync with an
    empty remote must not close them and must not re-persist them as mt5
    (Dec 9: paper fills for 1556265 were closed by this loop and stored
    as venue mt5 with no ticket, -$52.55 of fake PnL)."""
    import uuid

    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.positions_get = lambda: []
    paper = PositionState(
        position_id=str(uuid.uuid4()), symbol="BTCUSD",
        direction=TradeDirection.LONG, volume=0.12,
        entry_price=50000.0, current_price=50000.0, venue="paper")
    state.add_position(paper)
    persisted = []
    monkeypatch.setattr(
        "execution.trade_persistence.persist_position",
        lambda pos, account_id="", venue="mt5": persisted.append(
            (pos.position_id, venue)) or True)
    adapter.sync_positions()
    still_open = state.get_position(paper.position_id)
    assert still_open is not None
    assert still_open.status.value == "open"
    assert all(pid != paper.position_id for pid, _ in persisted)


def test_positions_sync_converts_server_open_time_to_utc(
        monkeypatch, adapter):
    """Broker timestamps are server-local (UTC+1 here); canonical
    open_time is a UTC epoch, or the time-stop fires an hour late."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=9003, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.0, price_current=2005.0, sl=1990.0, tp=2020.0,
        time=4600, profit=50.0, swap=-1.2)]
    monkeypatch.setattr(adapter, "_server_utc_offset_seconds",
                        lambda: 3600.0)
    adapter.sync_positions()
    pos = state.get_position("9003")
    assert pos.open_time == 1000.0
    assert pos.venue_open_time_raw == 4600.0
    assert pos.opened_at_clock_source == "venue_server_converted_utc"
    assert pos.server_utc_offset_seconds == 3600.0
    assert pos.offset_source == "measured_tick"


def test_positions_sync_keeps_open_time_when_offset_unmeasurable(
        monkeypatch, adapter):
    """Unmeasurable offset: numeric value unchanged, but named.

    The monkeypatched numeric method returning 0.0 is treated as a
    measured zero (test-double seam); the real unmeasurable path is
    covered by test_offset_measurement_names_unmeasurable below."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=9004, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.0, price_current=2005.0, sl=1990.0, tp=2020.0,
        time=4600, profit=50.0, swap=-1.2)]
    monkeypatch.setattr(adapter, "_server_utc_offset_seconds",
                        lambda: 0.0)
    adapter.sync_positions()
    assert state.get_position("9004").open_time == 4600.0


def test_deal_record_and_persistence_convert_server_time_to_utc(monkeypatch):
    """Deal `time` is server-local (UTC+1 here); the experience record
    and the durable deal row must both carry the UTC epoch, or every
    consumer (telemetry first-fill latency, UTC day windows, round-trip
    times) reads the fill an hour late."""
    adapter = MT5Adapter()
    adapter._account_scope_id = "account-worker"
    monkeypatch.setattr(adapter, "_server_utc_offset_seconds",
                        lambda: 3600.0)
    seen = []
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: seen.append(rec) or True,
                        raising=False)
    persisted = []
    monkeypatch.setattr(
        "execution.trade_persistence.persist_mt5_deal",
        lambda deal, account_id="", strategy_id="",
        server_utc_offset_seconds=None, offset_source="": persisted.append(
            (deal.ticket, account_id, server_utc_offset_seconds))
        or True)
    deal = SimpleNamespace(
        deal=91, ticket=91, time=4600, symbol="BTCUSD", volume=0.1,
        price=60000.0, type=0, entry=0, profit=0.0, commission=0.0,
        swap=0.0, magic=0, comment="", position=99)
    deal.reason = 4
    adapter._deal_to_record(deal)
    assert seen[-1].timestamp == 1000.0
    assert persisted == [(91, "account-worker", 3600.0)]
    meta = seen[-1].metadata
    assert meta["close_reason"] == "sl"
    assert meta["close_reason_raw"] == 4
    assert meta["venue_time_raw"] == 4600.0
    assert meta["executed_at_clock_source"] == \
        "venue_server_converted_utc"
    assert meta["server_utc_offset_seconds"] == 3600.0
    assert meta["offset_source"] == "measured_tick"


def test_order_record_converts_server_time_to_utc(monkeypatch):
    """The filled-orders fallback carries the same server-local clock;
    a missing time stays 0 (unknown), never a negative epoch."""
    adapter = MT5Adapter()
    monkeypatch.setattr(adapter, "_server_utc_offset_seconds",
                        lambda: 3600.0)
    seen = []
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: seen.append(rec) or True,
                        raising=False)
    order = SimpleNamespace(
        ticket=92, type=0, symbol="BTCUSD", volume=0.1,
        price_open=60000.0, magic=0, comment="",
        time_setup=4000, time_done=4600)
    adapter._order_to_record(order)
    assert seen[-1].timestamp == 1000.0
    order.time_done = 0
    order.time_setup = 0
    adapter._order_to_record(order)
    assert seen[-1].timestamp == 0


def test_positions_sync_preserves_canonical_rows_when_terminal_read_fails(
        monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=9002, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.0, price_current=2005.0, sl=1990.0, tp=2020.0,
        time=1000, profit=50.0, swap=-1.2)]
    adapter.sync_positions()

    fake.positions_get = lambda: None
    fake.last_error = lambda: (1, "connection lost")
    with pytest.raises(RuntimeError, match="positions_get failed.*connection lost"):
        adapter.sync_positions()

    assert len(state.open_positions()) == 1
    assert state.get_position("9002") is not None


def test_history_feeds_experience_ledger(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.history_deals_get = lambda f, t: [
        SimpleNamespace(deal=11, time=1000, symbol="XAUUSD", volume=0.1,
                        price=2000.0, type=0, entry=0, profit=60.0,
                        commission=-1.0, swap=-0.5),
        SimpleNamespace(deal=12, time=1001, symbol="XAUUSD", volume=0.1,
                        price=2010.0, type=1, entry=1, profit=-40.0,
                        commission=-1.0, swap=-0.5),
    ]

    before = len(ledger.all())
    adapter.sync_history(days=7)
    after = len(ledger.all())
    assert after - before >= 2

    win = [r for r in ledger.all() if r.record_id == "mt5:11"][-1]
    loss = [r for r in ledger.all() if r.record_id == "mt5:12"][-1]
    assert win.error_classification is None
    assert loss.error_classification == ErrorType.EXPECTED_LOSS
    assert win.actual_result["source"] == "mt5"


def test_replaying_the_same_history_window_adds_nothing(monkeypatch, adapter):
    """The watcher re-reads the same deals every few seconds; a replay must not
    append a second copy to the ledger, nor keep the experience counter
    climbing with no new trades."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.history_deals_get = lambda f, t: [
        SimpleNamespace(deal=9901, time=1000, symbol="XAUUSD", volume=0.1,
                        price=2000.0, type=0, entry=0, profit=0.0,
                        commission=0.0, swap=0.0),
        SimpleNamespace(deal=9902, time=1001, symbol="XAUUSD", volume=0.1,
                        price=2010.0, type=1, entry=1, profit=5.0,
                        commission=0.0, swap=0.0),
    ]

    adapter.sync_history(days=7)
    first_count = len(ledger.all())
    first_experienced = adapter._sync_stats["experienced"]

    adapter.sync_history(days=7)
    assert len(ledger.all()) == first_count
    assert adapter._sync_stats["experienced"] == first_experienced
    assert len([r for r in ledger.all() if r.record_id == "mt5:9902"]) == 1


def test_sync_history_hydrates_the_ledger_before_replaying(monkeypatch, adapter):
    """A restart replays the persisted window, so the ledger has to know those
    ids before the deals arrive -- otherwise the replay counts as new
    experience again and re-teaches lessons that were already learned."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.history_deals_get = lambda f, t: []

    calls = []
    monkeypatch.setattr(
        ledger, "load_from_db", lambda *a, **k: calls.append((a, k)) or 0)

    adapter.sync_history(days=7)

    assert calls, "sync_history must hydrate the ledger before replaying deals"


def test_record_execution_stamps_strategy_id(monkeypatch):
    """E1 (appendix B): exec: attempts carry strategy provenance."""
    adapter = MT5Adapter()
    seen = []
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: seen.append(rec), raising=False)
    c = _candidate()
    c.strategy_id = "s:prod"
    adapter._record_execution(c, None, SimpleNamespace(order=123))
    assert seen
    assert seen[-1].metadata["strategy_id"] == "s:prod"


def test_deal_to_record_stamps_strategy_from_position_map(monkeypatch):
    """E1 (appendix B): history deals replay the ticket->strategy bridge."""
    adapter = MT5Adapter()
    adapter._strategy_by_position[99] = "s:prod"
    seen = []
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: seen.append(rec), raising=False)
    deal = SimpleNamespace(
        deal=77, ticket=77, time=1500, symbol="XAUUSD", volume=0.1,
        price=4000.0, type=1, entry=1, profit=20.0, commission=0.0, swap=0.0,
        magic=123456, comment="TraderAIG:xyz", position=99,
    )
    adapter._deal_to_record(deal)
    assert seen
    assert seen[-1].metadata["strategy_id"] == "s:prod"


def test_deal_records_carry_the_attached_account(monkeypatch):
    """The truth plane can only call a fill "real" if it names the account."""
    adapter = MT5Adapter()
    adapter._account_ref = "TEST-ACCT-777"
    seen = []
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: seen.append(rec), raising=False)
    deal = SimpleNamespace(
        deal=78, ticket=78, time=1500, symbol="XAUUSD", volume=0.1,
        price=4000.0, type=1, entry=1, profit=20.0, commission=0.0, swap=0.0,
        magic=123456, comment="TraderAIG:xyz", position=99,
    )
    adapter._deal_to_record(deal)
    assert seen
    assert seen[-1].metadata["account"] == "TEST-ACCT-777"


def test_worker_deal_record_id_and_metadata_are_account_scoped(monkeypatch):
    seen = []
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: seen.append(rec), raising=False)
    deal = SimpleNamespace(
        deal=79, ticket=79, time=1500, symbol="XAUUSD", volume=0.1,
        price=4000.0, type=1, entry=1, profit=20.0, commission=0.0, swap=0.0,
        magic=123456, comment="TraderAIG:xyz", position=99,
    )
    adapter_a = MT5Adapter()
    adapter_a._account_scope_id = "account-a"
    adapter_b = MT5Adapter()
    adapter_b._account_scope_id = "account-b"

    adapter_a._deal_to_record(deal)
    adapter_b._deal_to_record(deal)

    assert seen[0].record_id == "mt5:account-a:79"
    assert seen[1].record_id == "mt5:account-b:79"
    assert seen[0].metadata["account_id"] == "account-a"
    assert seen[1].metadata["account_id"] == "account-b"


def test_sync_preserves_partial_realized_and_keeps_swap_separate(monkeypatch, adapter):
    """E4 (appendix B): a broker sync must NOT mislabel swap as realized PnL
    nor wipe the realized accumulation from our own partial closes."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=9002, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.0, price_current=2005.0, sl=1990.0, tp=2020.0,
        time=1000, profit=50.0, swap=-1.2)]

    # a partial close already booked +0.3 realized on ticket 9002
    state.add_position(PositionState(
        position_id="9002", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=0.1, entry_price=2000.0, current_price=2005.0))
    state.settle_realized("9002", 0.3)

    adapter.sync_positions()

    synced = state.get_position("9002")
    assert synced.realized_pnl == pytest.approx(0.3)   # preserved, not p.swap
    assert synced.swap == pytest.approx(-1.2)          # financing cost, separate
    assert state.risk.daily_pnl == pytest.approx(0.3)  # partial stays booked


def test_close_partial_books_daily_pnl_from_the_partial(monkeypatch, adapter):
    """E4 (appendix B): a successful partial close reaches the daily-loss
    guard immediately instead of waiting (and being wiped by) the final close."""
    _live_creds(monkeypatch)
    adapter._initialized = True  # `connected` is a derived property
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _authorize_live_orders(monkeypatch, fake)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(bid=2010.0, ask=2010.2)
    dispatched = []
    fake.order_send = lambda req: dispatched.append(req) or SimpleNamespace(
        retcode=10009, comment="done")

    state.add_position(PositionState(
        position_id="9003", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=0.2, entry_price=2000.0, current_price=2008.0))

    assert adapter.close_partial("9003", 0.1) is True

    pos = state.get_position("9003")
    assert pos.volume == pytest.approx(0.1)
    assert pos.realized_pnl == pytest.approx(1.0)   # (2010-2000)*0.1
    assert state.risk.daily_pnl == pytest.approx(1.0)  # guard sees the partial
    assert state.get_position("9003").status.value == "open"
    assert dispatched  # the deal actually reached the (fake) broker


def test_history_position_keyed_fallback(monkeypatch, adapter):
    """When the time-window query comes back empty (server-local zone gap or
    terminal cache warming), closed position ids fall back to a direct
    position-keyed deal pull so the round-trip still reaches the ledger."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)

    def deals_get(*args, **kwargs):
        if kwargs.get("position"):
            return [
                SimpleNamespace(deal=31, time=2000, symbol="XAUUSD", volume=0.01,
                                price=4300.0, type=0, entry=0, profit=5.0,
                                commission=-0.5, swap=0.0),
                SimpleNamespace(deal=32, time=2001, symbol="XAUUSD", volume=0.01,
                                price=4310.0, type=1, entry=1, profit=-3.0,
                                commission=-0.5, swap=0.0),
            ]
        return []

    fake.history_deals_get = deals_get
    adapter._recent_closed_ids = [777]

    adapter.sync_history(days=7)

    ids = {r.record_id for r in ledger.all()}
    assert "mt5:31" in ids
    assert "mt5:32" in ids
    assert adapter._recent_closed_ids == []
    assert adapter._sync_stats["history"] == 2


def test_place_position_refuses_unapproved(monkeypatch, adapter):
    _no_creds(monkeypatch)
    assert adapter.place_position(_candidate(), RiskDecisionKind.VETOED) is None


def test_place_position_fills_when_approved_and_connected(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _authorize_live_orders(monkeypatch, fake)
    adapter._initialized = True
    fake.symbol_info = lambda sym: SimpleNamespace(name=sym)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(bid=1999.9, ask=2000.1,
                                                        last=2000.0, time=1000)

    # Fresh canonical state so the gate passes.
    from core.state import AccountState
    state.set_account(AccountState(login=123, balance=10_000.0,
                                   equity=10_000.0, leverage=100))
    state.risk.daily_pnl = 0.0
    _publish_market()

    fake.order_send = lambda req: SimpleNamespace(
        retcode=10009, order=777, price=2000.1, comment="done")
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=777, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.1, price_current=2000.1, sl=1990.0, tp=2020.0,
        time=1000, profit=0.0, swap=0.0)]

    pos = adapter.place_position(_candidate(strategy_id="xauusd:loop:v1",
                                            strategy_stage="production"),
                                  RiskDecisionKind.APPROVED)
    assert pos is not None
    assert pos.position_id == "777"
    assert state.get_position("777") is not None


def _telemetry_fill_setup(monkeypatch, adapter):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _authorize_live_orders(monkeypatch, fake)
    adapter._initialized = True
    fake.symbol_info = lambda sym: SimpleNamespace(name=sym)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(
        bid=1999.9, ask=2000.1, last=2000.0, time=1000)
    from core.state import AccountState
    state.set_account(AccountState(login=123, balance=10_000.0,
                                   equity=10_000.0, leverage=100))
    state.risk.daily_pnl = 0.0
    _publish_market()
    fake.order_send = lambda req: SimpleNamespace(
        retcode=10009, order=777, price=2000.1, comment="done")
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=777, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.1, price_current=2000.1, sl=1990.0, tp=2020.0,
        time=1000, profit=0.0, swap=0.0)]
    return fake


def test_telemetry_caller_flag_off_changes_nothing(monkeypatch, adapter):
    monkeypatch.delenv("TRADERAIG_EXECUTION_TELEMETRY", raising=False)
    _telemetry_fill_setup(monkeypatch, adapter)
    monkeypatch.setattr(
        "operations.execution_evidence_stamps.decision_stamp",
        lambda **kw: (_ for _ in ()).throw(AssertionError("called")))
    pos = adapter.place_position(
        _candidate(strategy_id="xauusd:loop:v1",
                   strategy_stage="production"),
        RiskDecisionKind.APPROVED)
    assert pos is not None and pos.position_id == "777"
    assert adapter._last_execution_stamps is None


def test_telemetry_caller_flag_on_stamps_decision_submit_ack(
        monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    _telemetry_fill_setup(monkeypatch, adapter)
    adapter._account_id_override = "acct-1"
    candidate = _candidate(strategy_id="xauusd:loop:v1",
                           strategy_stage="production")
    pos = adapter.place_position(
        candidate, RiskDecisionKind.APPROVED,
        order_id="order-truth-1")
    assert pos is not None
    bundle = adapter._last_execution_stamps
    assert bundle["order_id"] == "order-truth-1"
    assert bundle["candidate_id"] == candidate.candidate_id
    assert bundle["decision_quote"] == {
        "bid": 1999.9, "ask": 2000.1,
        "quote_time": bundle["decision_time"],
        "tick_time_raw": 1000.0, "tick_time_msc_raw": None,
        "clock_source": "venue_server_raw"}
    assert bundle["decision_clock_source"] == "host_utc"
    assert bundle["submit_time"] >= bundle["decision_time"]
    assert bundle["ack_time"] >= bundle["submit_time"]
    assert bundle["venue_order_ref"] == "777"
    assert bundle["risk_distance"] == 10.0
    assert bundle["live_effect"] == "none"


def test_telemetry_without_order_id_never_keys_on_candidate(
        monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    _telemetry_fill_setup(monkeypatch, adapter)
    adapter._account_id_override = "acct-1"
    pos = adapter.place_position(
        _candidate(strategy_id="xauusd:loop:v1",
                   strategy_stage="production"),
        RiskDecisionKind.APPROVED)
    assert pos is not None and pos.position_id == "777"
    assert adapter._last_execution_stamps is None


def test_telemetry_stamp_failure_never_blocks_fill(monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    _telemetry_fill_setup(monkeypatch, adapter)
    monkeypatch.setattr(adapter, "_scoped_account_id", lambda: "")
    pos = adapter.place_position(
        _candidate(strategy_id="xauusd:loop:v1",
                   strategy_stage="production"),
        RiskDecisionKind.APPROVED)
    assert pos is not None and pos.position_id == "777"
    assert adapter._last_execution_stamps is None


def test_telemetry_writer_flag_off_never_called(monkeypatch, adapter):
    monkeypatch.delenv("TRADERAIG_EXECUTION_TELEMETRY", raising=False)
    _telemetry_fill_setup(monkeypatch, adapter)
    monkeypatch.setattr(
        "operations.execution_telemetry_writer."
        "write_execution_telemetry_best_effort",
        lambda **kw: (_ for _ in ()).throw(AssertionError("called")))
    pos = adapter.place_position(
        _candidate(strategy_id="xauusd:loop:v1",
                   strategy_stage="production"),
        RiskDecisionKind.APPROVED, order_id="order-truth-1")
    assert pos is not None and pos.position_id == "777"
    assert adapter._pending_execution_stamps == {}


def test_telemetry_writer_failure_never_blocks_fill(monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    _telemetry_fill_setup(monkeypatch, adapter)
    adapter._account_id_override = "acct-1"
    monkeypatch.setattr(
        "operations.execution_telemetry_writer."
        "write_execution_telemetry_best_effort",
        lambda **kw: (_ for _ in ()).throw(RuntimeError("store down")))
    pos = adapter.place_position(
        _candidate(strategy_id="xauusd:loop:v1",
                   strategy_stage="production"),
        RiskDecisionKind.APPROVED, order_id="order-truth-1")
    assert pos is not None and pos.position_id == "777"
    pending = adapter._pending_execution_stamps["order-truth-1"]
    assert pending["attempts"] == 1


def test_telemetry_pending_bundle_retries_until_written(
        monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    adapter._pending_execution_stamps = {
        "order-1": {
            "stamps": {"account_id": "acct-1", "order_id": "order-1"},
            "terminal_reason": "", "attempts": 0}}
    outcomes = iter([
        {"state": "deferred", "code": "telemetry_deals_not_ingested",
         "written": False, "live_effect": "none"},
        {"state": "written", "code": "telemetry_recorded",
         "written": True, "live_effect": "none"},
    ])
    monkeypatch.setattr(
        "operations.execution_telemetry_writer."
        "write_execution_telemetry_best_effort",
        lambda **kw: next(outcomes))
    first = adapter._write_execution_telemetry("order-1")
    assert first["state"] == "deferred"
    assert "order-1" in adapter._pending_execution_stamps
    second = adapter._write_execution_telemetry()
    assert second["state"] == "written"
    assert adapter._pending_execution_stamps == {}


def test_telemetry_pending_reloads_after_restart(monkeypatch, adapter):
    """Fresh adapter (restart) resumes durable pending bundles."""
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    adapter._account_id_override = "acct-1"
    adapter._pending_execution_stamps = {}
    durable = {"order-9": {
        "stamps": {"account_id": "acct-1", "order_id": "order-9"},
        "terminal_reason": "", "attempts": 3}}
    removed = []
    monkeypatch.setattr(
        "operations.execution_telemetry_pending."
        "load_pending_bundles_best_effort",
        lambda **kw: dict(durable))
    monkeypatch.setattr(
        "operations.execution_telemetry_pending."
        "remove_pending_bundle_best_effort",
        lambda **kw: removed.append(kw) or {"removed": True})
    monkeypatch.setattr(
        "operations.execution_telemetry_writer."
        "write_execution_telemetry_best_effort",
        lambda **kw: {"state": "written",
                      "code": "telemetry_recorded",
                      "written": True, "live_effect": "none"})
    out = adapter._write_execution_telemetry()
    assert out["state"] == "written"
    assert adapter._pending_execution_stamps == {}
    assert removed and removed[0]["order_id"] == "order-9"
    assert removed[0]["account_id"] == "acct-1"


def test_telemetry_deferred_attempt_marked_durably(
        monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    adapter._account_id_override = "acct-1"
    adapter._pending_execution_stamps = {"order-1": {
        "stamps": {"account_id": "acct-1", "order_id": "order-1"},
        "terminal_reason": "", "attempts": 0}}
    marked = []
    monkeypatch.setattr(
        "operations.execution_telemetry_pending."
        "load_pending_bundles_best_effort", lambda **kw: {})
    monkeypatch.setattr(
        "operations.execution_telemetry_pending."
        "mark_pending_attempt_best_effort",
        lambda **kw: marked.append(kw) or
        {"attempts": 1, "dropped": False})
    monkeypatch.setattr(
        "operations.execution_telemetry_writer."
        "write_execution_telemetry_best_effort",
        lambda **kw: {"state": "deferred",
                      "code": "telemetry_deals_not_ingested",
                      "written": False, "live_effect": "none"})
    out = adapter._write_execution_telemetry("order-1")
    assert out["state"] == "deferred"
    assert "order-1" in adapter._pending_execution_stamps
    assert marked and marked[0]["code"] == \
        "telemetry_deals_not_ingested"


def test_the_fill_log_reports_the_booked_price_not_zero(monkeypatch, adapter):
    """`OrderSendResult.price` reads 0.0 for market sends on this build, so the
    audit line said every live trade filled at 0.0. Log the price the terminal
    actually booked on the position instead.

    The adapter's logger is configured with `propagate` off, so caplog never
    sees it: capture through a handler on the adapter's own logger.
    """
    import logging

    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _authorize_live_orders(monkeypatch, fake)
    adapter._initialized = True
    fake.symbol_info = lambda sym: SimpleNamespace(name=sym)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(bid=1999.9, ask=2000.1,
                                                        last=2000.0, time=1000)

    from core.state import AccountState
    state.set_account(AccountState(login=123, balance=10_000.0,
                                   equity=10_000.0, leverage=100))
    state.risk.daily_pnl = 0.0
    _publish_market()

    fake.order_send = lambda req: SimpleNamespace(
        retcode=10009, order=778, price=0.0, comment="done")
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=778, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.7, price_current=2001.0, sl=1990.0, tp=2020.0,
        time=1000, profit=0.0, swap=0.0)]

    records = []

    class _Capture(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = _Capture()
    adapter_logger = adapter_mod.log._logger
    adapter_logger.addHandler(handler)
    try:
        adapter.place_position(_candidate(strategy_id="xauusd:loop:v1",
                                          strategy_stage="production"),
                               RiskDecisionKind.APPROVED)
    finally:
        adapter_logger.removeHandler(handler)

    filled = [line for line in records if line.startswith("MT5 FILLED")]
    assert filled, "the fill was never logged"
    assert "@ 2000.7" in filled[0]
    assert "@ 0.0" not in filled[0]


def test_place_position_falls_back_across_filling_modes(monkeypatch, adapter):
    """Some brokers advertise one filling mode but accept another; the
    adapter must walk the chain (e.g. FOK for XAUUSD on FTTrading)."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _authorize_live_orders(monkeypatch, fake)
    adapter._initialized = True
    fake.symbol_info = lambda sym: SimpleNamespace(name=sym)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(bid=1999.9, ask=2000.1,
                                                        last=2000.0, time=1000)

    from core.state import AccountState
    state.set_account(AccountState(login=123, balance=10_000.0,
                                   equity=10_000.0, leverage=100))
    state.risk.daily_pnl = 0.0
    _publish_market()

    filled = {"done": False}
    fake.positions_get = lambda: ([SimpleNamespace(
        ticket=888, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.1, price_current=2000.1, sl=1990.0, tp=2020.0,
        time=1000, profit=0.0, swap=0.0)] if filled["done"] else [])

    def order_send(req):
        if req.get("type_filling") == fake.ORDER_FILLING_FOK:
            filled["done"] = True
            return SimpleNamespace(retcode=10009, order=888, price=2000.1,
                                   comment="done")
        return SimpleNamespace(retcode=10022, order=0, price=0.0,
                               comment="Unsupported filling mode")

    fake.order_send = order_send

    pos = adapter.place_position(_candidate(strategy_id="xauusd:loop:v1",
                                            strategy_stage="production"),
                                  RiskDecisionKind.APPROVED)
    assert pos is not None
    assert pos.position_id == "888"
    assert filled["done"] is True


# ---------------------------------------------------------------------------
# Position management: modify SL/TP and partial close on the live terminal
# ---------------------------------------------------------------------------


def _open_position(adapter, monkeypatch):
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _authorize_live_orders(monkeypatch, fake)
    fake.TRADE_ACTION_SLTP = 6
    fake.ORDER_TYPE_SELL = 1
    fake.ORDER_TYPE_BUY = 0
    return fake


def test_final_order_dispatch_refuses_without_live_account_authorization(
        monkeypatch, adapter):
    _live_creds(monkeypatch)
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    fake = _make_fake_mt5()
    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo", trade_mode=0)
    sent = []
    fake.order_send = lambda request: sent.append(request)
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(
        "accounts.live_authorization.account_live_authorizations.session_status",
        lambda identity: {
            "authorized": False,
            "reason": "explicit per-account live authorization is required",
        },
    )
    adapter._initialized = True

    result = adapter._dispatch({"action": 1})

    assert result is None
    assert sent == []


def test_modify_position_sends_sltp_and_updates_state(monkeypatch, adapter):
    fake = _open_position(adapter, monkeypatch)
    sent = {}

    def order_send(req):
        sent["req"] = req
        return SimpleNamespace(retcode=fake.TRADE_RETCODE_DONE)

    fake.order_send = order_send
    adapter._initialized = True

    from core.state import AccountState, PositionState
    state.set_account(AccountState(login=123, balance=10_000.0,
                                   equity=10_000.0, leverage=100))
    position = PositionState(
        position_id="50", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=0.1, entry_price=2000.0, current_price=2000.0,
        sl=1995.0, tp=2020.0)
    state.risk.daily_pnl = 0.0
    state.add_position(position)
    adapter.sync_positions = lambda: None

    ok = adapter.modify_position("50", new_sl=2000.0, new_tp=2020.0)
    assert ok is True
    assert sent["req"]["action"] == 6
    assert sent["req"]["sl"] == 2000.0
    assert sent["req"]["tp"] == 2020.0
    assert state.get_position("50").sl == 2000.0


def test_close_partial_reduces_volume(monkeypatch, adapter):
    fake = _open_position(adapter, monkeypatch)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(bid=2000.1, ask=2000.2)

    def order_send(req):
        return SimpleNamespace(retcode=fake.TRADE_RETCODE_DONE)

    fake.order_send = order_send
    adapter._initialized = True

    from core.state import AccountState, PositionState
    state.set_account(AccountState(login=123, balance=10_000.0,
                                   equity=10_000.0, leverage=100))
    state.risk.daily_pnl = 0.0
    state.add_position(PositionState(
        position_id="51", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=0.2, entry_price=2000.0, current_price=2000.0,
        sl=1995.0, tp=2020.0))
    adapter.sync_positions = lambda: None

    ok = adapter.close_partial("51", volume=0.1)
    assert ok is True
    assert abs(state.get_position("51").volume - 0.1) < 1e-6


def test_deal_persistence_uses_registry_identity_when_unscoped(monkeypatch):
    """The backend adapter has no injected `_account_scope_id`; its history
    replay must still write durable deals, scoped by `account_id()` -- the
    registry identity of its terminal. Without the fallback the deals and
    round_trips tables were never written outside the worker process."""
    adapter = MT5Adapter()
    adapter._account_scope_id = ""
    monkeypatch.setattr(adapter, "account_id", lambda: "account-backend")
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: True, raising=False)
    persisted = []
    monkeypatch.setattr(
        "execution.trade_persistence.persist_mt5_deal",
        lambda deal, account_id="", strategy_id="",
        server_utc_offset_seconds=None, offset_source="": persisted.append(
            (deal.ticket, account_id)) or True)
    deal = SimpleNamespace(
        deal=88, ticket=88, time=1500, symbol="BTCUSD", volume=0.1,
        price=60000.0, type=1, entry=1, profit=-1.4, commission=0.0,
        swap=0.0, magic=0, comment="", position=99)
    adapter._deal_to_record(deal)
    assert persisted == [(88, "account-backend")]


def test_deal_persistence_skipped_when_identity_unknown(monkeypatch):
    """No scope and no registry identity: still no durable write -- an
    unattributed deal must not be filed under a guessed account."""
    adapter = MT5Adapter()
    adapter._account_scope_id = ""
    monkeypatch.setattr(adapter, "account_id", lambda: "")
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: True, raising=False)
    persisted = []
    monkeypatch.setattr(
        "execution.trade_persistence.persist_mt5_deal",
        lambda deal, account_id="", strategy_id="",
        server_utc_offset_seconds=None, offset_source="": persisted.append(1)
        or True)
    deal = SimpleNamespace(
        deal=89, ticket=89, time=1500, symbol="BTCUSD", volume=0.1,
        price=60000.0, type=0, entry=0, profit=0.0, commission=0.0,
        swap=0.0, magic=0, comment="", position=99)
    adapter._deal_to_record(deal)
    assert persisted == []


def test_injected_scope_wins_over_registry_identity(monkeypatch):
    """The worker's injected scope stays authoritative where it exists."""
    adapter = MT5Adapter()
    adapter._account_scope_id = "account-worker"
    monkeypatch.setattr(adapter, "account_id", lambda: "account-backend")
    monkeypatch.setattr("learning.experience.ledger.record",
                        lambda rec: True, raising=False)
    persisted = []
    monkeypatch.setattr(
        "execution.trade_persistence.persist_mt5_deal",
        lambda deal, account_id="", strategy_id="",
        server_utc_offset_seconds=None, offset_source="": persisted.append(
            account_id) or True)
    deal = SimpleNamespace(
        deal=90, ticket=90, time=1500, symbol="BTCUSD", volume=0.1,
        price=60000.0, type=1, entry=1, profit=1.0, commission=0.0,
        swap=0.0, magic=0, comment="", position=99)
    adapter._deal_to_record(deal)
    assert persisted == ["account-worker"]


def test_sync_close_books_venue_realized_pnl(monkeypatch, adapter):
    """A position that vanishes between syncs (a stop-out) must book the
    venue's exit-deal profit, not an estimate from the last synced price
    -- the two can disagree even in sign."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    calls = {"n": 0}

    def positions_get():
        calls["n"] += 1
        if calls["n"] == 1:
            return [SimpleNamespace(
                ticket=9101, symbol="BTCUSD", type=1, volume=0.1,
                price_open=60845.0, price_current=60830.4, sl=60845.0,
                tp=0.0, time=1000, profit=1.46, swap=0.0)]
        return []

    fake.positions_get = positions_get
    fake.history_deals_get = lambda position=None, **kw: [SimpleNamespace(
        deal=555, ticket=555, position_id=9101, entry=1, type=0,
        profit=-1.40, commission=0.0, swap=0.0)]
    adapter.sync_positions()
    adapter.sync_positions()
    closed = state.get_position("9101")
    assert closed is not None
    assert closed.status.value == "closed"
    assert closed.realized_pnl == pytest.approx(-1.40)


def test_sync_close_falls_back_to_price_estimate_without_deals(
        monkeypatch, adapter):
    """No exit deals from the terminal: the previous price-estimate
    behaviour is preserved rather than inventing a figure."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    calls = {"n": 0}

    def positions_get():
        calls["n"] += 1
        if calls["n"] == 1:
            return [SimpleNamespace(
                ticket=9102, symbol="XAUUSD", type=0, volume=0.1,
                price_open=2000.0, price_current=2005.0, sl=1990.0,
                tp=2020.0, time=1000, profit=50.0, swap=0.0)]
        return []

    fake.positions_get = positions_get
    fake.history_deals_get = lambda position=None, **kw: []
    adapter.sync_positions()
    adapter.sync_positions()
    closed = state.get_position("9102")
    assert closed is not None
    assert closed.realized_pnl == pytest.approx(0.5)


def _tickless_info(monkeypatch, adapter, *, tick_size=0.0, tick_value=0.0):
    """Fake terminal whose symbol_info carries no tick economics."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(
        bid=2000.0, ask=2000.5, last=2000.2, time=1700)
    fake.symbol_info = lambda sym: SimpleNamespace(
        trade_tick_size=tick_size, trade_tick_value=tick_value,
        trade_contract_size=100.0, volume_min=0.01, volume_step=0.01,
        volume_max=10.0, trade_mode=4)
    adapter._initialized = True
    return fake


def test_sync_market_marks_tickless_quote_no_tick(monkeypatch, adapter):
    """A quote with no tick economics is published MARKED, never healthy."""
    _tickless_info(monkeypatch, adapter)

    mk = adapter.sync_market("XAUUSD")
    assert mk is not None
    assert mk.unmeasurable_reason == "no_tick"
    # The price fields still publish: the SL guard can enforce its
    # spread term from them, and the plane/state share the same object.
    assert mk.bid == 2000.0 and mk.ask == 2000.5 and mk.spread == 0.5
    assert market_plane.quote("XAUUSD") is mk
    assert state.get_market("XAUUSD") is mk
    assert adapter._sync_stats.get("market_syncs_no_tick") == 1
    state.market.pop("XAUUSD", None)


def test_sync_market_marks_zero_tick_value_alone(monkeypatch, adapter):
    """Tick size present but tick value zero is still no tick economics."""
    _tickless_info(monkeypatch, adapter, tick_size=0.01, tick_value=0.0)

    mk = adapter.sync_market("XAUUSD")
    assert mk is not None
    assert mk.unmeasurable_reason == "no_tick"
    state.market.pop("XAUUSD", None)


def test_sync_market_healthy_quote_carries_no_marker(monkeypatch, adapter):
    """A normal ticked quote publishes unchanged, with no marker."""
    _tickless_info(monkeypatch, adapter, tick_size=0.01, tick_value=1.0)

    mk = adapter.sync_market("XAUUSD")
    assert mk is not None
    assert mk.unmeasurable_reason is None
    assert adapter._sync_stats.get("market_syncs_no_tick", 0) == 0
    state.market.pop("XAUUSD", None)


def test_sync_market_warns_once_per_symbol_on_no_tick(monkeypatch, adapter):
    """The hollow-quote warning fires on transition, not once per pass."""
    import logging

    fake = _tickless_info(monkeypatch, adapter)
    lines = []

    class _Capture(logging.Handler):
        def emit(self, record):
            lines.append((record.levelno, record.getMessage()))

    handler = _Capture()
    adapter_logger = adapter_mod.log._logger
    adapter_logger.addHandler(handler)
    try:
        adapter.sync_market("XAUUSD")  # first hollow publish: warns
        adapter.sync_market("XAUUSD")  # still hollow: silent
        fake.symbol_info = lambda sym: SimpleNamespace(
            trade_tick_size=0.01, trade_tick_value=1.0,
            trade_contract_size=100.0, volume_min=0.01, volume_step=0.01,
            volume_max=10.0, trade_mode=4)
        adapter.sync_market("XAUUSD")  # healthy again: clears, no warning
        fake.symbol_info = lambda sym: SimpleNamespace(
            trade_tick_size=0.0, trade_tick_value=0.0,
            trade_contract_size=100.0, volume_min=0.01, volume_step=0.01,
            volume_max=10.0, trade_mode=4)
        adapter.sync_market("XAUUSD")  # hollow again: warns again
    finally:
        adapter_logger.removeHandler(handler)
        state.market.pop("XAUUSD", None)

    warnings = [m for lvl, m in lines
                if lvl == logging.WARNING and "no_tick" in m]
    assert len(warnings) == 2

def _matching_account(fake, login=123456, server="Broker-Demo"):
    """Point the fake terminal at the expected account."""
    fake.account_info = lambda: SimpleNamespace(login=login, server=server)


def test_session_attach_preferred_over_credentials(monkeypatch, adapter):
    """With a terminal running, the saved session wins over credentials.

    A credentials attempt with a stale vault password disconnects the
    terminal and destroys the session (Wednesday Dec 9 poisoning), so
    session-attach is tried first and the vault is never touched when
    the terminal already holds the expected account.
    """
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    calls = []
    fake.initialize = lambda **kwargs: calls.append(kwargs) or True
    _matching_account(fake)
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(adapter, "_terminal_running", lambda: True)

    assert adapter.connect() is True
    assert adapter.attach_mode is True
    assert calls == [{"path": "D:\\One\\mt5-portable\\terminal64.exe",
                      "timeout": 15000}]


def test_session_attach_mismatch_falls_back_to_credentials(monkeypatch, adapter):
    """A session bound to the wrong account is shut down, not adopted.

    Regression case: a session bound to a different account than the
    one the adapter serves is shut down, not adopted.
    """
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    calls = []
    shutdowns = []
    fake.initialize = lambda **kwargs: calls.append(kwargs) or True
    fake.shutdown = lambda: shutdowns.append(True)
    accounts = iter([
        SimpleNamespace(login=9990001, server="FTTrading-Server"),
        SimpleNamespace(login=123456, server="Broker-Demo"),
    ])
    fake.account_info = lambda: next(accounts)
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(adapter, "_terminal_running", lambda: True)

    assert adapter.connect() is True
    assert adapter.attach_mode is False
    assert shutdowns == [True]
    assert calls == [
        {"path": "D:\\One\\mt5-portable\\terminal64.exe", "timeout": 15000},
        {"login": 123456, "password": "secret", "server": "Broker-Demo",
         "path": "D:\\One\\mt5-portable\\terminal64.exe"},
    ]


def test_session_attach_failure_falls_back_to_credentials(monkeypatch, adapter):
    """A failed session-attach initialize falls through to credentials."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    calls = []

    def _init(**kwargs):
        calls.append(kwargs)
        return len(calls) > 1  # first (session-attach) fails, second succeeds

    fake.initialize = _init
    _matching_account(fake)
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(adapter, "_terminal_running", lambda: True)

    assert adapter.connect() is True
    assert adapter.attach_mode is False
    assert len(calls) == 2
    assert calls[0] == {"path": "D:\\One\\mt5-portable\\terminal64.exe",
                        "timeout": 15000}


def test_connect_fails_when_both_methods_fail(monkeypatch, adapter):
    """Both methods failing is a closed failure, not a silent attach."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    fake.initialize = lambda **kwargs: False
    fake.last_error = lambda: (-6, "Terminal: Authorization failed")
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(adapter, "_terminal_running", lambda: True)

    assert adapter.connect() is False
    assert "Authorization failed" in adapter.status()["last_error"]


def test_credentials_mismatch_fails_closed(monkeypatch, adapter):
    """Credentials binding the wrong account fail closed with no fallback."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    fake.account_info = lambda: SimpleNamespace(
        login=9990001, server="FTTrading-Server")
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(adapter, "_terminal_running", lambda: False)

    assert adapter.connect() is False
    assert "MT5_ACCOUNT_MISMATCH" in adapter.status()["last_error"]


def test_session_attach_skips_verification_without_expected_identity(monkeypatch, adapter):
    """With no expected identity the backend binds whatever the terminal holds."""
    _no_creds(monkeypatch)
    adapter_mod.settings.mt5.terminal_path = "D:\\One\\mt5-portable\\terminal64.exe"
    fake = _make_fake_mt5()
    fake.account_info = lambda: SimpleNamespace(
        login=9990001, server="FTTrading-Server")
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(adapter, "_terminal_running", lambda: True)

    assert adapter.connect() is True
    assert adapter.attach_mode is True

def test_account_sync_reads_broker_from_terminal_company(monkeypatch, adapter):
    """Regression: real MT5 account_info carries no "broker" field --
    the broker is the terminal's company name. A fake shaped like the
    real terminal (company present, no broker attribute) must still
    populate the canonical broker, or December recommendations never
    emit (build_december_recommendation fails closed on empty broker)."""
    _live_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.account_info = lambda: SimpleNamespace(
        login=123456, company="FakeBroker", balance=10000.0, equity=10100.0,
        margin=500.0, margin_free=9600.0, leverage=100, currency="USD",
        server="Broker-Demo")
    adapter._initialized = True

    acc = adapter.sync_account()
    assert acc is not None
    assert acc.broker == "FakeBroker"
    assert state.get_account().broker == "FakeBroker"


def test_account_id_empty_resolution_is_not_cached(monkeypatch):
    """A registry outage at startup must not poison the process: an empty
    resolution is re-resolved on the next call, and a later success is
    cached (the 2026-12-11 shape: worker 1708 cached "" during PG
    recovery and refused every engine start since)."""
    calls = {"n": 0}

    class _Registry:
        def for_login(self, venue, login, server):
            calls["n"] += 1
            if calls["n"] == 1:
                return None  # the registry cannot be read yet
            return {"account_id": "59198dfd6c9d46c0b20b506af18bd559"}

    monkeypatch.setattr("accounts.registry.AccountRegistry", _Registry)
    adapter = MT5Adapter(login=1848210, server="FTTrading-Server",
                         password="pw")
    assert adapter.account_id() == ""
    assert adapter.account_id() == "59198dfd6c9d46c0b20b506af18bd559"
    assert calls["n"] == 2, "the empty first call was re-resolved"
    # The success is cached: no third registry read.
    assert adapter.account_id() == "59198dfd6c9d46c0b20b506af18bd559"
    assert calls["n"] == 2


# ----------------------------------------------------------------------
# Per-sync identity gate (2026-12-17 foreign-session attribution fault)
# ----------------------------------------------------------------------
# connect() verifies the attached account once; the terminal session can
# switch afterwards. Each sync ingestion path must re-verify the live
# (login, server) and quarantine by name -- writing nothing -- when it
# is foreign or unreadable, so the correct session can ingest later.

def _scoped_adapter():
    """Worker-shaped adapter: expected identity + injected scope id."""
    adapter = MT5Adapter(login=123456, server="Broker-Demo", password="",
                         account_id="scoped-acct")
    adapter._account_scope_id = "scoped-acct"
    adapter._initialized = True
    return adapter


def _foreign_account(fake):
    fake.account_info = lambda: SimpleNamespace(
        login=9990001, company="ForeignBroker", balance=98692.73,
        equity=98692.73, margin=0.0, margin_free=98692.73, leverage=100,
        currency="USD", server="Foreign-Server", trade_mode=0)


def test_foreign_session_sync_account_writes_nothing(monkeypatch):
    from core.state import AccountState

    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    state.set_account(AccountState(
        login=123456, balance=5000.0, equity=5000.0, server="Broker-Demo"))
    state.risk.peak_equity = 6000.0

    _foreign_account(fake)
    assert adapter.sync_account() is None
    # Canonical account and peak untouched; refusal named in stats/error.
    assert state.get_account().login == 123456
    assert state.get_account().equity == 5000.0
    assert state.risk.peak_equity == 6000.0
    assert adapter._account_ref == ""
    assert "account_syncs" not in adapter._sync_stats
    assert adapter._sync_stats["identity_gate"] == "quarantined_mismatch"
    assert adapter._sync_stats["identity_live_login"] == 9990001
    assert "MT5_IDENTITY_QUARANTINE" in adapter._last_error
    assert adapter.status()["identity_gate"] == "quarantined_mismatch"

    # The correct session syncs again and clears the quarantine.
    fake.account_info = lambda: SimpleNamespace(
        login=123456, company="FakeBroker", balance=5100.0, equity=5100.0,
        margin=0.0, margin_free=5100.0, leverage=100, currency="USD",
        server="Broker-Demo")
    acc = adapter.sync_account()
    assert acc is not None and acc.equity == 5100.0
    assert adapter._sync_stats["identity_gate"] == "ok"
    assert adapter._last_error == ""


def test_foreign_session_sync_positions_writes_and_closes_nothing(monkeypatch):
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    state.add_position(PositionState(
        position_id="9001", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=0.1, entry_price=2000.0, current_price=2005.0,
        account_id="scoped-acct", venue="mt5"))
    calls = {"positions_get": 0, "persist": 0}

    def positions_get():
        calls["positions_get"] += 1
        return [SimpleNamespace(
            ticket=555, symbol="BTCUSD.x", type=1, volume=1.0,
            price_open=43922.7, price_current=45212.4, sl=45200.0, tp=0.0,
            time=1000, profit=-1289.70, swap=0.0)]

    fake.positions_get = positions_get
    monkeypatch.setattr(
        "execution.trade_persistence.persist_position",
        lambda *a, **k: calls.__setitem__("persist", calls["persist"] + 1))

    _foreign_account(fake)
    with pytest.raises(RuntimeError, match="MT5_IDENTITY_QUARANTINE"):
        adapter.sync_positions()
    # No venue read, no durable write, local position neither closed
    # nor replaced by the foreign one.
    assert calls == {"positions_get": 0, "persist": 0}
    assert state.get_position("9001").status.value == "open"
    assert state.get_position("555") is None
    assert adapter._sync_stats["identity_gate"] == "quarantined_mismatch"

    # Matching session syncs the same terminal rows normally.
    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo")
    rows = adapter.sync_positions()
    assert [p.position_id for p in rows] == ["555"]
    assert state.get_position("555") is not None
    assert adapter._sync_stats["identity_gate"] == "ok"


def test_foreign_session_sync_history_books_nothing_and_consumes_no_deal(
        monkeypatch):
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    adapter._recent_closed_ids = [777]
    calls = {"deals": 0, "persist": 0}

    def deals_get(*args, **kwargs):
        calls["deals"] += 1
        return [SimpleNamespace(
            deal=424242, ticket=424242, time=2000, symbol="BTCUSD.x",
            volume=1.0, price=45212.4, type=0, entry=1, profit=-1289.70,
            commission=-17.57, swap=0.0, magic=0, comment="[sl 45200.00]",
            position=555)]

    fake.history_deals_get = deals_get
    monkeypatch.setattr(
        "execution.trade_persistence.persist_mt5_deal",
        lambda *a, **k: calls.__setitem__("persist", calls["persist"] + 1))
    before = len(ledger.all())

    _foreign_account(fake)
    assert adapter.sync_history(days=7) == []
    # Gate runs before any history query: nothing booked under the
    # scoped account, no deal marked seen, recent ids preserved.
    assert calls == {"deals": 0, "persist": 0}
    assert len(ledger.all()) == before
    assert adapter._seen_deals == set()
    assert adapter._recent_closed_ids == [777]
    assert adapter._sync_stats["identity_gate"] == "quarantined_mismatch"
    assert "MT5_IDENTITY_QUARANTINE" in adapter._last_error

    # The correct session can still ingest the same deal afterwards.
    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo")
    records = adapter.sync_history(days=7)
    assert len(records) == 1
    assert 424242 in adapter._seen_deals
    assert calls["persist"] == 1
    ids = {r.record_id for r in ledger.all()}
    assert "mt5:scoped-acct:424242" in ids
    assert adapter._sync_stats["identity_gate"] == "ok"
    assert adapter._last_error == ""


def test_foreign_session_history_order_fallback_books_nothing(monkeypatch):
    """history_deals unavailable -> filled-orders fallback is gated too."""
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    fake.ORDER_STATE_FILLED = 4
    calls = {"deals": 0, "orders": 0}

    def deals_get(*args, **kwargs):
        calls["deals"] += 1
        return None

    def orders_get(*args, **kwargs):
        calls["orders"] += 1
        return [SimpleNamespace(
            ticket=31337, state=4, type=1, symbol="BTCUSD.x", volume=1.0,
            price_open=43922.7, time_setup=1000, time_done=2000, magic=0,
            comment="", position=555)]

    fake.history_deals_get = deals_get
    fake.history_orders_get = orders_get
    before = len(ledger.all())

    _foreign_account(fake)
    assert adapter.sync_history(days=7) == []
    assert calls == {"deals": 0, "orders": 0}
    assert len(ledger.all()) == before

    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo")
    records = adapter.sync_history(days=7)
    assert len(records) == 1
    assert calls == {"deals": 1, "orders": 1}
    ids = {r.record_id for r in ledger.all()}
    assert "mt5o:scoped-acct:31337" in ids


def test_foreign_session_recent_closed_fallback_preserves_ids(monkeypatch):
    """Position-keyed recent-closed fallback: ids survive quarantine."""
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    adapter._recent_closed_ids = [777]
    calls = {"deals": 0}

    def deals_get(*args, **kwargs):
        calls["deals"] += 1
        if kwargs.get("position"):
            return [SimpleNamespace(
                deal=424243, ticket=424243, time=2000, symbol="XAUUSD",
                volume=0.1, price=2010.0, type=1, entry=1, profit=5.0,
                commission=0.0, swap=0.0, magic=123456,
                comment="TraderAIG:x", position=777)]
        return []

    fake.history_deals_get = deals_get

    _foreign_account(fake)
    assert adapter.sync_history(days=7) == []
    assert calls["deals"] == 0
    assert adapter._recent_closed_ids == [777]
    assert adapter._seen_deals == set()

    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo")
    records = adapter.sync_history(days=7)
    assert len(records) == 1
    assert adapter._recent_closed_ids == []
    assert 424243 in adapter._seen_deals


def test_unreadable_identity_quarantines_every_sync_path(monkeypatch):
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    fake.positions_get = lambda: []
    fake.history_deals_get = lambda *a, **k: []

    for unreadable in (lambda: None,
                       lambda: (_ for _ in ()).throw(RuntimeError("gone"))):
        fake.account_info = unreadable
        assert adapter.sync_account() is None
        assert adapter._sync_stats["identity_gate"] == (
            "quarantined_unreadable")
        with pytest.raises(RuntimeError, match="MT5_IDENTITY_QUARANTINE"):
            adapter.sync_positions()
        assert adapter.sync_history(days=7) == []
        assert adapter._sync_stats["identity_gate"] == (
            "quarantined_unreadable")
        assert "live unreadable" in adapter._last_error
    assert adapter._sync_stats["identity_gate_refusals"] >= 6
    assert state.get_account().login == 0  # default, never ingested
    assert adapter._seen_deals == set()


def test_foreign_session_run_sync_cycle_ingests_nothing(monkeypatch):
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    monkeypatch.setattr(adapter, "_lazy_connect_if_possible", lambda: True)
    calls = {"symbols": 0, "positions": 0, "history": 0,
             "baseline": 0, "durable": 0}
    fake.symbols_get = lambda: calls.__setitem__(
        "symbols", calls["symbols"] + 1) or []
    fake.positions_get = lambda: calls.__setitem__(
        "positions", calls["positions"] + 1) or []
    fake.history_deals_get = lambda *a, **k: calls.__setitem__(
        "history", calls["history"] + 1) or []
    monkeypatch.setattr(
        adapter, "_observe_challenge_baseline",
        lambda account: calls.__setitem__("baseline", calls["baseline"] + 1))
    monkeypatch.setattr(
        adapter, "_durable_sync_best_effort",
        lambda: calls.__setitem__("durable", calls["durable"] + 1))

    _foreign_account(fake)
    result = adapter.run_sync_cycle()
    assert result["identity_gate"] == "quarantined_mismatch"
    assert result["connected"] is True
    assert "MT5_IDENTITY_QUARANTINE" in result["last_error"]
    assert calls == {"symbols": 0, "positions": 0, "history": 0,
                     "baseline": 0, "durable": 0}
    assert state.get_account().login == 0  # default, never ingested

    # Matching session: the whole cycle runs (symbols pinned empty so
    # no market rows are needed).
    fake.account_info = lambda: SimpleNamespace(
        login=123456, company="FakeBroker", balance=10000.0,
        equity=10000.0, margin=0.0, margin_free=10000.0, leverage=100,
        currency="USD", server="Broker-Demo")
    result = adapter.run_sync_cycle(symbols=[])
    assert result["identity_gate"] == "ok"
    assert result["account_syncs"] == 1
    assert calls["positions"] == 1
    assert calls["history"] == 1
    assert calls["baseline"] == 1
    assert calls["durable"] == 1
    assert state.get_account().login == 123456


def test_foreign_session_durable_sync_writes_nothing(monkeypatch):
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    calls = {"persist": 0, "rebuild": 0}
    monkeypatch.setattr(
        "execution.trade_persistence.persist_account_state",
        lambda acct: calls.__setitem__("persist", calls["persist"] + 1)
        or {"orders": 0, "positions": 0})
    monkeypatch.setattr(
        "execution.trade_persistence.rebuild_round_trips_and_cycles",
        lambda acct: calls.__setitem__("rebuild", calls["rebuild"] + 1)
        or {"round_trips_upserted": 0, "cycles_upserted": 0})

    _foreign_account(fake)
    adapter._durable_sync_best_effort()
    assert calls == {"persist": 0, "rebuild": 0}
    assert adapter._sync_stats["identity_gate"] == "quarantined_mismatch"

    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo")
    adapter._durable_sync_best_effort()
    assert calls == {"persist": 1, "rebuild": 1}
    assert adapter._sync_stats["identity_gate"] == "ok"


def test_foreign_session_market_and_candles_write_nothing(monkeypatch):
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = _scoped_adapter()
    calls = {"select": 0, "rates": 0, "symbols": 0}
    fake.symbol_select = lambda sym, sel: calls.__setitem__(
        "select", calls["select"] + 1) or True
    fake.copy_rates_from_pos = lambda *a: calls.__setitem__(
        "rates", calls["rates"] + 1) or []
    fake.symbols_get = lambda: calls.__setitem__(
        "symbols", calls["symbols"] + 1) or []

    _foreign_account(fake)
    assert adapter.sync_market("XAUUSD") is None
    assert adapter.fetch_candles("XAUUSD") == []
    assert adapter.sync_candles("XAUUSD") == []
    assert adapter.sync_symbols() == []
    assert calls == {"select": 0, "rates": 0, "symbols": 0}
    assert state.get_market("XAUUSD") is None
    assert adapter._sync_stats["identity_gate"] == "quarantined_mismatch"

    fake.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo")
    fake.symbol_info_tick = lambda sym: SimpleNamespace(
        bid=1999.9, ask=2000.1, last=2000.0, time=1000)
    fake.symbol_info = lambda sym: SimpleNamespace(
        trade_tick_size=0.01, trade_tick_value=1.0,
        trade_contract_size=100.0, volume_min=0.01, volume_step=0.01,
        volume_max=10.0, trade_mode=4)
    assert adapter.sync_market("XAUUSD") is not None
    state.market.pop("XAUUSD", None)


def test_no_expected_identity_keeps_legacy_sync_behaviour(monkeypatch):
    """No expected (login, server): ingest whatever the terminal holds,
    without even reading account_info on the positions/history paths."""
    _no_creds(monkeypatch)
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    adapter = MT5Adapter()
    adapter._initialized = True

    def _boom():
        raise AssertionError("legacy path must not read identity")

    fake.account_info = _boom
    fake.positions_get = lambda: []
    fake.history_deals_get = lambda *a, **k: []
    assert adapter.sync_positions() == []
    assert adapter.sync_history(days=7) == []
    assert adapter._sync_stats["identity_gate"] == "not_configured"


def test_offset_measurement_names_unmeasurable(monkeypatch):
    """Real measurement failure: numeric 0.0 (behaviour unchanged)
    but state names offset_unmeasurable with measured value None."""
    import challenge.live as live_mod
    adapter = MT5Adapter()
    monkeypatch.setattr(
        live_mod, "measured_server_utc_offset_hours", lambda: None)
    assert adapter._server_utc_offset_seconds() == 0.0
    measured, source = adapter._offset_measurement()
    assert measured is None
    assert source == "offset_unmeasurable"
    # Recovery is measured again, distinct from unmeasurable zero.
    adapter._server_offset_measured_at = 0.0
    monkeypatch.setattr(
        live_mod, "measured_server_utc_offset_hours", lambda: 1.0)
    assert adapter._server_utc_offset_seconds() == 3600.0
    assert adapter._offset_measurement() == (3600.0, "measured_tick")


def _partial_tp2_setup(monkeypatch, adapter):
    _live_creds(monkeypatch)
    adapter._initialized = True
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _authorize_live_orders(monkeypatch, fake)
    fake.symbol_info_tick = lambda sym: SimpleNamespace(
        bid=2010.0, ask=2010.2, time=1700000000)
    fake.order_send = lambda req: SimpleNamespace(
        retcode=10009, comment="done")
    state.add_position(PositionState(
        position_id="9004", symbol="XAUUSD",
        direction=TradeDirection.LONG, volume=0.2,
        entry_price=2000.0, current_price=2008.0,
        sl=1990.0, tp=2020.0))
    return fake


def test_close_partial_seals_manager_tp2_condition(monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    _partial_tp2_setup(monkeypatch, adapter)
    monkeypatch.setattr(adapter, "_scoped_account_id",
                        lambda: "acct-1", raising=False)
    sealed = []
    monkeypatch.setattr(
        "operations.close_measurement."
        "upsert_trigger_state_best_effort",
        lambda **kw: sealed.append(kw) or {})
    ok = adapter.close_partial(
        "9004", 0.1, condition_price=2005.0,
        condition_source="ladder_tp2:swing_high")
    assert ok is True
    assert len(sealed) == 1
    stamp = sealed[0]["update"]["manager_decisions"][0]
    assert stamp["condition_price"] == 2005.0
    assert stamp["tp2_price"] == 2005.0
    assert stamp["tp2_source"] == "ladder_tp2:swing_high"
    assert stamp["condition_source"] == "ladder_tp2:swing_high"
    assert stamp["arrival_price"] == 2010.0  # long closes at bid
    assert stamp["decision_clock_source"] == "host_utc"
    assert stamp["requested_qty"] == 0.1


def test_close_partial_without_condition_stays_unmeasurable_stamp(
        monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    _partial_tp2_setup(monkeypatch, adapter)
    monkeypatch.setattr(adapter, "_scoped_account_id",
                        lambda: "acct-1", raising=False)
    sealed = []
    monkeypatch.setattr(
        "operations.close_measurement."
        "upsert_trigger_state_best_effort",
        lambda **kw: sealed.append(kw) or {})
    assert adapter.close_partial("9004", 0.1) is True
    stamp = sealed[0]["update"]["manager_decisions"][0]
    # No assumed price: absent condition seals as None and the
    # close records manager_condition_price_unmeasurable downstream.
    assert stamp["condition_price"] is None
    assert stamp["tp2_price"] is None
    assert stamp["tp2_source"] is None


def test_close_partial_tp2_flag_off_seals_nothing(monkeypatch, adapter):
    monkeypatch.delenv("TRADERAIG_EXECUTION_TELEMETRY", raising=False)
    _partial_tp2_setup(monkeypatch, adapter)
    monkeypatch.setattr(
        "operations.close_measurement."
        "upsert_trigger_state_best_effort",
        lambda **kw: (_ for _ in ()).throw(AssertionError("called")))
    assert adapter.close_partial(
        "9004", 0.1, condition_price=2005.0,
        condition_source="ladder_tp2:swing_high") is True


def test_close_partial_stamp_failure_never_blocks_close(
        monkeypatch, adapter):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    _partial_tp2_setup(monkeypatch, adapter)
    monkeypatch.setattr(adapter, "_scoped_account_id",
                        lambda: "acct-1", raising=False)

    def _boom(**kw):
        raise RuntimeError("store exploded")

    monkeypatch.setattr(
        "operations.close_measurement."
        "upsert_trigger_state_best_effort", _boom)
    assert adapter.close_partial(
        "9004", 0.1, condition_price=2005.0,
        condition_source="ladder_tp2:swing_high") is True
    assert state.get_position("9004").volume == pytest.approx(0.1)
