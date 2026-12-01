"""Identity mapping: device and cloud use different account_id namespaces.

The bridge keys snapshots and deferred requests by the venue identity
(MT5 login + server), never by account_id. These tests prove the mapping
with device ids that differ from cloud ids for the SAME venue identity --
the shape the earlier single-namespace tests could not see.
"""
import sys
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402
from operations.live_state import (  # noqa: E402
    build_snapshot,
    process_pending_grant_requests,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import LiveGrantRequestRepository  # noqa: E402

NOW = 1_800_000_000.0
SERVER = "FTTrading-Server"


def _unique_login():
    return f"map-{uuid.uuid4().hex[:10]}"


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def _test_db(monkeypatch):
    session = bind_test_session()
    monkeypatch.setattr("persistence.db.make_live_session", lambda: session)
    monkeypatch.setattr("persistence.db.persistence_enabled", lambda: True)
    return session


@pytest.fixture(autouse=True)
def _owner_access(monkeypatch):
    monkeypatch.setattr(
        "operations.api._account_risk_policy_access",
        lambda account_id: ("test-owner", {
            "caller_authenticated": True, "ownership_verified": True,
        }),
    )
    monkeypatch.setattr("operations.api._guard", lambda *args, **kwargs: {})


@pytest.fixture()
def _bridge_token(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", "bridge-test-token")
    return "bridge-test-token"


def _device_headers(token):
    return {"Authorization": f"Bearer {token}"}


def _seed_cloud_account(session, login, server=SERVER, owner="cloud-owner-1"):
    """A cloud accounts-table row the bridge resolves by venue identity."""
    from persistence.repositories_accounts import AccountRegistryRepository

    return AccountRegistryRepository(session).register(
        venue="mt5", venue_login=login, venue_server=server,
        owner_user_id=owner)


def _device_account(login, account_id="dev-acct-1", owner="dev-owner-1"):
    return {"account_id": account_id, "venue": "mt5",
            "venue_login": login, "venue_server": SERVER,
            "owner_user_id": owner, "status": "active"}


class _FakeDeviceAccounts:
    """Device registry keyed by venue identity, never by cloud account id."""

    def __init__(self, accounts):
        self._by_identity = {
            (str(a["venue_login"]), str(a["venue_server"])): a
            for a in accounts}

    def get_by_identity(self, venue, login, server):
        if str(venue or "").lower() != "mt5":
            return None
        account = self._by_identity.get((str(login), str(server)))
        return dict(account) if account else None

    def get(self, account_id):
        for account in self._by_identity.values():
            if account["account_id"] == account_id:
                return dict(account)
        return None


class _FakePollClient:
    def __init__(self, pending):
        self._pending = pending
        self.resolved = []

    def fetch_pending_requests(self):
        return list(self._pending)

    def resolve_request(self, request_id, status, reason=""):
        self.resolved.append({"request_id": request_id, "status": status,
                              "reason": reason})
        return {"request_id": request_id, "status": status}


class _FakeGrantService:
    def __init__(self, grant_result=None, revoke_result=None):
        self._grant_result = grant_result
        self._revoke_result = revoke_result
        self.calls = []

    def grant(self, account_id, owner_user_id):
        self.calls.append(("grant", account_id, owner_user_id))
        return self._grant_result or {"account_environment": "demo"}

    def revoke(self, account_id, owner_user_id):
        self.calls.append(("revoke", account_id, owner_user_id))
        return self._revoke_result or {}


# -- snapshot: device id in, cloud id out ------------------------------------

def test_build_snapshot_push_and_read_share_one_venue_identity(
        client, _test_db, _bridge_token, monkeypatch):
    """Full chain: build (device id) -> push -> read (cloud id)."""
    import operations.live_engine as live_engine_module

    login = _unique_login()
    cloud = _seed_cloud_account(_test_db, login)
    monkeypatch.setattr(
        live_engine_module, "live_engine_readiness",
        lambda account_id, **kwargs: {
            "armed": True, "would_start": True, "promotion_cleared": [],
            "launch_checks": [], "refusals": [],
            "account_authorization": {"authorized": True, "reason": "",
                                      "account_environment": "demo"},
            "status": {"running": False}})

    class _Service:
        def status(self, account_id):
            return {"authorized": True, "account_environment": "demo",
                    "consented_at": None}

    snapshot = build_snapshot(
        "dev-acct-1", authorization_service=_Service(),
        accounts=_FakeDeviceAccounts([_device_account(login)]), now=NOW)
    assert snapshot["account_id"] == "dev-acct-1"
    assert snapshot["venue_login"] == login
    assert snapshot["venue_server"] == SERVER

    pushed = client.post(
        "/live-state/snapshots",
        headers=_device_headers(_bridge_token),
        json={"account_id": "dev-acct-1", "payload": snapshot,
              "received_at": time.time()})
    assert pushed.status_code == 200
    assert pushed.json()["account_id"] == cloud["account_id"]
    assert pushed.json()["device_account_id"] == "dev-acct-1"

    body = client.get(f"/live-state/snapshots/{cloud['account_id']}").json()
    assert body["state"] == "fresh"
    assert body["snapshot"]["venue_login"] == login
    assert body["snapshot"]["venue_server"] == SERVER
    # the device id is not a cloud key: the site reads by cloud id
    assert client.get(
        "/live-state/snapshots/dev-acct-1").json()["state"] == "missing"


def test_snapshot_push_refuses_an_unknown_venue_identity(
        client, _bridge_token):
    resp = client.post(
        "/live-state/snapshots", headers=_device_headers(_bridge_token),
        json={"account_id": "dev-acct-1",
              "payload": {"authorized": True, "venue": "mt5",
                          "venue_login": _unique_login(),
                          "venue_server": SERVER}})
    assert resp.status_code == 404
    assert "unknown venue identity" in resp.json()["detail"]


# -- deferred grant/revoke: cloud ids in, device account out -----------------

def test_deferred_grant_with_cloud_ids_runs_on_the_device_account(
        client, _test_db):
    login = _unique_login()
    cloud = _seed_cloud_account(_test_db, login)
    created = client.post(
        f"/accounts/{cloud['account_id']}/live-authorization/requests",
        json={"kind": "grant", "consent": True}).json()
    assert created["venue_login"] == login
    assert created["venue_server"] == SERVER
    # the cloud owner on the row is the mocked site principal, NOT the
    # device owner: the poller must never use it for grant()
    assert created["owner_user_id"] == "test-owner"

    pending = LiveGrantRequestRepository(_test_db).list_pending()
    # the in-memory test engine is shared: filter to this test's row
    pending = [r for r in pending if r["request_id"] == created["request_id"]]
    assert [r["request_id"] for r in pending] == [created["request_id"]]
    poll_client = _FakePollClient(pending)
    service = _FakeGrantService()
    accounts = _FakeDeviceAccounts([_device_account(login)])

    outcomes = process_pending_grant_requests(
        poll_client, authorization_service=service, accounts=accounts)

    assert outcomes[0]["status"] == "granted"
    assert outcomes[0]["device_account_id"] == "dev-acct-1"
    assert outcomes[0]["reported"] is True
    # the DEVICE account id and the DEVICE owner: the cloud ids are
    # never passed to grant()
    assert service.calls == [("grant", "dev-acct-1", "dev-owner-1")]
    assert poll_client.resolved == [{
        "request_id": created["request_id"], "status": "granted",
        "reason": "granted for demo environment"}]


def test_deferred_revoke_with_cloud_ids_runs_on_the_device_account(
        client, _test_db):
    login = _unique_login()
    cloud = _seed_cloud_account(_test_db, login)
    created = client.post(
        f"/accounts/{cloud['account_id']}/live-authorization/requests",
        json={"kind": "revoke", "consent": True}).json()

    pending = LiveGrantRequestRepository(_test_db).list_pending()
    # the in-memory test engine is shared: filter to this test's row
    pending = [r for r in pending if r["request_id"] == created["request_id"]]
    poll_client = _FakePollClient(pending)
    service = _FakeGrantService(revoke_result={"engine_stopped": True})
    accounts = _FakeDeviceAccounts([_device_account(login)])

    outcomes = process_pending_grant_requests(
        poll_client, authorization_service=service, accounts=accounts)

    assert outcomes[0]["status"] == "granted"
    assert outcomes[0]["device_account_id"] == "dev-acct-1"
    assert outcomes[0]["reason"] == "engine stopped before revocation"
    assert service.calls == [("revoke", "dev-acct-1", "dev-owner-1")]
    assert created["request_id"] == outcomes[0]["request_id"]


def test_poller_refuses_an_unknown_venue_identity(_test_db):
    repo = LiveGrantRequestRepository(_test_db)
    created = repo.create_request(
        request_id="lgr-unknown-1", account_id="cloud-acct-1",
        owner_user_id="cloud-owner-1", kind="grant",
        venue_login=_unique_login(), venue_server=SERVER,
        requested_at=NOW)
    poll_client = _FakePollClient([created])
    service = _FakeGrantService()
    accounts = _FakeDeviceAccounts([])

    outcomes = process_pending_grant_requests(
        poll_client, authorization_service=service, accounts=accounts)

    assert outcomes[0]["status"] == "refused"
    assert outcomes[0]["reason"] == "unknown venue identity"
    assert outcomes[0]["device_account_id"] == ""
    assert service.calls == []
    assert poll_client.resolved[0]["status"] == "refused"


def test_poller_refuses_a_request_with_missing_venue_identity(_test_db):
    repo = LiveGrantRequestRepository(_test_db)
    created = repo.create_request(
        request_id="lgr-no-identity-1", account_id="cloud-acct-1",
        owner_user_id="cloud-owner-1", kind="grant",
        requested_at=NOW)  # no venue fields: never guess
    poll_client = _FakePollClient([created])
    service = _FakeGrantService()
    accounts = _FakeDeviceAccounts(
        [_device_account(_unique_login())])

    outcomes = process_pending_grant_requests(
        poll_client, authorization_service=service, accounts=accounts)

    assert outcomes[0]["status"] == "refused"
    assert outcomes[0]["reason"] == "missing venue identity"
    assert service.calls == []


# -- session middleware: the bridge must survive enforcement ON -------------


def test_bridge_device_routes_pass_the_session_middleware_with_enforcement_on(
        client, _test_db, _bridge_token, monkeypatch):
    """Regression: the session middleware must not 401 the bridge routes.

    The bridge authenticates with its own provisioned token, so demanding a
    session would make it unreachable in production, where enforcement is ON
    (multi-tenant). The suite runs with TRADERAIG_AUTH=0 (conftest), so only
    this test -- with enforcement forced on -- can see the gap.
    """
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    login = _unique_login()
    cloud = _seed_cloud_account(_test_db, login)
    pushed = client.post(
        "/live-state/snapshots",
        headers=_device_headers(_bridge_token),
        json={"account_id": "dev-acct-1",
              "payload": {"authorized": True, "venue": "mt5",
                          "venue_login": login, "venue_server": SERVER},
              "received_at": time.time()})
    assert pushed.status_code == 200
    assert pushed.json()["account_id"] == cloud["account_id"]

    # The site-facing read stays session-gated: no session, no snapshot.
    assert client.get(
        f"/live-state/snapshots/{cloud['account_id']}").status_code == 401


# -- cloud-safe readiness: an engine with no terminal adapter --------------


def test_live_engine_readiness_with_no_terminal_adapter_refuses_without_raising(
        _test_db, monkeypatch):
    """Cloud guard: live_engine_readiness must not crash on an adapter-less engine.

    On the cloud there is no MT5 terminal, so an engine with no adapter
    has no identity to check: the authorization reads as unauthorized (a
    refusal), the status reads as not running, and would_start stays
    False. The real configured_status runs here against the test DB
    (injected registry), so the refusal is the production reason, not a
    stubbed one.
    """
    import operations.live_engine as live_engine_module

    from accounts.live_authorization import AccountLiveAuthorizationService
    from persistence.repositories_accounts import AccountRegistryRepository

    monkeypatch.setattr(
        "accounts.live_authorization.account_live_authorizations",
        AccountLiveAuthorizationService(
            accounts=AccountRegistryRepository(_test_db)))

    engine = live_engine_module.LiveEngine.__new__(
        live_engine_module.LiveEngine)
    engine._account_id = "cloud-acct-1"
    engine._adapter = None
    live_engine_module.register_engine(engine)
    try:
        result = live_engine_module.live_engine_readiness("cloud-acct-1")
    finally:
        live_engine_module._engine_registry.pop("cloud-acct-1", None)

    assert result["would_start"] is False
    assert result["account_authorization"]["authorized"] is False
    assert ("configured MT5 identity is not a registered account"
            in result["refusals"])
    assert result["status"]["running"] is False
