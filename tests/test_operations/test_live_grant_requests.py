"""Phase 1 bridge routes: deferred requests + device snapshot endpoints.

Over the real app with an in-memory DB (make_live_session patched to
bind_test_session): no live database, no network, no real tokens.
"""
import sys
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402

ACCOUNT_ID = "acct-bridge-1"


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def _test_db(monkeypatch):
    """Route sessions (and the audit persist) hit the in-memory DB.

    The suite conftest sets TRADERAIG_PERSIST=0, which these routes
    correctly treat as "persistence unavailable" (503). The bridge
    endpoints are DB-backed by design, so the fixture opts this module
    back in -- against the in-memory session only, never the live DB.
    """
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


def _unique_login():
    return f"mt5-{uuid.uuid4().hex[:10]}"


def _seed_cloud_account(session, login, server="FTTrading-Server",
                        owner="cloud-owner-1"):
    """A cloud accounts-table row the bridge resolves by venue identity.

    Seeded through the fixture session (the in-memory engine the routes
    read), never through the default live session.
    """
    from persistence.repositories_accounts import AccountRegistryRepository

    return AccountRegistryRepository(session).register(
        venue="mt5", venue_login=login, venue_server=server,
        owner_user_id=owner)


# -- deferred requests -------------------------------------------------------

def test_create_request_records_a_pending_grant(client, _test_db):
    account = _seed_cloud_account(_test_db, _unique_login())
    cloud_id = account["account_id"]

    resp = client.post(
        f"/accounts/{cloud_id}/live-authorization/requests",
        json={"kind": "grant", "consent": True})

    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "grant"
    assert body["status"] == "pending"
    assert body["account_id"] == cloud_id
    assert body["owner_user_id"] == "test-owner"
    assert body["venue_login"] == account["venue_login"]
    assert body["venue_server"] == account["venue_server"]
    assert body["request_id"].startswith("lgr_")
    assert body["reason"] == ""


def test_create_request_is_idempotent_for_an_open_request(client, _test_db):
    account = _seed_cloud_account(_test_db, _unique_login())
    cloud_id = account["account_id"]
    first = client.post(
        f"/accounts/{cloud_id}/live-authorization/requests",
        json={"kind": "grant", "consent": True}).json()
    second = client.post(
        f"/accounts/{cloud_id}/live-authorization/requests",
        json={"kind": "grant", "consent": True}).json()

    assert second["request_id"] == first["request_id"]
    assert second["status"] == "pending"


def test_create_request_requires_explicit_consent_and_a_known_kind(client):
    assert client.post(
        f"/accounts/{ACCOUNT_ID}/live-authorization/requests",
        json={"kind": "grant"}).status_code == 400
    assert client.post(
        f"/accounts/{ACCOUNT_ID}/live-authorization/requests",
        json={"kind": "grant", "consent": False}).status_code == 400
    assert client.post(
        f"/accounts/{ACCOUNT_ID}/live-authorization/requests",
        json={"kind": "explode", "consent": True}).status_code == 400


def test_list_requests_shows_the_recorded_request(client, _test_db):
    account = _seed_cloud_account(_test_db, _unique_login())
    cloud_id = account["account_id"]
    created = client.post(
        f"/accounts/{cloud_id}/live-authorization/requests",
        json={"kind": "revoke", "consent": True}).json()

    body = client.get(
        f"/accounts/{cloud_id}/live-authorization/requests").json()

    assert body["account_id"] == cloud_id
    assert created["request_id"] in [r["request_id"]
                                     for r in body["requests"]]
    assert body["requests"][0]["kind"] == "revoke"
    assert body["requests"][0]["venue_login"] == account["venue_login"]
    assert body["requests"][0]["venue_server"] == account["venue_server"]


# -- device snapshot endpoints ----------------------------------------------

def test_snapshot_push_requires_a_configured_bridge_token(client, monkeypatch):
    # no token configured in this test: 503, never open access. The device
    # .env now provisions a real bridge token, so remove it explicitly --
    # otherwise core.config load_dotenv supplies it and the route answers
    # 401 instead of 503.
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_TOKEN", raising=False)
    resp = client.post("/live-state/snapshots", json={
        "account_id": ACCOUNT_ID, "payload": {"authorized": True}})
    assert resp.status_code == 503


def test_snapshot_push_and_read_round_trip(client, _test_db, _bridge_token):
    account = _seed_cloud_account(_test_db, _unique_login())
    cloud_id = account["account_id"]
    pushed = client.post(
        "/live-state/snapshots",
        headers=_device_headers(_bridge_token),
        json={"account_id": "dev-acct-1",
              "payload": {"authorized": True, "would_start": False,
                          "venue": "mt5",
                          "venue_login": account["venue_login"],
                          "venue_server": account["venue_server"],
                          "account_id": "dev-acct-1"},
              "received_at": time.time()})
    assert pushed.status_code == 200
    assert pushed.json()["ok"] is True
    # stored under the CLOUD id, not the device id in the payload
    assert pushed.json()["account_id"] == cloud_id
    assert pushed.json()["device_account_id"] == "dev-acct-1"

    read = client.get(f"/live-state/snapshots/{cloud_id}")
    assert read.status_code == 200
    body = read.json()
    assert body["state"] == "fresh"
    assert body["fresh"] is True
    assert body["snapshot"]["authorized"] is True
    assert body["snapshot"]["would_start"] is False

    # the device id is not a key on the cloud: the site reads by cloud id
    assert client.get("/live-state/snapshots/dev-acct-1").json()["state"] \
        == "missing"


def test_snapshot_push_refuses_a_wrong_token(client, _bridge_token):
    resp = client.post(
        "/live-state/snapshots", headers=_device_headers("wrong-token"),
        json={"account_id": ACCOUNT_ID, "payload": {"authorized": True}})
    assert resp.status_code == 401


def test_snapshot_push_refuses_a_missing_payload(client, _bridge_token):
    resp = client.post(
        "/live-state/snapshots", headers=_device_headers(_bridge_token),
        json={"account_id": ACCOUNT_ID})
    assert resp.status_code == 400


def test_snapshot_push_refuses_a_snapshot_without_a_venue_identity(
        client, _bridge_token):
    resp = client.post(
        "/live-state/snapshots", headers=_device_headers(_bridge_token),
        json={"account_id": "dev-acct-1",
              "payload": {"authorized": True, "would_start": False}})
    assert resp.status_code == 400


def test_snapshot_push_refuses_an_unknown_venue_identity(
        client, _bridge_token):
    resp = client.post(
        "/live-state/snapshots", headers=_device_headers(_bridge_token),
        json={"account_id": "dev-acct-1",
              "payload": {"authorized": True, "venue": "mt5",
                          "venue_login": _unique_login(),
                          "venue_server": "FTTrading-Server"}})
    assert resp.status_code == 404


def test_snapshot_read_reports_missing_as_unavailable_never_unauthorized(
        client):
    body = client.get(
        f"/live-state/snapshots/{_unique_account()}").json()

    assert body["state"] == "missing"
    assert body["fresh"] is False
    assert body["snapshot"] is None
    # the payload carries no authorization claim at all: the site must
    # show "unavailable", and nothing here can be read as "unauthorized"
    assert "authorized" not in body


def _unique_account():
    return f"acct-{uuid.uuid4().hex[:12]}"


def test_snapshot_read_reports_a_stale_snapshot_as_unavailable(
        client, _test_db, _bridge_token):
    account = _seed_cloud_account(_test_db, _unique_login())
    cloud_id = account["account_id"]
    client.post(
        "/live-state/snapshots",
        headers=_device_headers(_bridge_token),
        json={"account_id": "dev-acct-1",
              "payload": {"authorized": True, "would_start": True,
                          "venue": "mt5",
                          "venue_login": account["venue_login"],
                          "venue_server": account["venue_server"]},
              "received_at": time.time() - 3600})

    body = client.get(f"/live-state/snapshots/{cloud_id}").json()

    assert body["state"] == "stale"
    assert body["fresh"] is False
    # the stale payload is still returned for inspection, but the
    # freshness flag is what the site must gate on
    assert body["snapshot"]["authorized"] is True


# -- device poll endpoints ---------------------------------------------------

def test_pending_requests_require_the_device_token(client, _bridge_token):
    assert client.get("/live-state/grant-requests/pending").status_code == 401
    resp = client.get("/live-state/grant-requests/pending",
                      headers=_device_headers(_bridge_token))
    assert resp.status_code == 200
    assert isinstance(resp.json()["requests"], list)


def test_resolve_is_idempotent_and_refuses_unknown_requests(
        client, _test_db, _bridge_token):
    account = _seed_cloud_account(_test_db, _unique_login())
    cloud_id = account["account_id"]
    created = client.post(
        f"/accounts/{cloud_id}/live-authorization/requests",
        json={"kind": "grant", "consent": True}).json()
    request_id = created["request_id"]

    first = client.post(
        f"/live-state/grant-requests/{request_id}/resolve",
        headers=_device_headers(_bridge_token),
        json={"status": "granted", "reason": ""})
    assert first.status_code == 200
    assert first.json()["status"] == "granted"

    second = client.post(
        f"/live-state/grant-requests/{request_id}/resolve",
        headers=_device_headers(_bridge_token),
        json={"status": "refused", "reason": "late"})
    assert second.status_code == 200
    assert second.json()["status"] == "granted"  # not overwritten

    unknown = client.post(
        "/live-state/grant-requests/no-such-request/resolve",
        headers=_device_headers(_bridge_token),
        json={"status": "granted"})
    assert unknown.status_code == 404

    bad_status = client.post(
        f"/live-state/grant-requests/{request_id}/resolve",
        headers=_device_headers(_bridge_token),
        json={"status": "maybe"})
    assert bad_status.status_code == 400
