"""The backend engine routes resolve per account (Phase 3).

`POST /mt5/engine/start`, `POST /mt5/engine/stop` and
`GET /mt5/engine` branch for a managed account to its worker --
the singleton is never touched for that account -- while the
configured/unknown account keeps the pre-existing singleton path.
The revoke path stops a worker-hosted engine through its worker
and refuses (409) when a live-but-unreachable worker may still be
running one. No real MT5 terminal, no live backend, no live database.
"""
from __future__ import annotations

import sys

import pytest

sys.path.insert(0, ".")

from accounts.live_authorization import (  # noqa: E402
    LiveAuthorizationError,
    AccountLiveAuthorizationService,
    account_live_authorizations,
)
from execution.worker_client import WorkerClient, WorkerError  # noqa: E402
from operations.api import (  # noqa: E402
    _account_risk_policy_access as _real_account_risk_policy_access,
)
from operations.live_engine import (  # noqa: E402
    clear_engine_registry,
    live_engine,
    register_engine,
    registered_engines,
)

MANAGED_ID = "c5739f2850b645cf8970d36c670fc360"
MANAGED_ROW = {"account_id": MANAGED_ID, "venue_login": "1556265",
               "venue_server": "FTTrading-Server", "status": "active",
               "owner_user_id": "test-owner"}
WORKER_ENDPOINT = "http://127.0.0.1:8100"
WORKER_READINESS = {
    "ok": True, "account_id": MANAGED_ID, "armed": True,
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


@pytest.fixture()
def managed(monkeypatch):
    """The managed row exists for MANAGED_ID and nothing else.

    The row carries its recorded owner and the isolation registry
    agrees with it: since the owner-principal admission, the managed
    start resolves its principal from the row, so a row without an
    owner is refused as unowned (fail-closed) instead of starting.
    `_Registry` is defined with the principal tests below.
    """
    monkeypatch.setattr(
        "operations.live_engine.managed_account_row",
        lambda account_id: dict(MANAGED_ROW)
        if account_id == MANAGED_ID else None)
    monkeypatch.setattr(
        "accounts.isolation.AccountRegistryRepository",
        lambda: _Registry({MANAGED_ID: MANAGED_ROW}))
    return MANAGED_ROW


@pytest.fixture()
def worker(monkeypatch):
    """A stub worker behind endpoint_for: record calls, answer canned."""
    calls = {"status": 0, "starts": [], "stops": []}
    readiness = {"payload": dict(WORKER_READINESS)}
    start_result = {"payload": {
        "ok": True, "started": True, "account_id": MANAGED_ID,
        "engine_status": dict(WORKER_READINESS["status"])}}
    stop_result = {"payload": {
        "ok": True, "stopped": True, "account_id": MANAGED_ID,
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
    """The singleton's start/stop, recording instead of acting."""
    seen = {"starts": [], "stops": []}
    monkeypatch.setattr(
        live_engine, "start",
        lambda interval=30.0: seen["starts"].append(interval) or True)
    monkeypatch.setattr(
        live_engine, "stop",
        lambda **kwargs: seen["stops"].append(kwargs))
    monkeypatch.setattr(live_engine, "status",
                        lambda: {"running": False, "paper": False,
                                 "symbols": ["XAUUSD"],
                                 "account_id": "account-id"})
    return seen


# ----------------------------------------------------------------------
# POST /mt5/engine/start
# ----------------------------------------------------------------------

def test_managed_start_goes_to_the_worker_not_the_singleton(
        api_client, managed, worker, singleton_spy):
    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": MANAGED_ID, "interval": 30})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["worker_engine"] is True
    assert body["account_id"] == MANAGED_ID
    assert body["started"] is True
    assert worker["calls"]["starts"] == [30.0]
    assert singleton_spy["starts"] == [], "the singleton never starts"


def test_managed_start_refuses_a_symbols_payload(
        api_client, managed, worker, singleton_spy):
    resp = api_client.post(
        "/mt5/engine/start",
        json={"account_id": MANAGED_ID, "symbols": ["BTCUSD"]})

    assert resp.status_code == 400, resp.text
    assert worker["calls"]["starts"] == []
    assert singleton_spy["starts"] == []


def test_managed_start_refuses_a_red_worker_gate(
        api_client, managed, worker, singleton_spy, monkeypatch):
    # The refusal is logged with the account id and the named blockers
    # (2026-12-03: six auto-start refusals left no reason anywhere --
    # the backend log is where the reason must land, since the Host
    # discards the response body).
    seen = {"warnings": []}

    class _Log:
        def warning(self, msg, *args):
            seen["warnings"].append(msg % args if args else msg)

        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.setattr("operations.api.log", _Log())
    worker["readiness"]["payload"] = dict(WORKER_READINESS)
    worker["readiness"]["payload"]["would_start"] = False
    worker["readiness"]["payload"]["refusals"] = [
        "no strategy is at the paper/production stage"]

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": MANAGED_ID})

    assert resp.status_code == 403, resp.text
    assert "no strategy is at the paper/production stage" in resp.text
    assert worker["calls"]["starts"] == []
    assert singleton_spy["starts"] == []
    assert any(MANAGED_ID in w and
               "no strategy is at the paper/production stage" in w
               for w in seen["warnings"]), seen["warnings"]


def test_managed_start_is_503_when_the_worker_is_unreachable(
        api_client, managed, worker, singleton_spy, monkeypatch):
    # Same logging check as the red-gate test: the 503 names the
    # missing worker in the backend log, not just in the response.
    seen = {"warnings": []}

    class _Log:
        def warning(self, msg, *args):
            seen["warnings"].append(msg % args if args else msg)

        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.setattr("operations.api.log", _Log())
    monkeypatch.setattr("execution.worker_client.endpoint_for",
                        lambda account_id: None)

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": MANAGED_ID})

    assert resp.status_code == 503, resp.text
    assert worker["calls"]["starts"] == []
    assert singleton_spy["starts"] == []
    assert any(MANAGED_ID in w and "no worker recorded" in w
               for w in seen["warnings"]), seen["warnings"]


def test_managed_start_refusal_from_the_worker_is_409(
        api_client, managed, worker, singleton_spy):
    worker["start_result"]["payload"] = {
        "ok": False, "error": "live engine refused to start",
        "errors": ["launch check failed"],
        "engine_status": dict(WORKER_READINESS["status"])}

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": MANAGED_ID})

    assert resp.status_code == 409, resp.text
    assert singleton_spy["starts"] == []


def test_configured_account_still_uses_the_singleton(
        api_client, managed, worker, singleton_spy):
    """An id with no managed row keeps the pre-existing path."""
    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": "test-account",
                                 "interval": 30})

    assert resp.status_code == 200, resp.text
    assert singleton_spy["starts"] == [30.0]
    assert worker["calls"]["starts"] == []
    assert resp.json()["account_id"] == "test-account"


# ----------------------------------------------------------------------
# The managed-start principal (2026-12-03): the route's ownership gate
# runs as the backend process's primary owner, so it refused every
# managed account that was not the primary owner's -- 1848210 (n.abohindy)
# could never start although its grant was recorded. For a managed
# account the principal is the row's recorded owner; the grant still
# gates the start downstream (require_for_start). These tests use the
# real device ids for the incident account and its owner.
# ----------------------------------------------------------------------

SECOND_OWNER_ID = "21787a12-78d8-44da-8af9-f88db8eefa83"
SECOND_MANAGED_ID = "59198dfd6c9d46c0b20b506af18bd559"
SECOND_MANAGED_ROW = {
    "account_id": SECOND_MANAGED_ID, "venue_login": "1848210",
    "venue_server": "FTTrading-Server", "status": "active",
    "owner_user_id": SECOND_OWNER_ID}
NON_MANAGED_ID = "non-managed-second-owner"


class _Registry:
    """A stub AccountRegistryRepository serving fixed rows."""

    def __init__(self, rows):
        self._rows = rows

    def get(self, account_id):
        row = self._rows.get(account_id)
        return dict(row) if row else None


def _second_owner_setup(monkeypatch, managed_row):
    """The managed row and the isolation registry agree on the owner."""
    monkeypatch.setattr(
        "operations.live_engine.managed_account_row",
        lambda account_id: dict(managed_row)
        if account_id == managed_row["account_id"] else None)
    monkeypatch.setattr(
        "accounts.isolation.AccountRegistryRepository",
        lambda: _Registry({managed_row["account_id"]: managed_row}))


def test_managed_start_runs_as_the_second_owner_with_a_grant(
        api_client, worker, singleton_spy, monkeypatch):
    _second_owner_setup(monkeypatch, SECOND_MANAGED_ROW)
    seen = {}
    monkeypatch.setattr(
        account_live_authorizations, "require_for_start",
        lambda account_id, owner_user_id, **kwargs: seen.setdefault(
            "owner_user_id", owner_user_id))

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": SECOND_MANAGED_ID,
                                 "interval": 30})

    assert resp.status_code == 200, resp.text
    # The start runs as the account's recorded owner, not the backend
    # process's primary owner -- that is the admission. (The owner's
    # CAN_TRADE itself is _guard's job, stubbed no-op by the fixture.)
    assert seen["owner_user_id"] == SECOND_OWNER_ID
    assert worker["calls"]["starts"] == [30.0]
    assert singleton_spy["starts"] == [], "the singleton never starts"


def test_managed_start_still_refuses_a_second_owner_without_a_grant(
        api_client, worker, singleton_spy, monkeypatch):
    _second_owner_setup(monkeypatch, SECOND_MANAGED_ROW)

    def _refuse(*args, **kwargs):
        raise LiveAuthorizationError(
            "account_live_authorization_required",
            "explicit live authorization is required for this account", 403)

    monkeypatch.setattr(
        account_live_authorizations, "require_for_start", _refuse)

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": SECOND_MANAGED_ID})

    assert resp.status_code == 403, resp.text
    assert "live authorization is required" in resp.text
    assert worker["calls"]["starts"] == []
    assert singleton_spy["starts"] == []


def test_non_managed_start_still_refuses_a_second_owners_account(
        api_client, worker, singleton_spy, monkeypatch):
    # Not a managed account: the route keeps the primary-owner gate, so
    # the backend process's principal still cannot aim its authority at
    # another user's account. The real gate runs here (not the autouse
    # stub) with a stubbed registry row owned by the second owner.
    monkeypatch.setattr("operations.live_engine.managed_account_row",
                        lambda account_id: None)
    monkeypatch.setattr(
        "accounts.isolation.AccountRegistryRepository",
        lambda: _Registry({NON_MANAGED_ID: {
            "account_id": NON_MANAGED_ID, "venue_login": "9999999",
            "venue_server": "FTTrading-Server", "status": "active",
            "owner_user_id": SECOND_OWNER_ID}}))
    monkeypatch.setattr("operations.api._account_risk_policy_access",
                        _real_account_risk_policy_access)
    monkeypatch.setattr("operations.api.owner_scope",
                        lambda: "primary-owner")

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": NON_MANAGED_ID})

    assert resp.status_code == 403, resp.text
    assert "not_owner" in resp.text
    assert worker["calls"]["starts"] == []
    assert singleton_spy["starts"] == []


# ----------------------------------------------------------------------
# POST /mt5/engine/stop
# ----------------------------------------------------------------------

def test_managed_stop_goes_to_the_worker_not_the_singleton(
        api_client, managed, worker, singleton_spy):
    resp = api_client.post("/mt5/engine/stop",
                           json={"account_id": MANAGED_ID})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["was_running"] is True
    assert body["account_id"] == MANAGED_ID
    assert worker["calls"]["stops"] == [
        ("operator stop via API", "api:/mt5/engine/stop")]
    assert singleton_spy["stops"] == [], "the singleton never stops"


def test_managed_stop_without_a_worker_is_a_noop(
        api_client, managed, worker, singleton_spy, monkeypatch):
    monkeypatch.setattr("execution.worker_client.endpoint_for",
                        lambda account_id: None)

    resp = api_client.post("/mt5/engine/stop",
                           json={"account_id": MANAGED_ID})

    assert resp.status_code == 200, resp.text
    assert resp.json()["stopped"] is False
    assert "no worker recorded" in resp.json()["reason"]
    assert singleton_spy["stops"] == []


# ----------------------------------------------------------------------
# GET /mt5/engine
# ----------------------------------------------------------------------

def test_managed_status_comes_from_the_worker(api_client, managed, worker):
    body = api_client.get("/mt5/engine",
                          params={"account_id": MANAGED_ID}).json()

    assert body["would_start"] is True
    assert body["status"]["login"] == "1556265"
    assert body["status"]["symbols"] == ["BTCUSD"]


def test_managed_status_is_red_when_the_worker_is_unreachable(
        api_client, managed, worker, monkeypatch):
    monkeypatch.setattr("execution.worker_client.endpoint_for",
                        lambda account_id: None)

    body = api_client.get("/mt5/engine",
                          params={"account_id": MANAGED_ID}).json()

    assert body["would_start"] is False
    assert any("no worker recorded" in r for r in body["refusals"])


# ----------------------------------------------------------------------
# Revoke: _stop_account_engine
# ----------------------------------------------------------------------

def test_revoke_stops_the_worker_engine(managed, worker):
    assert AccountLiveAuthorizationService._stop_account_engine(MANAGED_ID) is True
    assert worker["calls"]["stops"] == [
        ("live authorization revoked",
         "accounts/live_authorization.py:revoke")]


def test_revoke_without_a_worker_proceeds(managed, worker, monkeypatch):
    monkeypatch.setattr("execution.worker_client.endpoint_for",
                        lambda account_id: None)

    assert AccountLiveAuthorizationService._stop_account_engine(MANAGED_ID) is False


def test_revoke_refuses_when_the_worker_is_unreachable(
        managed, worker, monkeypatch):
    def _raise(account_id):
        raise WorkerError("worker is not routable (status=failed)")

    monkeypatch.setattr("execution.worker_client.endpoint_for", _raise)
    # The worker's process is alive, so the engine may still be
    # running: the revocation must refuse, not guess.
    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime",
        lambda self, account_id: {
            "account_id": account_id, "known_connection": True,
            "process_alive": True, "pid": 1234, "port": 8100})

    with pytest.raises(LiveAuthorizationError) as excinfo:
        AccountLiveAuthorizationService._stop_account_engine(MANAGED_ID)
    assert excinfo.value.status_code == 409


def test_revoke_proceeds_when_the_worker_is_dead(
        managed, worker, monkeypatch):
    def _raise(account_id):
        raise WorkerError("worker is not running (pid=1234)")

    monkeypatch.setattr("execution.worker_client.endpoint_for", _raise)
    # A dead worker cannot be running an engine: the revocation
    # proceeds instead of refusing on a corpse.
    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime",
        lambda self, account_id: {
            "account_id": account_id, "known_connection": True,
            "process_alive": False, "pid": 1234, "port": 8100})

    assert AccountLiveAuthorizationService._stop_account_engine(MANAGED_ID) is False


def test_revoke_refuses_when_the_worker_cannot_stop(
        managed, worker, monkeypatch):
    monkeypatch.setattr(
        WorkerClient, "engine_stop",
        lambda self, reason="", caller="": {
            "ok": False, "error": "worker engine stop failed"})

    with pytest.raises(LiveAuthorizationError) as excinfo:
        AccountLiveAuthorizationService._stop_account_engine(MANAGED_ID)
    assert excinfo.value.status_code == 409


def test_revoke_of_an_unknown_account_stops_nothing(managed, worker):
    assert AccountLiveAuthorizationService._stop_account_engine(
        "no-such-account") is False
    assert worker["calls"]["stops"] == []
