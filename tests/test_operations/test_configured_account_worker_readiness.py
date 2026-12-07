"""The configured account routes to its worker when it has one (2026-12-04).

After MT5_LOGIN was re-pointed 1394844 -> 1556265, the backend treated
1556265 as the legacy singleton account: managed_account_row() returned
None for the configured account, and live_engine_readiness() fell
through to the in-process singleton (stopped, can never start), while
the worker (:8100) was running with all launch checks green. A
configured account WITH a live worker engine must now be treated as
managed (proxy to the worker) in readiness AND in the start/stop/revoke
branching; a configured account with NO worker keeps the singleton
fallback. The bare GET /mt5/engine (no account_id) still reports the
singleton: the Host's backend-restart gate reads it to decide whether
the engine lives inside the backend process, and a worker engine does
not. No real MT5 terminal, no live backend, no live database.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

sys.path.insert(0, ".")

import core.config as config_mod  # noqa: E402
from accounts.live_authorization import (  # noqa: E402
    AccountLiveAuthorizationService,
    account_live_authorizations,
)
from execution.worker_client import WorkerClient, WorkerError  # noqa: E402
from operations import live_engine as live_engine_mod  # noqa: E402
from operations.live_engine import (  # noqa: E402
    clear_engine_registry,
    live_engine,
    managed_account_row,
    register_engine,
    registered_engines,
)

# Resolved via getattr (not imported) so this module still collects on
# the pre-fix code: the predicate tests then FAIL (None is not
# callable) instead of failing collection, which is what the
# fail-before proof needs. The production import in the fix is a
# normal direct import; this indirection exists only in the tests.
has_live_worker_engine = getattr(
    live_engine_mod, "has_live_worker_engine", None)

CONFIGURED_ID = "c5739f2850b645cf8970d36c670fc360"
CONFIGURED_ROW = {"account_id": CONFIGURED_ID, "venue_login": "1556265",
                  "venue_server": "FTTrading-Server", "status": "active",
                  "owner_user_id": "test-owner"}
NOVEMBER_ID = "2d66b964819943988a249bb9efa5e85e"
NOVEMBER_ROW = {"account_id": NOVEMBER_ID, "venue_login": "1394844",
                "venue_server": "FTTrading-Server", "status": "active",
                "owner_user_id": "test-owner"}
SECOND_ID = "59198dfd6c9d46c0b20b506af18bd559"
SECOND_ROW = {"account_id": SECOND_ID, "venue_login": "1848210",
              "venue_server": "FTTrading-Server", "status": "active",
              "owner_user_id": "21787a12-78d8-44da-8af9-f88db8eefa83"}
WORKER_ENDPOINT = "http://127.0.0.1:8100"
WORKER_READINESS = {
    "ok": True, "account_id": CONFIGURED_ID, "armed": True,
    "arm_flag": "MT5_LIVE_TRADING",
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
# The singleton's status, made recognisable: its adapter login is the
# old configured account (1394844), never the worker's 1556265.
SINGLETON_STATUS = {"running": False, "connected": False,
                    "available": False, "login": "1394844",
                    "server": "FTTrading-Server",
                    "account_id": NOVEMBER_ID, "symbols": []}


@pytest.fixture()
def api_client():
    from fastapi.testclient import TestClient
    from operations.api import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean_engine_registry():
    saved = registered_engines()
    clear_engine_registry()
    yield
    clear_engine_registry()
    for engine in saved.values():
        register_engine(engine)


@pytest.fixture(autouse=True)
def _api_guards(monkeypatch):
    """Keep route tests independent of auth and the live registry."""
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
    monkeypatch.setattr("operations.live_engine.promotion_cleared_strategies",
                        lambda venue="mt5": ["s1"])
    monkeypatch.setattr("operations.live_engine.quarantined_strategies",
                        lambda: [])
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    from operations import launch
    monkeypatch.setattr(launch, "collect_mt5_runtime_checks",
                        lambda **kwargs: [])


class _Registry:
    """A stub AccountRegistryRepository serving fixed rows."""

    def __init__(self, rows):
        self._rows = rows

    def get(self, account_id):
        row = self._rows.get(account_id)
        return dict(row) if row else None


def _stub_registry(monkeypatch, rows):
    monkeypatch.setattr(
        "persistence.repositories_accounts.AccountRegistryRepository",
        lambda: _Registry(rows))
    monkeypatch.setattr(
        "accounts.isolation.AccountRegistryRepository",
        lambda: _Registry(rows))


@pytest.fixture()
def configured_settings(monkeypatch):
    """MT5_LOGIN names 1556265: the re-pointed configured account."""
    base = config_mod.settings
    monkeypatch.setattr(
        config_mod, "settings",
        replace(base, mt5=replace(
            base.mt5, login=1556265, server="FTTrading-Server")))


@pytest.fixture()
def november_settings(monkeypatch):
    """MT5_LOGIN names 1394844: the pre-re-point configured account."""
    base = config_mod.settings
    monkeypatch.setattr(
        config_mod, "settings",
        replace(base, mt5=replace(
            base.mt5, login=1394844, server="FTTrading-Server")))


@pytest.fixture()
def worker_runtime(monkeypatch):
    """A recorded, routable worker for every id asked about."""
    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime",
        lambda self, account_id: {
            "account_id": account_id, "known_connection": True,
            "pid": 5888, "port": 8100, "status": "connected",
            "process_alive": True})


@pytest.fixture()
def no_worker_runtime(monkeypatch):
    """No worker recorded for any id."""
    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime",
        lambda self, account_id: {
            "account_id": account_id, "known_connection": False})


@pytest.fixture()
def worker(monkeypatch):
    """A stub worker behind endpoint_for: record calls, answer canned."""
    calls = {"status": 0, "starts": [], "stops": []}
    readiness = {"payload": dict(WORKER_READINESS)}
    start_result = {"payload": {
        "ok": True, "started": True, "account_id": CONFIGURED_ID,
        "engine_status": dict(WORKER_READINESS["status"])}}
    stop_result = {"payload": {
        "ok": True, "stopped": True, "account_id": CONFIGURED_ID,
        "engine_status": dict(WORKER_READINESS["status"])}}

    monkeypatch.setattr("execution.worker_client.endpoint_for",
                        lambda account_id: WORKER_ENDPOINT)

    def _status(self):
        calls["status"] += 1
        return dict(readiness["payload"])

    def _start(self, interval=30.0):
        calls["starts"].append(interval)
        return dict(start_result["payload"])

    def _stop(self, reason="", caller=""):
        calls["stops"].append((reason, caller))
        return dict(stop_result["payload"])

    monkeypatch.setattr(WorkerClient, "engine_status", _status)
    monkeypatch.setattr(WorkerClient, "engine_start", _start)
    monkeypatch.setattr(WorkerClient, "engine_stop", _stop)
    return {"calls": calls, "readiness": readiness,
            "start_result": start_result, "stop_result": stop_result}


@pytest.fixture()
def singleton_spy(monkeypatch):
    """The singleton's start/stop/status, recording instead of acting."""
    seen = {"starts": [], "stops": []}
    monkeypatch.setattr(
        live_engine, "start",
        lambda interval=30.0: seen["starts"].append(interval) or True)
    monkeypatch.setattr(
        live_engine, "stop",
        lambda **kwargs: seen["stops"].append(kwargs))
    monkeypatch.setattr(live_engine, "status",
                        lambda: dict(SINGLETON_STATUS))
    return seen


# ----------------------------------------------------------------------
# The predicate itself
# ----------------------------------------------------------------------

def test_has_live_worker_engine_true_when_recorded(
        configured_settings, worker_runtime):
    assert has_live_worker_engine(CONFIGURED_ID) is True


def test_has_live_worker_engine_false_without_a_recorded_runtime(
        configured_settings, no_worker_runtime):
    assert has_live_worker_engine(CONFIGURED_ID) is False


def test_has_live_worker_engine_false_for_an_empty_id():
    assert has_live_worker_engine("") is False


def test_has_live_worker_engine_false_when_the_runtime_is_unreadable(
        configured_settings, monkeypatch):
    def _raise(self, account_id):
        raise RuntimeError("state file unreadable")

    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime", _raise)
    assert has_live_worker_engine(CONFIGURED_ID) is False


def test_has_live_worker_engine_true_for_a_recorded_but_broken_worker(
        configured_settings, monkeypatch):
    # A dead process is still a recorded worker: the proxied call
    # reports it as an unreachable red gate instead of grading the
    # singleton.
    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime",
        lambda self, account_id: {
            "account_id": account_id, "known_connection": True,
            "pid": 5888, "port": 8100, "status": "failed",
            "process_alive": False})
    assert has_live_worker_engine(CONFIGURED_ID) is True


# ----------------------------------------------------------------------
# managed_account_row with the real function (no stubbed row)
# ----------------------------------------------------------------------

def test_configured_with_worker_is_managed(
        configured_settings, worker_runtime, monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    row = managed_account_row(CONFIGURED_ID)
    assert row is not None
    assert row["venue_login"] == "1556265"


def test_configured_without_worker_is_not_managed(
        configured_settings, no_worker_runtime, monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    assert managed_account_row(CONFIGURED_ID) is None


def test_non_configured_managed_is_managed_with_or_without_a_worker(
        configured_settings, worker_runtime, no_worker_runtime, monkeypatch):
    # 1848210 is not the configured account: the worker check never
    # applies to it. (Both runtime fixtures are requested; the second
    # one wins for this test -- the no-worker one -- which is the
    # stronger assertion: managed even with no worker recorded.)
    _stub_registry(monkeypatch, {SECOND_ID: SECOND_ROW})
    row = managed_account_row(SECOND_ID)
    assert row is not None
    assert row["venue_login"] == "1848210"


def test_unknown_id_is_not_managed(
        configured_settings, worker_runtime, monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    assert managed_account_row("no-such-account") is None


# ----------------------------------------------------------------------
# GET /mt5/engine
# ----------------------------------------------------------------------

def test_configured_with_worker_readiness_comes_from_the_worker(
        api_client, configured_settings, worker_runtime, worker,
        singleton_spy, monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    body = api_client.get("/mt5/engine",
                          params={"account_id": CONFIGURED_ID}).json()

    assert body["would_start"] is True
    assert body["status"]["login"] == "1556265"
    assert body["status"]["symbols"] == ["BTCUSD"]
    assert worker["calls"]["status"] == 1
    assert singleton_spy["starts"] == []
    assert singleton_spy["stops"] == []


def test_configured_without_worker_readiness_comes_from_the_singleton(
        api_client, configured_settings, no_worker_runtime, worker,
        singleton_spy, monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    monkeypatch.setattr("execution.worker_client.endpoint_for",
                        lambda account_id: None)
    body = api_client.get("/mt5/engine",
                          params={"account_id": CONFIGURED_ID}).json()

    assert body["status"]["login"] == "1394844"
    assert worker["calls"]["status"] == 0


def test_recorded_but_broken_worker_is_a_red_gate_not_the_singleton(
        api_client, configured_settings, worker, singleton_spy,
        monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime",
        lambda self, account_id: {
            "account_id": account_id, "known_connection": True,
            "pid": 5888, "port": 8100, "status": "failed",
            "process_alive": False})

    def _raise(account_id):
        raise WorkerError("worker is not routable (status=failed)")

    monkeypatch.setattr("execution.worker_client.endpoint_for", _raise)
    body = api_client.get("/mt5/engine",
                          params={"account_id": CONFIGURED_ID}).json()

    assert body["would_start"] is False
    assert any("worker engine state unavailable" in r
               for r in body["refusals"])
    assert worker["calls"]["status"] == 0
    assert body["status"]["login"] == "1556265"


def test_managed_non_configured_readiness_is_unchanged(
        api_client, configured_settings, worker_runtime, worker,
        singleton_spy, monkeypatch):
    _stub_registry(monkeypatch, {SECOND_ID: SECOND_ROW})
    body = api_client.get("/mt5/engine",
                          params={"account_id": SECOND_ID}).json()

    assert body["would_start"] is True
    assert worker["calls"]["status"] == 1
    assert singleton_spy["starts"] == []
    assert singleton_spy["stops"] == []


def test_worker_view_wins_over_the_locally_registered_singleton(
        api_client, configured_settings, worker_runtime, worker,
        singleton_spy, monkeypatch):
    # The singleton is registered under the configured account's id
    # (its adapter resolves the registry id for the configured login),
    # so the old get_engine-first order shadowed the worker. The
    # managed check must come first.
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    shadow = SimpleNamespace(account_id=CONFIGURED_ID,
                             status=lambda: dict(SINGLETON_STATUS))
    register_engine(shadow)
    body = api_client.get("/mt5/engine",
                          params={"account_id": CONFIGURED_ID}).json()

    assert body["would_start"] is True
    assert body["status"]["login"] == "1556265"
    assert worker["calls"]["status"] == 1


def test_bare_readiness_still_reports_the_singleton(
        api_client, configured_settings, worker_runtime, worker,
        singleton_spy, monkeypatch):
    # No account_id: the Host's backend-restart gate reads this to
    # decide whether the engine lives inside the backend process.
    # A worker engine does not, so the bare endpoint must keep
    # reporting the singleton even for a configured account with a
    # worker.
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    body = api_client.get("/mt5/engine").json()

    assert body["status"]["login"] == "1394844"
    assert worker["calls"]["status"] == 0


# ----------------------------------------------------------------------
# 1394844 as the configured account (the pre-re-point state)
# ----------------------------------------------------------------------

def test_november_as_configured_without_worker_still_uses_the_singleton(
        api_client, november_settings, no_worker_runtime, worker,
        singleton_spy, monkeypatch):
    _stub_registry(monkeypatch, {NOVEMBER_ID: NOVEMBER_ROW})
    monkeypatch.setattr("execution.worker_client.endpoint_for",
                        lambda account_id: None)
    body = api_client.get("/mt5/engine",
                          params={"account_id": NOVEMBER_ID}).json()

    assert body["status"]["login"] == "1394844"
    assert worker["calls"]["status"] == 0

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": NOVEMBER_ID, "interval": 30})
    assert resp.status_code == 200, resp.text
    assert singleton_spy["starts"] == [30.0]
    assert worker["calls"]["starts"] == []


# ----------------------------------------------------------------------
# POST /mt5/engine/start|stop and the revoke path
# ----------------------------------------------------------------------

def test_configured_with_worker_start_goes_to_the_worker(
        api_client, configured_settings, worker_runtime, worker,
        singleton_spy, monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": CONFIGURED_ID, "interval": 30})

    assert resp.status_code == 200, resp.text
    assert resp.json()["worker_engine"] is True
    assert worker["calls"]["starts"] == [30.0]
    assert singleton_spy["starts"] == []


def test_configured_with_worker_stop_goes_to_the_worker(
        api_client, configured_settings, worker_runtime, worker,
        singleton_spy, monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    resp = api_client.post("/mt5/engine/stop",
                           json={"account_id": CONFIGURED_ID})

    assert resp.status_code == 200, resp.text
    assert resp.json()["was_running"] is True
    assert worker["calls"]["stops"] == [
        ("operator stop via API", "api:/mt5/engine/stop")]
    assert singleton_spy["stops"] == []


def test_configured_with_worker_revoke_stops_the_worker(
        configured_settings, worker_runtime, worker, monkeypatch):
    _stub_registry(monkeypatch, {CONFIGURED_ID: CONFIGURED_ROW})
    assert AccountLiveAuthorizationService._stop_account_engine(
        CONFIGURED_ID) is True
    assert worker["calls"]["stops"] == [
        ("live authorization revoked",
         "accounts/live_authorization.py:revoke")]
