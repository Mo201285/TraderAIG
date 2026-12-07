"""Live MT5 execution must be unreachable by accident.

`operations.live_engine` already holds a module-level singleton built with
`paper=False`, wired to a real `LiveMT5Executor`. That is deliberate -- it is the
engine `main.py --mt5` always built -- but it also means the API process has a
live order path sitting in memory at all times.

These tests pin the three properties that keep that safe:
  1. the arm flag is default-off and only the operator sets it,
  2. nothing order-eligible means nothing trades, even when armed,
  3. the boot path has no way to arm a venue.
"""

import pytest


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from operations.api import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _not_armed(monkeypatch):
    """Every test starts from 'the operator has not armed live trading'."""
    monkeypatch.delenv("MT5_LIVE_TRADING", raising=False)


@pytest.fixture()
def cleared(monkeypatch):
    """Set the promotion-cleared set the route will see."""
    def _set(ids):
        monkeypatch.setattr("operations.live_engine.promotion_cleared_strategies",
                            lambda venue="mt5": list(ids))
    return _set


@pytest.fixture(autouse=True)
def _no_live_registry_leak(monkeypatch):
    """The route reads the real strategy registry; tests must not inherit it.

    Otherwise the live registry's quarantined strategies leak into the
    assertions of every test in this file.
    """
    monkeypatch.setattr("operations.live_engine.quarantined_strategies", lambda: [])

@pytest.fixture(autouse=True)
def _authorized_test_account(monkeypatch):
    """Keep these route tests independent of the persistent account registry."""
    from accounts.live_authorization import account_live_authorizations

    monkeypatch.setattr(
        "operations.api._account_risk_policy_access",
        lambda account_id: ("test-owner", {
            "caller_authenticated": True, "ownership_verified": True,
        }),
    )
    monkeypatch.setattr("operations.api._guard", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        account_live_authorizations, "configured_status",
        lambda **kwargs: {"authorized": True, "reason": ""},
    )
    monkeypatch.setattr(
        account_live_authorizations, "require_for_start",
        lambda *args, **kwargs: None,
    )


@pytest.fixture()
def quarantined(monkeypatch):
    """Set the quarantined strategies the route will report."""
    def _set(entries):
        monkeypatch.setattr("operations.live_engine.quarantined_strategies",
                            lambda: list(entries))
    return _set


@pytest.fixture()
def stub_live_start(monkeypatch):
    """Never let a route test reach MT5 or spawn the loop."""
    from operations.live_engine import live_engine

    seen = {}

    def fake_start(interval=30.0):
        seen["interval"] = interval
        seen["called"] = True
        return True

    monkeypatch.setattr(live_engine, "start", fake_start)
    monkeypatch.setattr(live_engine, "status",
                        lambda: {"running": False, "paper": False,
                                 "symbols": ["XAUUSD"]})
    return seen


def _pass_launch_evidence(monkeypatch):
    from operations import launch

    monkeypatch.setattr(launch, "collect_mt5_runtime_checks",
                        lambda **kwargs: [])


# -- what the process is holding -----------------------------------------

def test_the_live_singleton_really_is_live():
    """Document the hazard rather than pretend it away.

    If this ever flips to `paper=True` the arming tests below would keep passing
    while the thing under test stopped being a live order path.
    """
    from execution.mt5_adapter import LiveMT5Executor
    from operations.live_engine import live_engine

    assert live_engine.status()["paper"] is False
    assert live_engine._loops, "live engine has no symbol loops"
    for symbol, loop in live_engine._loops.items():
        assert isinstance(loop._executor, LiveMT5Executor), (
            f"{symbol} live loop is not wired to a venue executor")


def test_a_fresh_process_is_not_running_live_trading():
    """Constructing the singleton must not start it."""
    from operations.live_engine import live_engine
    assert live_engine.status()["running"] is False


def test_live_engine_can_reconfigure_symbols_when_stopped():
    from operations.live_engine import live_engine

    original = list(live_engine._symbols)
    try:
        symbols = live_engine.configure_symbols(
            ["EURUSD", "GBPUSD", "ETHUSD", "BTCUSD", "XAUUSD"])
        assert symbols == ["EURUSD", "GBPUSD", "ETHUSD", "BTCUSD", "XAUUSD"]
        assert set(live_engine._loops) == set(symbols)
        assert live_engine.status()["symbols"] == symbols
    finally:
        live_engine.configure_symbols(original)


def test_paper_and_live_desks_keep_separate_ledgers():
    from operations.live_engine import live_engine, paper_engine
    assert (paper_engine._pos_manager._ledger_path
            != live_engine._pos_manager._ledger_path)


# -- the status surface ---------------------------------------------------

def test_status_is_visible_without_trading_entitlement(client):
    """Same reasoning as /paper/engine: an operator must be able to see that
    live trading is OFF without holding CAN_TRADE."""
    resp = client.get("/mt5/engine")
    assert resp.status_code == 200
    body = resp.json()
    assert body["armed"] is False
    assert body["arm_flag"] == "MT5_LIVE_TRADING"
    assert body["would_start"] is False
    assert body["refusals"]
    for forbidden in ("password", "api_key", "secret", "token"):
        assert forbidden not in body


def test_status_reports_both_gates_separately(client, cleared, monkeypatch):
    """Keep operator consent and strategy eligibility independently visible."""
    from operations import launch

    monkeypatch.setattr(launch, "collect_mt5_runtime_checks", lambda **kwargs: [])
    cleared(["s1"])
    assert client.get("/mt5/engine").json()["refusals"] == [
        "MT5_LIVE_TRADING is not enabled"]

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared([])
    body = client.get("/mt5/engine").json()
    assert body["refusals"] == ["no strategy is at the paper/production stage"]

    cleared(["s1"])
    body = client.get("/mt5/engine").json()
    assert body["would_start"] is True
    assert body["refusals"] == []


def test_status_requires_runtime_evidence_before_claiming_it_would_start(
        client, cleared, monkeypatch):
    from operations import launch

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared(["s1"])
    monkeypatch.setattr(
        launch, "collect_mt5_runtime_checks",
        lambda **kwargs: [{
            "id": "mt5_challenge_baseline",
            "ok": False,
            "detail": "a trusted opening baseline is required",
        }])

    body = client.get("/mt5/engine").json()

    assert body["would_start"] is False
    assert body["launch_checks"][0]["id"] == "mt5_challenge_baseline"
    assert "mt5_challenge_baseline" in body["refusals"][0]


def test_the_status_names_the_quarantined_strategies_and_their_reason(
        client, cleared, quarantined, monkeypatch):
    """A refusal the operator cannot act on is a desk that stays silent.

    "no strategy is at the paper/production stage" is true but not
    actionable: the operator needs the strategy id and the reason it was
    pulled out of the market.
    """
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared([])
    quarantined([{"strategy_id": "btcusd:ict_liquidity_sweep_reversal:v7",
                  "reason": "revalidation_failed"}])
    body = client.get("/mt5/engine").json()
    assert body["would_start"] is False
    assert body["quarantined"][0]["strategy_id"] == (
        "btcusd:ict_liquidity_sweep_reversal:v7")
    assert body["quarantined"][0]["reason"] == "revalidation_failed"
    assert ("quarantined: btcusd:ict_liquidity_sweep_reversal:v7 "
            "(revalidation_failed)") in body["refusals"]


# -- the refusals ---------------------------------------------------------

def test_start_is_refused_while_the_flag_is_off(client, cleared, stub_live_start):
    cleared(["s1"])
    resp = client.post("/mt5/engine/start",
                       json={"account_id": "test-account", "interval": 30})
    assert resp.status_code == 403
    assert "MT5_LIVE_TRADING" in resp.json()["detail"]
    assert "called" not in stub_live_start, "the engine must not be reached"


def test_start_requires_an_account_id(client):
    response = client.post("/mt5/engine/start", json={"interval": 30})
    assert response.status_code == 400
    assert response.json()["detail"] == "account_id is required"


def test_start_refuses_without_saved_account_authorization(
        client, cleared, stub_live_start, monkeypatch):
    from accounts.live_authorization import (
        LiveAuthorizationError,
        account_live_authorizations,
    )

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared(["s1"])

    def refuse(*args, **kwargs):
        raise LiveAuthorizationError(
            "account_live_authorization_required",
            "explicit live authorization is required", 403)

    monkeypatch.setattr(
        account_live_authorizations, "require_for_start",
        refuse,
    )

    response = client.post(
        "/mt5/engine/start",
        json={"account_id": "test-account", "interval": 30},
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == (
        "account_live_authorization_required")
    assert "called" not in stub_live_start


def test_start_is_refused_when_nothing_is_promotion_cleared(
        client, cleared, stub_live_start, monkeypatch):
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared([])
    resp = client.post("/mt5/engine/start",
                       json={"account_id": "test-account", "interval": 30})
    assert resp.status_code == 403
    assert "paper/production" in resp.json()["detail"]
    assert "called" not in stub_live_start


def test_a_validated_but_unpromoted_strategy_still_cannot_trade(
        client, cleared, stub_live_start, monkeypatch):
    """Armed and tested is still not the same as promoted."""
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared([])
    resp = client.post("/mt5/engine/start",
                       json={"account_id": "test-account", "interval": 30})
    assert resp.status_code == 403
    assert "called" not in stub_live_start


def test_start_proceeds_when_both_gates_are_open(client, cleared, stub_live_start,
                                                 monkeypatch):
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared(["s1", "s2"])
    _pass_launch_evidence(monkeypatch)
    resp = client.post("/mt5/engine/start",
                       json={"account_id": "test-account", "interval": 45})
    assert resp.status_code == 200
    body = resp.json()
    assert body["started"] is True
    assert body["live"] is True
    assert body["promotion_cleared"] == ["s1", "s2"]
    assert stub_live_start["interval"] == 45.0


def test_live_start_accepts_explicit_symbol_list(client, cleared,
                                                 stub_live_start,
                                                 monkeypatch):
    from operations.live_engine import live_engine

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared(["s1"])
    _pass_launch_evidence(monkeypatch)
    configured = {}
    monkeypatch.setattr(
        live_engine,
        "configure_symbols",
        lambda symbols: configured.update(symbols=list(symbols)) or list(symbols),
    )

    resp = client.post(
        "/mt5/engine/start",
        json={"account_id": "test-account", "interval": 30,
              "symbols": ["EURUSD", "BTCUSD", "ETHUSD"]},
    )

    assert resp.status_code == 200
    assert configured["symbols"] == ["EURUSD", "BTCUSD", "ETHUSD"]


def test_a_refusal_from_the_engine_is_reported_not_swallowed(
        client, cleared, stub_live_start, monkeypatch):
    """The engine re-checks its own gates, so its refusal is the real answer."""
    from operations.live_engine import live_engine

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared(["s1"])
    _pass_launch_evidence(monkeypatch)
    monkeypatch.setattr(live_engine, "start", lambda interval=30.0: False)
    monkeypatch.setattr(live_engine, "status",
                        lambda: {"running": False, "errors": ["no promotion-cleared strategy"]})
    resp = client.post("/mt5/engine/start",
                       json={"account_id": "test-account", "interval": 30})
    assert resp.status_code == 409
    assert "no promotion-cleared strategy" in resp.json()["detail"]


# -- one account, one desk ----------------------------------------------

def test_starting_paper_refuses_while_a_live_desk_runs(client, monkeypatch):
    """A routine re-assert must never silently kill the live engine.

    2026-11-24: the Host's rails re-started the paper desk after every
    phantom backend restart, and the paper route stopped the live engine
    each time. The route now refuses (409); the desk switch is explicit.
    """
    from operations.live_engine import live_engine, paper_engine

    stopped = {"live": False}

    monkeypatch.setattr(live_engine, "status", lambda: {"running": True})
    monkeypatch.setattr(live_engine, "stop",
                        lambda *a, **k: stopped.update(live=True))
    monkeypatch.setattr(paper_engine, "status",
                        lambda: {"running": False, "paper": True})

    resp = client.post("/paper/engine/start", json={"interval": 3600})
    assert resp.status_code == 409
    assert stopped["live"] is False, "the live desk must keep running"


def test_starting_paper_with_force_switches_desks_explicitly(
        client, monkeypatch):
    """force=true is the deliberate desk switch; nothing else may do it."""
    from operations.live_engine import live_engine, paper_engine

    stopped = {"live": False}
    monkeypatch.setattr(live_engine, "status", lambda: {"running": True})
    monkeypatch.setattr(live_engine, "stop",
                        lambda *a, **k: stopped.update(live=True))
    monkeypatch.setattr(paper_engine, "status",
                        lambda: {"running": False, "paper": True})
    monkeypatch.setattr(paper_engine, "start", lambda interval=30.0: True)

    resp = client.post("/paper/engine/start",
                       json={"interval": 3600, "force": True})
    assert resp.status_code == 200
    assert stopped["live"] is True


def test_starting_paper_is_a_noop_when_it_already_runs(client, monkeypatch):
    """A re-assert of a running paper desk touches nothing at all."""
    from operations.live_engine import live_engine, paper_engine

    monkeypatch.setattr(live_engine, "status", lambda: {"running": False})
    monkeypatch.setattr(paper_engine, "status",
                        lambda: {"running": True, "paper": True,
                                 "symbols": ["XAUUSD"]})

    resp = client.post("/paper/engine/start", json={"interval": 3600})
    assert resp.status_code == 200
    assert resp.json()["started"] is True


def test_a_successful_start_clears_the_stop_record(tmp_path, monkeypatch):
    """An operator stop undone by a manual start must not block supervision.

    The record answers "why is it stopped NOW"; once the engine runs again
    it is stale, and a later silent death must not be misread as the old
    operator stop.
    """
    from execution.mt5_adapter import mt5_adapter

    import operations.live_engine as le

    paper_engine = le.paper_engine
    monkeypatch.setattr(le, "_stop_record_path",
                        lambda: tmp_path / "engine_last_stop.json")
    monkeypatch.setattr(mt5_adapter, "connect", lambda: True)
    monkeypatch.setattr(paper_engine, "cycle", lambda: 0)
    monkeypatch.setattr(paper_engine, "_reconcile", lambda: None)

    paper_engine.stop(reason="operator stop via API",
                      caller="api:/mt5/engine/stop")
    assert (tmp_path / "engine_last_stop.json").exists()

    assert paper_engine.start() is True
    assert paper_engine._last_stop is None
    assert not (tmp_path / "engine_last_stop.json").exists()
    assert paper_engine.status()["last_stop"] is None

    paper_engine.stop()


def test_a_refused_restart_never_stops_a_running_live_desk():
    """A start attempt whose checks fail must refuse, not kill the loop.

    2026-11-24: the alive-branch called self.stop() on every refusal, so a
    re-start with a transiently-red check killed the running engine.
    """
    import threading

    from operations.live_engine import LiveEngine

    keep_running = threading.Event()
    engine = LiveEngine.__new__(LiveEngine)
    engine._paper = False
    engine._errors = []
    thread = threading.Thread(target=keep_running.wait, daemon=True)
    thread.start()
    engine._thread = thread
    try:
        assert engine.start() is False
        assert thread.is_alive(), "a refused re-start must not stop the loop"
    finally:
        keep_running.set()
        thread.join(timeout=5)


def test_stop_records_its_reason_and_caller(tmp_path, monkeypatch):
    """The last stop must be readable after the fact, without the log."""
    import json
    import threading
    from types import SimpleNamespace

    import operations.live_engine as le

    monkeypatch.setattr(le, "_stop_record_path",
                        lambda: tmp_path / "engine_last_stop.json")
    engine = le.LiveEngine.__new__(le.LiveEngine)
    engine._cycles = 7
    engine._thread = None
    engine._stop = threading.Event()
    engine._adapter = SimpleNamespace(
        disconnect=lambda: None, status=lambda: {})
    engine._last_stop = None
    engine._last_error = None
    engine._symbols = ["XAUUSD"]
    engine._timeframe = "M15"
    engine._htf_timeframe = "H1"
    engine._paper = False
    engine._account_id = "test"
    engine._errors = []

    engine.stop(reason="operator stop via API",
                caller="api:/mt5/engine/stop")

    record = engine._last_stop
    assert record["reason"] == "operator stop via API"
    assert record["caller"] == "api:/mt5/engine/stop"
    assert record["cycles"] == 7
    assert record["was_running"] is False
    on_disk = json.loads((tmp_path / "engine_last_stop.json").read_text())
    assert on_disk == record
    assert engine.status()["last_stop"] == record


def test_starting_live_stops_a_running_paper_desk(client, cleared, stub_live_start,
                                                  monkeypatch):
    from operations.live_engine import paper_engine

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared(["s1"])
    _pass_launch_evidence(monkeypatch)
    stopped = {"paper": False}
    monkeypatch.setattr(paper_engine, "status", lambda: {"running": True, "paper": True})
    monkeypatch.setattr(paper_engine, "stop", lambda: stopped.update(paper=True))

    resp = client.post("/mt5/engine/start",
                       json={"account_id": "test-account", "interval": 30})
    assert resp.status_code == 200
    assert stopped["paper"] is True, "paper desk was left running alongside live"


def test_static_launch_refusal_does_not_stop_the_paper_desk(
        client, cleared, stub_live_start, monkeypatch):
    from operations import launch
    from operations.live_engine import paper_engine

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    cleared(["s1"])
    monkeypatch.setattr(
        launch, "collect_mt5_runtime_checks",
        lambda **kwargs: [{
            "id": "mt5_challenge_baseline",
            "ok": False,
            "detail": "opening baseline is missing",
        }])
    stopped = []
    monkeypatch.setattr(paper_engine, "status", lambda: {"running": True})
    monkeypatch.setattr(paper_engine, "stop", lambda: stopped.append(True))

    resp = client.post("/mt5/engine/start",
                       json={"account_id": "test-account", "interval": 30})

    assert resp.status_code == 403
    assert "mt5_challenge_baseline" in resp.json()["detail"]
    assert stopped == []
    assert "called" not in stub_live_start


# -- the boot path --------------------------------------------------------

def test_the_boot_script_has_no_way_to_arm_a_venue(monkeypatch):
    """A scheduled task must not be a back door around the arm flag.

    `ensure_backend.py` re-asserts the paper desk and the CEX paper feed after
    every reboot; it must never carry a payload or flag that can arm live MT5.
    """
    import inspect

    import scripts.ensure_backend as eb

    source = inspect.getsource(eb)
    for forbidden in ("MT5_LIVE_TRADING", "/mt5/engine/start", "MT5_LIVE_ALLOWED"):
        assert forbidden not in source, (
            f"the boot script must not be able to arm live trading via {forbidden!r}")

    calls = []

    def fake_post(url, payload=None, timeout=30.0):
        calls.append((url, payload))
        return 200, {"started": True, "status": {"paper": True}}

    monkeypatch.setattr(eb, "http_post", fake_post)
    eb.start_paper_watch(port=8000, interval=30)
    assert calls[0][0].endswith("/paper/engine/start")
