"""Cloud -> device MT5 link sync (entry unification step 5).

Pins: a stored-unverified cloud link enters one idempotent device
queue row (no password column, ever); the device poll re-runs the
unified entry and reports verified / refused / deferred; verified
and refused erase the cloud credential and settle the declared
state, deferred keeps both pending and retained; owner resolution
never steals an account and never auto-provisions an identity; the
password never appears in an outcome, a resolve payload, or the
register/list responses. Monitoring only throughout: sync grants
no consent and starts no worker.
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.link_sync import (  # noqa: E402
    enqueue_link_sync,
    process_pending_link_sync,
)
from accounts.live_authorization import LiveAuthorizationError  # noqa: E402
from operations.api import app  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import Mt5LinkSyncRequestRepository  # noqa: E402

PASSWORD = "sync-test-password"


def _unique(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


@pytest.fixture()
def session(monkeypatch):
    """Route sessions hit the in-memory DB, never the live one."""
    bound = bind_test_session()
    monkeypatch.setattr("persistence.db.make_live_session", lambda: bound)
    monkeypatch.setattr("persistence.db.persistence_enabled", lambda: True)
    return bound


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def bridge_token(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", "bridge-test-token")
    return "bridge-test-token"


class _FakeCredentials:
    """In-memory CredentialService stand-in (vault seam)."""

    store = {}

    def __init__(self, *args, **kwargs):
        pass

    def status(self, venue, account_id):
        values = self.store.get(account_id) or {}
        fields = {f: bool(values.get(f)) for f in
                  ("login", "password", "server")}
        return {"venue": venue, "account_id": account_id, "fields": fields,
                "complete": all(fields.values()),
                "missing": [f for f, ok in fields.items() if not ok]}

    def resolve_for_account(self, venue, account_id):
        values = self.store.get(account_id) or {}
        return {f: values.get(f, "")
                for f in ("login", "password", "server")}

    def clear(self, venue, account_id):
        return 3 if self.store.pop(account_id, None) else 0


@pytest.fixture()
def fake_credentials(monkeypatch):
    _FakeCredentials.store = {}
    monkeypatch.setattr(
        "accounts.registry.CredentialService", _FakeCredentials)
    return _FakeCredentials


def _seed_cloud_account(session, login, server="Broker-Demo",
                        owner="cloud-owner-1"):
    from persistence.repositories_accounts import AccountRegistryRepository

    return AccountRegistryRepository(session).register(
        venue="mt5", venue_login=login, venue_server=server,
        owner_user_id=owner)


def _enqueue(repo, account, **overrides):
    fields = {
        "account_id": account["account_id"],
        "owner_user_id": account["owner_user_id"],
        "owner_email": "owner@example.com",
        "venue_login": account["venue_login"],
        "venue_server": account["venue_server"],
        "account_type": "ordinary",
        "plan": "pro",
    }
    fields.update(overrides)
    return enqueue_link_sync(repo, **fields)


# -- queue repository ---------------------------------------------------------

def test_enqueue_is_idempotent_per_account_and_carries_no_password(session):
    account = _seed_cloud_account(session, _unique("login"))
    repo = Mt5LinkSyncRequestRepository(session)
    first = _enqueue(repo, account)
    second = _enqueue(repo, account, plan="institutional")
    assert first["already_queued"] is False
    assert second["already_queued"] is True
    assert second["request_id"] == first["request_id"]
    assert second["plan"] == "institutional"
    assert len(repo.list_pending()) >= 1
    assert PASSWORD not in str(first)


def test_defer_keeps_pending_and_resolve_is_idempotent(session):
    account = _seed_cloud_account(session, _unique("login"))
    repo = Mt5LinkSyncRequestRepository(session)
    queued = _enqueue(repo, account)
    deferred = repo.defer(queued["request_id"], reason="probe off")
    assert deferred["status"] == "pending"
    assert deferred["attempts"] == 1
    resolved = repo.resolve(
        queued["request_id"], status="verified", reason="ok",
        device_account_id="device-1", credential_erased=True,
        resolved_by="device", resolved_at=123.0)
    assert resolved["status"] == "verified"
    assert resolved["attempts"] == 2
    assert resolved["credential_erased"] is True
    assert repo.resolve(
        queued["request_id"], status="refused", resolved_at=124.0) is None
    assert repo.get_request(queued["request_id"])["status"] == "verified"


# -- device poll --------------------------------------------------------------

class _FakeClient:
    def __init__(self, requests):
        self._requests = requests
        self.resolved = []

    def fetch_pending_link_sync(self):
        return list(self._requests)

    def resolve_link_sync(self, request_id, status, reason="", **kwargs):
        self.resolved.append({
            "request_id": request_id, "status": status,
            "reason": reason, **kwargs})
        return {"ok": True}


class _FakeAccounts:
    def __init__(self, existing=None):
        self.existing = existing

    def get_by_identity(self, venue, login, server):
        return self.existing


class _FakeIdentity:
    def __init__(self, users=None):
        self.users = users or {}

    def get_user_by_email(self, email):
        user_id = self.users.get(email)
        return SimpleNamespace(user_id=user_id) if user_id else None


def _request(**overrides):
    row = {
        "request_id": "mls-1",
        "account_id": "cloud-1",
        "owner_user_id": "cloud-owner-1",
        "owner_email": "owner@example.com",
        "venue_login": "123456",
        "venue_server": "Broker-Demo",
        "account_type": "ordinary",
        "program": "",
        "plan": "pro",
        "effective_from": "",
        "effective_until": "",
        "credentials": {"login": "123456", "password": PASSWORD,
                        "server": "Broker-Demo"},
    }
    row.update(overrides)
    return row


def _verified_register(**kwargs):
    assert kwargs["password"] == PASSWORD
    return {"account_id": "device-1",
            "verification": "verified",
            "verification_state": {
                "status": "verified",
                "terminal_identity": "fingerprint-1",
                "account_environment": "demo"}}


def test_device_poll_verified_reports_without_password():
    client = _FakeClient([_request()])
    outcomes = process_pending_link_sync(
        client, accounts=_FakeAccounts(),
        identity_service=_FakeIdentity({"owner@example.com": "owner-1"}),
        register_fn=_verified_register)
    assert outcomes[0]["status"] == "verified"
    assert outcomes[0]["device_account_id"] == "device-1"
    assert outcomes[0]["reported"] is True
    assert client.resolved[0]["terminal_identity"] == "fingerprint-1"
    assert PASSWORD not in str(outcomes)
    assert PASSWORD not in str(client.resolved)


def test_device_poll_probe_off_defers_not_confirms():
    def register(**kwargs):
        return {"account_id": "device-1",
                "verification": "stored_unverified_probe_disabled",
                "verification_state": {"status": "stored_unverified"}}

    client = _FakeClient([_request()])
    outcomes = process_pending_link_sync(
        client, accounts=_FakeAccounts(),
        identity_service=_FakeIdentity({"owner@example.com": "owner-1"}),
        register_fn=register)
    assert outcomes[0]["status"] == "deferred"
    assert "device_probe_disabled" in outcomes[0]["reason"]


def test_device_poll_wrong_credential_refuses_by_name():
    def register(**kwargs):
        raise LiveAuthorizationError(
            "mt5_identity_verification_failed", "identity failed", 409)

    client = _FakeClient([_request()])
    outcomes = process_pending_link_sync(
        client, accounts=_FakeAccounts(),
        identity_service=_FakeIdentity({"owner@example.com": "owner-1"}),
        register_fn=register)
    assert outcomes[0]["status"] == "refused"
    assert "mt5_identity_verification_failed" in outcomes[0]["reason"]


def test_device_poll_unknown_owner_refused_never_provisioned():
    called = []
    client = _FakeClient([_request()])
    outcomes = process_pending_link_sync(
        client, accounts=_FakeAccounts(),
        identity_service=_FakeIdentity(),
        register_fn=lambda **kwargs: called.append(kwargs))
    assert outcomes[0]["status"] == "refused"
    assert "owner_not_on_device" in outcomes[0]["reason"]
    assert called == []


def test_device_poll_owner_mismatch_never_steals_account():
    existing = {"account_id": "device-9", "owner_user_id": "someone-else",
                "venue_login": "123456", "venue_server": "Broker-Demo"}
    client = _FakeClient([_request()])
    outcomes = process_pending_link_sync(
        client, accounts=_FakeAccounts(existing),
        identity_service=_FakeIdentity({"owner@example.com": "owner-1"}),
        register_fn=_verified_register)
    assert outcomes[0]["status"] == "refused"
    assert "owner_mismatch" in outcomes[0]["reason"]


def test_device_poll_existing_account_keeps_its_owner():
    existing = {"account_id": "device-9", "owner_user_id": "device-owner",
                "venue_login": "123456", "venue_server": "Broker-Demo"}
    seen = {}

    def register(**kwargs):
        seen.update(kwargs)
        return _verified_register(**kwargs)

    client = _FakeClient([_request(owner_email="")])
    outcomes = process_pending_link_sync(
        client, accounts=_FakeAccounts(existing),
        identity_service=_FakeIdentity(), register_fn=register)
    assert outcomes[0]["status"] == "verified"
    assert seen["owner_user_id"] == "device-owner"


# -- bridge routes ------------------------------------------------------------

def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_pending_route_is_device_auth_only_and_carries_credential(
        client, session, bridge_token, fake_credentials):
    account = _seed_cloud_account(session, _unique("login"))
    repo = Mt5LinkSyncRequestRepository(session)
    queued = _enqueue(repo, account)
    fake_credentials.store[account["account_id"]] = {
        "login": account["venue_login"], "password": PASSWORD,
        "server": account["venue_server"]}

    assert client.get("/live-state/link-sync/pending").status_code == 401
    resp = client.get("/live-state/link-sync/pending",
                      headers=_headers(bridge_token))
    assert resp.status_code == 200
    rows = [r for r in resp.json()["requests"]
            if r["request_id"] == queued["request_id"]]
    assert len(rows) == 1
    assert rows[0]["credentials"]["password"] == PASSWORD


def test_resolve_verified_erases_cloud_credential_and_flips_state(
        client, session, bridge_token, fake_credentials):
    from persistence.repositories_accounts import AccountRegistryRepository

    account = _seed_cloud_account(session, _unique("login"))
    repo = Mt5LinkSyncRequestRepository(session)
    queued = _enqueue(repo, account)
    fake_credentials.store[account["account_id"]] = {
        "login": account["venue_login"], "password": PASSWORD,
        "server": account["venue_server"]}

    resp = client.post(
        f"/live-state/link-sync/{queued['request_id']}/resolve",
        headers=_headers(bridge_token),
        json={"status": "verified", "reason": "verified on device",
              "device_account_id": "device-1",
              "terminal_identity": "fingerprint-1",
              "account_environment": "demo"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "verified"
    assert body["credential_erased"] is True
    assert account["account_id"] not in fake_credentials.store
    row = AccountRegistryRepository(session).get(account["account_id"])
    assert row["verification"]["status"] == "verified"
    assert row["verification"]["terminal_identity"] == "fingerprint-1"
    # Idempotent: a second resolve returns the settled row.
    again = client.post(
        f"/live-state/link-sync/{queued['request_id']}/resolve",
        headers=_headers(bridge_token),
        json={"status": "refused", "reason": "late"})
    assert again.json()["status"] == "verified"


def test_resolve_refused_erases_and_declares_reason(
        client, session, bridge_token, fake_credentials):
    from persistence.repositories_accounts import AccountRegistryRepository

    account = _seed_cloud_account(session, _unique("login"))
    repo = Mt5LinkSyncRequestRepository(session)
    queued = _enqueue(repo, account)
    fake_credentials.store[account["account_id"]] = {
        "login": account["venue_login"], "password": PASSWORD,
        "server": account["venue_server"]}

    resp = client.post(
        f"/live-state/link-sync/{queued['request_id']}/resolve",
        headers=_headers(bridge_token),
        json={"status": "refused",
              "reason": "mt5_identity_verification_failed: identity failed"})
    assert resp.status_code == 200
    assert resp.json()["credential_erased"] is True
    assert account["account_id"] not in fake_credentials.store
    row = AccountRegistryRepository(session).get(account["account_id"])
    assert row["verification"]["status"] == "stored_unverified"
    assert "device_refused" in row["verification"]["reason"]


def test_resolve_deferred_keeps_pending_and_credential(
        client, session, bridge_token, fake_credentials):
    account = _seed_cloud_account(session, _unique("login"))
    repo = Mt5LinkSyncRequestRepository(session)
    queued = _enqueue(repo, account)
    fake_credentials.store[account["account_id"]] = {
        "login": account["venue_login"], "password": PASSWORD,
        "server": account["venue_server"]}

    resp = client.post(
        f"/live-state/link-sync/{queued['request_id']}/resolve",
        headers=_headers(bridge_token),
        json={"status": "deferred", "reason": "device_probe_disabled"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "pending"
    assert resp.json()["attempts"] == 1
    assert account["account_id"] in fake_credentials.store


# -- register / re-verify enqueue ----------------------------------------------

def test_register_stored_unverified_enqueues_device_sync(
        client, session, monkeypatch):
    monkeypatch.setattr(
        "operations.api._require_account_registration_access",
        lambda *args, **kwargs: None)
    monkeypatch.setattr("operations.api._guard", lambda *args, **kwargs: {})
    monkeypatch.setattr("operations.api.owner_scope", lambda: "cloud-owner-1")
    user = SimpleNamespace(
        email="owner@example.com",
        plan=SimpleNamespace(value="pro"))
    monkeypatch.setattr(
        "operations.api.identity.get_user", lambda uid: user)
    monkeypatch.setattr(
        "operations.api.identity.record_audit", lambda *a, **k: None)

    account_id = _unique("acct")

    def fake_register(**kwargs):
        return {"ok": True, "account_id": account_id,
                "account": {"account_id": account_id,
                            "venue_server": "Broker-Demo"},
                "program": "", "provider": "",
                "server": {"status": "free_text", "server": "Broker-Demo"},
                "verification": "stored_unverified_probe_disabled"}

    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account", fake_register)
    resp = client.post("/accounts/mt5/register", json={
        "login": "123456", "password": PASSWORD,
        "account_type": "ordinary", "server": "Broker-Demo"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["link_sync"]["state"] == "pending_device_verification"
    assert PASSWORD not in resp.text
    repo = Mt5LinkSyncRequestRepository(session)
    pending = repo.pending_for_account(account_id)
    assert pending is not None
    assert pending["owner_email"] == "owner@example.com"
    assert pending["account_type"] == "ordinary"


def test_reverify_on_cloud_queues_instead_of_dead_503(
        client, session, monkeypatch, fake_credentials):
    account = _seed_cloud_account(session, _unique("login"))
    fake_credentials.store[account["account_id"]] = {
        "login": account["venue_login"], "password": PASSWORD,
        "server": account["venue_server"]}
    monkeypatch.setattr(
        "operations.api._live_authorization_access",
        lambda account_id: ("cloud-owner-1", {
            "caller_authenticated": True, "ownership_verified": True}))
    monkeypatch.setattr("operations.api._guard", lambda *args, **kwargs: {})
    user = SimpleNamespace(
        email="owner@example.com", plan=SimpleNamespace(value="pro"))
    monkeypatch.setattr(
        "operations.api.identity.get_user", lambda uid: user)
    monkeypatch.setattr(
        "operations.api.identity.record_audit", lambda *a, **k: None)

    class _Service:
        def reverify(self, account_id, owner_user_id):
            raise LiveAuthorizationError(
                "mt5_identity_probe_disabled", "probe off", 503)

    monkeypatch.setattr(
        "accounts.live_authorization.AccountLiveAuthorizationService",
        _Service)
    resp = client.post(f"/accounts/{account['account_id']}/verify-identity",
                       json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["link_sync"]["state"] == "pending_device_verification"
    assert body["verification"]["status"] == "stored_unverified"
    assert PASSWORD not in resp.text


def test_reverify_without_cloud_credential_names_reentry_not_503(
        client, session, monkeypatch, fake_credentials):
    account = _seed_cloud_account(session, _unique("login"))
    fake_credentials.store.pop(account["account_id"], None)
    monkeypatch.setattr(
        "operations.api._live_authorization_access",
        lambda account_id: ("cloud-owner-1", {
            "caller_authenticated": True, "ownership_verified": True}))
    monkeypatch.setattr("operations.api._guard", lambda *args, **kwargs: {})

    class _Service:
        def reverify(self, account_id, owner_user_id):
            raise LiveAuthorizationError(
                "mt5_identity_probe_disabled", "probe off", 503)

    monkeypatch.setattr(
        "accounts.live_authorization.AccountLiveAuthorizationService",
        _Service)
    resp = client.post(f"/accounts/{account['account_id']}/verify-identity",
                       json={})
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "mt5_credential_reentry_required"
    assert detail["unified_entry"] == "POST /accounts/mt5/register"
