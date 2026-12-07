"""The live-authorization routes resolve a managed account as its recorded owner.

Mirror of e5f6070 (the managed engine-start admission) for the
live-authorization route family: GET/PUT/DELETE
/accounts/{id}/live-authorization and POST/GET
/accounts/{id}/live-authorization/requests. The routes' ownership gate
runs as the backend process's primary owner, so before the fix it
refused every managed account that was not the primary owner's --
1848210 (n.abohindy) could never be revoked through the route,
although the revoke service itself enforces the owner check
downstream (and stops the engine first). For a managed account the
principal is now the row's recorded owner; the grant, the revoke and
the request still run against the account's own owner downstream, and
a second owner's NON-managed account is still refused 403 not_owner
by the real gate.

Over the real app with an in-memory DB: no live database, no network,
no real MT5 terminal. The authorization service is stubbed at its
method boundary (the service itself is not under test here); the
requests route uses the real repositories on the in-memory session.
"""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from accounts.live_authorization import (  # noqa: E402
    AccountLiveAuthorizationService,
)
from operations.api import (  # noqa: E402
    _account_risk_policy_access as _real_account_risk_policy_access,
    app,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_accounts import AccountRecord  # noqa: E402

SECOND_OWNER_ID = "21787a12-78d8-44da-8af9-f88db8eefa83"
SECOND_MANAGED_ID = "59198dfd6c9d46c0b20b506af18bd559"
SECOND_MANAGED_ROW = {
    "account_id": SECOND_MANAGED_ID, "venue_login": "1848210",
    "venue_server": "FTTrading-Server", "status": "active",
    "owner_user_id": SECOND_OWNER_ID}
NON_MANAGED_ID = "non-managed-second-owner"


@pytest.fixture()
def api_client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def _test_db(monkeypatch):
    """Route sessions (and the audit persist) hit the in-memory DB.

    Copied from test_live_grant_requests.py: the suite conftest sets
    TRADERAIG_PERSIST=0, which the requests routes correctly treat as
    "persistence unavailable" (503). The requests endpoints are
    DB-backed by design, so this module opts back in -- against the
    in-memory session only, never the live DB.
    """
    session = bind_test_session()
    monkeypatch.setattr("persistence.db.make_live_session", lambda: session)
    monkeypatch.setattr("persistence.db.persistence_enabled", lambda: True)
    return session


@pytest.fixture(autouse=True)
def _api_guards(monkeypatch):
    """Keep route tests independent of auth; the gate itself is stubbed.

    The managed tests never reach this stub (the managed row resolves
    first); the non-managed test restores the real gate below.
    """
    monkeypatch.setattr(
        "operations.api._account_risk_policy_access",
        lambda account_id: ("test-owner", {
            "caller_authenticated": True, "ownership_verified": True,
        }),
    )
    monkeypatch.setattr("operations.api._guard", lambda *args, **kwargs: {})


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


def _seed_managed_account(session):
    """The managed row as a real in-memory accounts-table row.

    The requests route reads the venue identity through the real
    repository on the fixture session, so the row must exist there --
    the isolation stub alone is not enough for that route.
    """
    session.add(AccountRecord(
        account_id=SECOND_MANAGED_ID, venue="mt5",
        venue_login="1848210", venue_server="FTTrading-Server",
        owner_user_id=SECOND_OWNER_ID, status="active"))
    session.commit()


def _stub_revoke(monkeypatch, seen):
    def _fake_revoke(self, account_id, owner_user_id):
        seen["owner_user_id"] = owner_user_id
        seen["account_id"] = account_id
        return {"authorized": False, "engine_stopped": True,
                "account_id": account_id, "account_environment": "demo"}

    monkeypatch.setattr(AccountLiveAuthorizationService, "revoke",
                        _fake_revoke)


def _stub_status(monkeypatch, seen):
    def _fake_status(self, account_id, owner_user_id):
        seen["owner_user_id"] = owner_user_id
        seen["account_id"] = account_id
        return {"authorized": True, "account_id": account_id,
                "account_environment": "demo",
                "consented_at": "2026-12-02T16:08:24+00:00"}

    monkeypatch.setattr(AccountLiveAuthorizationService, "status",
                        _fake_status)


# ----------------------------------------------------------------------
# The managed live-authorization principal (2026-12-03): the route's
# ownership gate runs as the backend process's primary owner, so it
# refused every managed account that was not the primary owner's --
# 1848210 (n.abohindy) could never be revoked through the route. For a
# managed account the principal is the row's recorded owner; the
# service still enforces the owner downstream. These tests use the
# real device ids for the incident account and its owner.
# ----------------------------------------------------------------------


def test_managed_revoke_runs_as_the_second_owner(api_client, monkeypatch):
    _second_owner_setup(monkeypatch, SECOND_MANAGED_ROW)
    seen = {}
    _stub_revoke(monkeypatch, seen)

    resp = api_client.delete(
        f"/accounts/{SECOND_MANAGED_ID}/live-authorization")

    assert resp.status_code == 200, resp.text
    # The revoke runs as the account's recorded owner, not the backend
    # process's primary owner -- that is the admission. (The owner's
    # CAN_TRADE itself is _guard's job, stubbed no-op by the fixture.)
    assert seen["owner_user_id"] == SECOND_OWNER_ID
    assert seen["account_id"] == SECOND_MANAGED_ID
    body = resp.json()
    assert body["engine_stopped"] is True
    assert body["isolation"]["ownership_verified"] is True


def test_managed_status_runs_as_the_second_owner(api_client, monkeypatch):
    _second_owner_setup(monkeypatch, SECOND_MANAGED_ROW)
    seen = {}
    _stub_status(monkeypatch, seen)

    resp = api_client.get(
        f"/accounts/{SECOND_MANAGED_ID}/live-authorization")

    assert resp.status_code == 200, resp.text
    assert seen["owner_user_id"] == SECOND_OWNER_ID
    # The isolation block is populated honestly for the managed path:
    # ownership is verified for the recorded owner.
    assert resp.json()["isolation"]["ownership_verified"] is True


def test_non_managed_revoke_still_refuses_a_second_owners_account(
        api_client, monkeypatch):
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
    seen = {}
    _stub_revoke(monkeypatch, seen)

    resp = api_client.delete(
        f"/accounts/{NON_MANAGED_ID}/live-authorization")

    assert resp.status_code == 403, resp.text
    assert "not_owner" in resp.text
    assert seen == {}, "the service must never be reached"


def test_managed_request_records_the_recorded_owner(
        api_client, _test_db, monkeypatch):
    _seed_managed_account(_test_db)
    _second_owner_setup(monkeypatch, SECOND_MANAGED_ROW)

    resp = api_client.post(
        f"/accounts/{SECOND_MANAGED_ID}/live-authorization/requests",
        json={"kind": "revoke", "consent": True})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    # The request row carries the account's recorded owner, not the
    # backend process's primary owner.
    assert body["owner_user_id"] == SECOND_OWNER_ID
    assert body["account_id"] == SECOND_MANAGED_ID
    assert body["venue_login"] == "1848210"
    assert body["kind"] == "revoke"
    assert body["status"] == "pending"
    assert body["isolation"]["ownership_verified"] is True
