"""The worker's hosted-engine routes (Phase 3).

`GET /worker/engine`, `POST /worker/engine/start` and
`POST /worker/engine/stop` on the worker's own HTTP surface, plus the
`WorkerState` engine methods behind them: lazy build, fail-closed on
a missing entry / empty symbols / no terminal, interval validation,
and a stop that never disconnects the terminal. No real MT5 terminal,
no live backend, no live database.
"""
from __future__ import annotations

import http.client
import json
import sys
import threading
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, ".")

from operations.live_engine import (  # noqa: E402
    clear_engine_registry,
    register_engine,
    registered_engines,
)
from scripts.account_worker import (  # noqa: E402
    WorkerState,
    _WorkerSyncEvidence,
    build_handler,
)

MANAGED_ID = "c5739f2850b645cf8970d36c670fc360"
MANAGED_ID8 = MANAGED_ID[:8]
READINESS = {
    "armed": True, "arm_flag": "MT5_LIVE_TRADING",
    "promotion_cleared": ["btcusd:v1", "btcusd:v3"],
    "promotion_cleared_count": 2, "quarantined": [],
    "eligible_stages": ["paper", "production"],
    "would_start": True, "launch_checks": [],
    "account_authorization": {"authorized": True, "reason": "",
                              "account_environment": "contest"},
    "refusals": [],
    "status": {"running": False, "connected": True, "login": "1556265",
               "server": "FTTrading-Server", "symbols": ["BTCUSD"]},
}


class _StubAdapter:
    """A minimal adapter double: identity without a terminal."""

    def __init__(self, *, login=1556265, server="FTTrading-Server",
                 account_id=MANAGED_ID):
        self._login = login
        self._server = server
        self._account_id = account_id
        self.fetch_candles = MagicMock(return_value=[])
        self.connected = False
        self.disconnects = 0

    @property
    def login(self):
        return self._login

    @property
    def server(self):
        return self._server

    def account_id(self):
        return self._account_id

    def status(self):
        return {"connected": self.connected, "login": self._login,
                "server": self._server, "account_id": self._account_id,
                "trade_allowed": True}

    def connect(self):
        self.connected = True
        return True

    def disconnect(self):
        self.disconnects += 1
        self.connected = False

    def sync_account(self):
        return None

    def sync_positions(self):
        return []

    def sync_market(self, symbol):
        return None

    def run_sync_cycle(self, symbols=None):
        return {"symbols": list(symbols or [])}


@pytest.fixture(autouse=True)
def _clean_engine_registry():
    saved = registered_engines()
    clear_engine_registry()
    yield
    clear_engine_registry()
    for engine in saved.values():
        register_engine(engine)


@pytest.fixture(autouse=True)
def _tmp_stop_records(tmp_path, monkeypatch):
    monkeypatch.setattr("operations.live_engine._stop_record_path",
                        lambda: tmp_path / "engine_last_stop.json")


@pytest.fixture()
def competitions(tmp_path, monkeypatch):
    """A managed list with the December entry (symbols: BTCUSD)."""
    path = tmp_path / "competitions.json"
    path.write_text(json.dumps({"accounts": [
        {"account_id": MANAGED_ID, "login": "1556265",
         "server": "FTTrading-Server", "enabled": True,
         "symbols": ["BTCUSD"]},
    ]}), encoding="utf-8")
    monkeypatch.setenv("TRADERAIG_COMPETITIONS_FILE", str(path))
    return path


@pytest.fixture()
def state(competitions):
    """A worker state with its terminal attached."""
    worker = WorkerState(MANAGED_ID)
    assert worker.attach(_StubAdapter()) is True
    return worker


@pytest.fixture()
def canned_readiness(monkeypatch):
    monkeypatch.setattr(
        "operations.live_engine.live_engine_readiness_for_engine",
        lambda engine, account_id, **kwargs: dict(READINESS))


# ----------------------------------------------------------------------
# WorkerState.engine_status
# ----------------------------------------------------------------------

def test_engine_status_reports_the_worker_readiness(
        state, canned_readiness):
    result = state.engine_status()

    assert result["ok"] is True
    assert result["account_id"] == MANAGED_ID
    assert result["would_start"] is True
    assert result["promotion_cleared"] == ["btcusd:v1", "btcusd:v3"]
    assert state._engine is not None, "the first status builds the engine"


def test_engine_status_is_503_without_a_managed_entry(tmp_path, monkeypatch):
    empty = tmp_path / "competitions.json"
    empty.write_text(json.dumps({"accounts": []}), encoding="utf-8")
    monkeypatch.setenv("TRADERAIG_COMPETITIONS_FILE", str(empty))
    worker = WorkerState(MANAGED_ID)
    worker.attach(_StubAdapter())

    result = worker.engine_status()

    assert result["ok"] is False
    assert result["status"] == 503
    assert "no managed entry" in result["error"]


def test_engine_status_is_503_without_symbols(tmp_path, monkeypatch):
    path = tmp_path / "competitions.json"
    path.write_text(json.dumps({"accounts": [
        {"account_id": MANAGED_ID, "login": "1556265",
         "server": "FTTrading-Server", "enabled": True, "symbols": []},
    ]}), encoding="utf-8")
    monkeypatch.setenv("TRADERAIG_COMPETITIONS_FILE", str(path))
    worker = WorkerState(MANAGED_ID)
    worker.attach(_StubAdapter())

    result = worker.engine_status()

    assert result["ok"] is False
    assert result["status"] == 503
    assert "no symbols configured" in result["error"]


def test_engine_status_is_503_without_a_terminal(competitions):
    worker = WorkerState(MANAGED_ID)

    result = worker.engine_status()

    assert result["ok"] is False
    assert result["status"] == 503
    assert "no terminal attached" in result["error"]


# ----------------------------------------------------------------------
# WorkerState.engine_start / engine_stop / stop_engine
# ----------------------------------------------------------------------

def test_engine_start_validates_the_interval(state):
    engine = state._ensure_engine()
    starts = []
    engine.start = lambda interval=30.0: starts.append(interval) or True

    assert state.engine_start("bad")["status"] == 400
    assert state.engine_start(0)["status"] == 400
    assert state.engine_start(3601)["status"] == 400
    assert starts == [], "a bad interval never reaches the engine"

    result = state.engine_start(30)

    assert result["ok"] is True
    assert result["started"] is True
    assert starts == [30.0]


def test_engine_start_refusal_is_409(state):
    engine = state._ensure_engine()
    engine.start = lambda interval=30.0: False

    result = state.engine_start(30)

    assert result["ok"] is False
    assert result["status"] == 409
    assert result["error"] == "live engine refused to start"


def test_engine_stop_without_an_engine_is_a_noop(state):
    result = state.engine_stop(reason="test", caller="test")

    assert result == {"ok": True, "stopped": False,
                      "account_id": MANAGED_ID,
                      "reason": "no engine built for this account"}


def test_engine_stop_keeps_the_terminal_connected(state, tmp_path):
    engine = state._ensure_engine()
    adapter = state._adapter

    result = state.engine_stop(reason="operator stop via API",
                               caller="api:/mt5/engine/stop")

    assert result["ok"] is True
    assert result["stopped"] is False, "the engine was never started"
    assert adapter.connected is True
    assert adapter.disconnects == 0
    record = tmp_path / f"engine_last_stop_{MANAGED_ID8}.json"
    assert record.exists()
    assert json.loads(record.read_text(encoding="utf-8"))["caller"] == \
        "api:/mt5/engine/stop"
    assert engine.status()["running"] is False


def test_stop_engine_is_safe_without_an_engine(state):
    state.stop_engine()  # no raise, nothing built


def test_stop_engine_stops_a_built_engine(state):
    engine = state._ensure_engine()
    adapter = state._adapter

    state.stop_engine()

    assert engine.status()["running"] is False
    assert adapter.connected is True
    assert adapter.disconnects == 0


# ----------------------------------------------------------------------
# _WorkerSyncEvidence
# ----------------------------------------------------------------------

def test_sync_evidence_reports_the_sync_loop(state):
    evidence = _WorkerSyncEvidence(state)

    assert evidence.summary() == {"attempted": 0, "last_ok": False,
                                  "last_at": None}

    state.cycles = 3
    state.last_cycle_at = 1234.5
    assert evidence.summary() == {"attempted": 3, "last_ok": True,
                                  "last_at": 1234.5}

    state.last_error = "boom"
    assert evidence.summary()["last_ok"] is False


# ----------------------------------------------------------------------
# HTTP routes
# ----------------------------------------------------------------------

@pytest.fixture()
def http_state(state, canned_readiness):
    """A live worker HTTP server on an ephemeral loopback port."""
    handler = build_handler(state)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield state, server.server_address[1]
    server.shutdown()
    server.server_close()


def _request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    payload = json.dumps(body) if body is not None else None
    conn.request(method, path, body=payload,
                 headers={"Content-Type": "application/json",
                          **(headers or {})})
    resp = conn.getresponse()
    data = json.loads(resp.read() or b"{}")
    conn.close()
    return resp.status, data


def test_http_get_engine_reports_readiness(http_state):
    _, port = http_state

    status, body = _request(port, "GET", "/worker/engine")

    assert status == 200, body
    assert body["ok"] is True
    assert body["would_start"] is True
    assert body["account_id"] == MANAGED_ID


def test_http_engine_start_and_stop(http_state):
    worker, port = http_state
    engine = worker._ensure_engine()
    starts = []
    engine.start = lambda interval=30.0: starts.append(interval) or True

    status, body = _request(port, "POST", "/worker/engine/start",
                            {"interval": 30})
    assert status == 200, body
    assert body["started"] is True
    assert starts == [30.0]

    status, body = _request(port, "POST", "/worker/engine/stop",
                            {"reason": "test", "caller": "test-client"})
    assert status == 200, body
    assert body["stopped"] is False
    assert worker._adapter.connected is True


def test_http_engine_start_rejects_a_bad_body(http_state):
    _, port = http_state

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", "/worker/engine/start", body="{not json",
                 headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    resp.read()
    conn.close()

    assert resp.status == 400


def test_http_engine_routes_require_the_token_when_set(
        state, canned_readiness):
    handler = build_handler(state, token="secret")
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        status, _ = _request(port, "GET", "/worker/engine")
        assert status == 401

        status, body = _request(
            port, "GET", "/worker/engine",
            headers={"Authorization": "Bearer secret"})
        assert status == 200, body
        assert body["ok"] is True
    finally:
        server.shutdown()
        server.server_close()
