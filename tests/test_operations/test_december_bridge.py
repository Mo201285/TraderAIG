"""Tests for the December bridge to the cloud register.

The December engine emits recommendation.issued on the process-local bus;
the bridge subscribes once per worker process and pushes each issued
alert (+ its evaluation bars) to the cloud mirror through AlertPusher.
Cloud only — nothing here writes to the device-local register.

The bus is process-local and emit() runs synchronously on the trading
thread, so the handler must only enqueue; a daemon sender thread does
the push. The tests pin that: the handler returns at once and the push
happens on the sender thread, never on the caller's.
"""

import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

sys.path.insert(0, ".")

from core.contracts import Candle  # noqa: E402
from core.events import Event, EventType, bus  # noqa: E402
from operations.alert_push import (  # noqa: E402
    AlertPusher,
    validate_alert_event,
)
from operations.december_bridge import (  # noqa: E402
    _bridges,
    _disabled,
    _state_path_for,
    ensure_december_bridge,
)

BASE = 1796700000  # 2026-12-08T03:20:00Z, a minute boundary
STEP = 900.0  # M15
SID = "btcusd:ict_liquidity_sweep_reversal:v1"


def _iso(epoch):
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _candles(n=120, start=None):
    """December evaluation bars: Candle objects, last bar at BASE - 900."""
    first = BASE - n * STEP if start is None else start
    return [
        Candle(symbol="BTCUSD", timeframe="M15",
               time=float(first + i * STEP),
               open=50000.0, high=50100.0, low=49900.0,
               close=50050.0, volume=1.5, tick_volume=10.0)
        for i in range(n)
    ]


def _event(**overrides):
    """A December-shaped alert event, fresh at issue (issued = BASE)."""
    bars = _candles()
    event = {
        "strategy_id": SID,
        "symbol": "BTCUSD",
        "direction": "long",
        "entry": 50050.0,
        "entry_range": [50025.0, 50075.0],
        "entry_bar_time": _iso(bars[-1].time),
        "expires_at": _iso(BASE + 3600),
        "stop_loss": 49900.0,
        "sl_distance": 150.0,
        "sl_distance_usd_per_lot": 150.0,
        "risk_usd": 900.0,
        "risk_pct_equity": 0.9,
        "take_profit_1": 50200.0,
        "take_profit_2": 50350.0,
        "lots": 0.06,
        "volume_min": 0.01,
        "volume_max": 5.0,
        "volume_step": 0.01,
        "competition_max_lots": None,
        "commission_usd": 0.0,
        "net_ev_usd": 327.0,
        "reason": {
            "strategy": SID,
            "family": "ict_liquidity_sweep_reversal",
            "decision": "approved",
            "expected_value_r": 0.3636,
            "profit_factor": 1.69,
            "trades": 44,
            "oos_ev_r": 0.3933,
            "walkforward": "3/4",
            "survival": 0.944,
            "gates_passed": 7,
        },
        "invalidation": "a candle close beyond the stop loss 49900.000000",
        "condition": None,
        "key": "%s:long:%d" % (SID, int(bars[-1].time)),
        "issued_at": _iso(BASE),
        "bar_window_ref": {
            "venue": "mt5", "symbol": "BTCUSD",
            "timeframe": "M15", "from": _iso(bars[0].time),
            "to": _iso(bars[-1].time), "bars": len(bars),
        },
        "account": "1556265",
        "venue": "mt5",
        "server": "FTTrading-Server",
        "broker": "FTTrading",
        "family": "ict_liquidity_sweep_reversal",
        "version": "v1",
        "variant_hash": None,
        "status": "open",
        "source": "evaluator-chain:december",
    }
    event["alert_id"] = event["key"]
    event.update(overrides)
    return event


def _bus_event(**overrides):
    payload = {"alert_event": _event(), "candles": _candles()}
    payload.update(overrides)
    return Event(type=EventType.RECOMMENDATION_ISSUED,
                 source="core.pipeline", payload=payload)


class _FakeTransport:
    """Records pushes; optionally fails the window or the record once."""

    def __init__(self, *, fail_window=False, fail_record=False):
        self.windows = []
        self.records = []
        self.fail_window = fail_window
        self.fail_record = fail_record

    def push_alert_window(self, payload):
        if self.fail_window:
            self.fail_window = False
            raise RuntimeError("window transport down")
        self.windows.append(payload)
        return {"received_at": 1796700001.0}

    def push_alert_record(self, payload):
        if self.fail_record:
            self.fail_record = False
            raise RuntimeError("record transport down")
        self.records.append(payload)
        return {"received_at": 1796700002.0}


class _StubPusher:
    """Duck-typed pusher: records pushes and the calling thread."""

    def __init__(self, *, block=None, fail=None):
        self.pushed = []
        self.threads = []
        self._block = block  # threading.Event: wait in push until set
        self._fail = fail  # exception to raise from push

    def push(self, event, bars):
        if self._block is not None:
            self._block.wait(timeout=30.0)
        if self._fail is not None:
            raise self._fail
        self.threads.append(threading.get_ident())
        self.pushed.append((event, list(bars)))
        return {"alert_id": event.get("alert_id"), "pushed": True,
                "skipped": None, "window_received_at": 1.0,
                "record_received_at": 2.0,
                "window_bars": len(bars), "error": None}


def _wait_until(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


@pytest.fixture()
def _bridge_factory():
    created = []

    def _make(*, login="1556265", pusher=None, start_thread=True):
        account_id = uuid.uuid4().hex
        bridge = ensure_december_bridge(account_id, login=login,
                                        pusher=pusher,
                                        start_thread=start_thread)
        assert bridge is not None
        created.append(bridge)
        return bridge

    yield _make
    for bridge in created:
        bus.unsubscribe(EventType.RECOMMENDATION_ISSUED, bridge.handle)
        bridge.stop()
        _bridges.pop(bridge.account_id, None)
        _disabled.discard(bridge.account_id)


def _real_pusher(transport):
    return AlertPusher(transport, published_by="TAIG-December-Bridge-Test",
                       state_path=None)


def test_handler_enqueues_and_sender_pushes_with_real_pusher(
        _bridge_factory):
    transport = _FakeTransport()
    bridge = _bridge_factory(pusher=_real_pusher(transport))
    assert validate_alert_event(_event()) is None
    bus.emit(_bus_event())
    assert _wait_until(lambda: len(transport.records) == 1)
    assert len(transport.windows) == 1
    window = transport.windows[0]
    assert len(window["bars"]) == 120
    assert window["window_start"] == _candles()[0].time
    assert window["window_end"] == _candles()[-1].time
    record = transport.records[0]
    assert record["alert_id"] == _event()["alert_id"]
    assert record["status"] == "open"
    assert bridge.queued_count == 0


def test_handler_returns_at_once_while_sender_blocked(_bridge_factory):
    block = threading.Event()
    bridge = _bridge_factory(pusher=_StubPusher(block=block))
    try:
        started = time.monotonic()
        bridge.handle(_bus_event())
        elapsed = time.monotonic() - started
        assert elapsed < 1.0, "handler blocked on the sender: %.3fs" % elapsed
        assert bridge.queued_count == 1
    finally:
        block.set()


def test_push_happens_on_sender_thread_not_caller(_bridge_factory):
    stub = _StubPusher()
    bridge = _bridge_factory(pusher=stub)
    bridge.handle(_bus_event())
    assert _wait_until(lambda: len(stub.pushed) == 1)
    assert stub.threads[0] != threading.get_ident()
    assert len(stub.pushed[0][1]) == 120


def test_invalid_events_skipped(_bridge_factory):
    stub = _StubPusher()
    bridge = _bridge_factory(pusher=stub, start_thread=False)
    bridge.handle(Event(type=EventType.RECOMMENDATION_ISSUED,
                        source="core.pipeline", payload={}))
    bridge.handle(Event(type=EventType.RECOMMENDATION_ISSUED,
                        source="core.pipeline",
                        payload={"alert_event": "not-a-dict",
                                 "candles": _candles()}))
    bridge.handle(Event(type=EventType.RECOMMENDATION_ISSUED,
                        source="core.pipeline",
                        payload={"alert_event": {"alert_id": "x"}}))
    bridge.handle(None)
    bridge.handle("junk")
    assert bridge.queued_count == 0
    assert stub.pushed == []


def test_missing_candles_skipped(_bridge_factory):
    stub = _StubPusher()
    bridge = _bridge_factory(pusher=stub, start_thread=False)
    bridge.handle(_bus_event(candles=None))
    bridge.handle(_bus_event(candles=[]))
    assert bridge.queued_count == 0
    assert stub.pushed == []


def test_wrong_account_skipped(_bridge_factory):
    stub = _StubPusher()
    bridge = _bridge_factory(login="1556265", pusher=stub,
                             start_thread=False)
    other = _event(account="1848210")
    bridge.handle(Event(type=EventType.RECOMMENDATION_ISSUED,
                        source="core.pipeline",
                        payload={"alert_event": other,
                                 "candles": _candles()}))
    assert bridge.queued_count == 0
    bridge.handle(_bus_event())
    assert bridge.queued_count == 1


def test_no_login_filter_accepts_any_account(_bridge_factory):
    stub = _StubPusher()
    bridge = _bridge_factory(login=None, pusher=stub, start_thread=False)
    other = _event(account="1848210")
    bridge.handle(Event(type=EventType.RECOMMENDATION_ISSUED,
                        source="core.pipeline",
                        payload={"alert_event": other,
                                 "candles": _candles()}))
    assert bridge.queued_count == 1


@pytest.mark.parametrize("fail_window,fail_record", [(True, False),
                                                    (False, True)])
def test_transport_failure_is_skipped_not_fatal(
        _bridge_factory, fail_window, fail_record):
    transport = _FakeTransport(fail_window=fail_window,
                               fail_record=fail_record)
    bridge = _bridge_factory(pusher=_real_pusher(transport))
    bridge.handle(_bus_event())
    assert _wait_until(lambda: bridge.queued_count == 0)
    if fail_window:
        assert transport.windows == []
        assert transport.records == []
    else:
        assert len(transport.windows) == 1
        assert transport.records == []


def test_already_pushed_skipped(_bridge_factory):
    transport = _FakeTransport()
    bridge = _bridge_factory(pusher=_real_pusher(transport),
                             start_thread=False)
    bridge.handle(_bus_event())
    bridge.handle(_bus_event())
    assert bridge.queued_count == 2
    bridge._send_one(bridge._queue.get(timeout=2))
    bridge._send_one(bridge._queue.get(timeout=2))
    assert len(transport.windows) == 1
    assert len(transport.records) == 1
    assert bridge.queued_count == 0


def test_stale_bars_refused_by_pusher(_bridge_factory):
    transport = _FakeTransport()
    bridge = _bridge_factory(pusher=_real_pusher(transport),
                             start_thread=False)
    # Issued an hour after the last bar: stale (> 2x M15 = 30 min).
    stale = _event(issued_at=_iso(BASE + 3600),
                   expires_at=_iso(BASE + 7200))
    bridge.handle(Event(type=EventType.RECOMMENDATION_ISSUED,
                        source="core.pipeline",
                        payload={"alert_event": stale,
                                 "candles": _candles()}))
    bridge._send_one(bridge._queue.get(timeout=2))
    assert transport.windows == []
    assert transport.records == []
    assert bridge.queued_count == 0


def test_missing_env_disables_bridge(monkeypatch):
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_CLOUD_URL", raising=False)
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_TOKEN", raising=False)
    account_id = uuid.uuid4().hex
    assert ensure_december_bridge(account_id) is None
    # Disabled is remembered: a second call logs nothing and stays None.
    assert ensure_december_bridge(account_id) is None
    assert ensure_december_bridge("") is None
    assert ensure_december_bridge("   ") is None


def test_ensure_is_idempotent(_bridge_factory):
    stub = _StubPusher()
    account_id = uuid.uuid4().hex
    first = ensure_december_bridge(account_id, login="1556265",
                                   pusher=stub)
    second = ensure_december_bridge(account_id, login="1556265",
                                    pusher=_StubPusher())
    assert first is second
    bus.emit(_bus_event())
    assert _wait_until(lambda: len(stub.pushed) == 1)
    # One subscription: no double push for one event.
    time.sleep(0.2)
    assert len(stub.pushed) == 1
    bus.unsubscribe(EventType.RECOMMENDATION_ISSUED, first.handle)
    first.stop()
    _bridges.pop(account_id, None)


def test_two_accounts_get_separate_bridges(_bridge_factory):
    stub_a = _StubPusher()
    stub_b = _StubPusher()
    bridge_a = _bridge_factory(login="1556265", pusher=stub_a,
                               start_thread=False)
    bridge_b = _bridge_factory(login="1848210", pusher=stub_b,
                               start_thread=False)
    assert bridge_a is not bridge_b
    event_a = _bus_event()
    event_b = _bus_event()
    event_b.payload["alert_event"] = _event(account="1848210")
    bridge_a.handle(event_a)
    bridge_b.handle(event_a)
    bridge_a.handle(event_b)
    bridge_b.handle(event_b)
    assert bridge_a.queued_count == 1
    assert bridge_b.queued_count == 1


def test_state_path_is_per_account():
    path_a = _state_path_for("c5739f2850b645cf8970d36c670fc360", "1556265")
    path_b = _state_path_for("59198dfd6c9d46c0b20b506af18bd559", "1848210")
    assert path_a != path_b
    assert path_a.parent.name == "logs"
    assert path_a.name == "alert_push_state_1556265.json"
    assert path_b.name == "alert_push_state_1848210.json"
    path_no_login = _state_path_for("c5739f2850b645cf8970d36c670fc360")
    assert path_no_login.name == "alert_push_state_c5739f2850b6.json"


def test_stop_drains_queue(_bridge_factory):
    stub = _StubPusher()
    bridge = _bridge_factory(pusher=stub)
    bridge.handle(_bus_event())
    bridge.handle(_bus_event())
    bridge.stop()
    assert len(stub.pushed) == 2


def test_worker_ensure_engine_registers_bridge(monkeypatch, tmp_path):
    """_ensure_engine subscribes this worker to recommendation.issued."""
    from scripts.account_worker import WorkerState

    account_id = uuid.uuid4().hex
    entry = {"login": "1556265", "server": "FTTrading-Server",
             "symbols": ["BTCUSD"]}
    monkeypatch.setattr("operations.managed_accounts.managed_account_entry",
                        lambda account: entry)
    monkeypatch.setattr(
        "operations.engine_factory.build_engine_for_worker",
        lambda *args, **kwargs: SimpleNamespace(name="fake-engine"))

    class _FakeLiveState:
        def __init__(self, base_url, token):
            self.base_url = base_url
            self.token = token
            self.windows = []
            self.records = []

        def push_alert_window(self, payload):
            self.windows.append(payload)
            return {"received_at": 1796700001.0}

        def push_alert_record(self, payload):
            self.records.append(payload)
            return {"received_at": 1796700002.0}

    fakes = []
    real_client = _FakeLiveState

    def _fake_client(base_url, token):
        fake = real_client(base_url, token)
        fakes.append(fake)
        return fake

    monkeypatch.setattr("operations.live_state.LiveStateClient",
                        _fake_client)
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_CLOUD_URL",
                       "https://test.invalid")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", "test-token")
    # Keep the push state out of the worktree.
    monkeypatch.setattr(
        "operations.december_bridge._state_path_for",
        lambda account, login=None: tmp_path / "state.json")

    state = WorkerState(account_id)
    state._adapter = SimpleNamespace(connected=True)
    bridge = None
    try:
        engine = state._ensure_engine()
        assert engine.name == "fake-engine"
        assert state._engine is engine
        bridge = _bridges.get(account_id)
        assert bridge is not None
        assert bridge.login == "1556265"
        bus.emit(_bus_event())
        assert _wait_until(
            lambda: fakes and len(fakes[0].records) == 1)
        assert len(fakes[0].windows) == 1
        assert len(fakes[0].windows[0]["bars"]) == 120
    finally:
        if bridge is not None:
            bus.unsubscribe(EventType.RECOMMENDATION_ISSUED,
                            bridge.handle)
            bridge.stop()
            _bridges.pop(account_id, None)
            _disabled.discard(account_id)

def test_bridge_logger_is_the_core_logger():
    """The bridge's lines must reach the worker logs: the module logger
    is the core AsyncLogger, not a plain stdlib logger (whose records
    the worker logging path drops)."""
    from core.logging import get_logger

    import operations.december_bridge as bridge_mod

    assert bridge_mod.logger is get_logger("operations.december_bridge")
