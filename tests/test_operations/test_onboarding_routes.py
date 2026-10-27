"""HTTP surface of Smart Account Onboarding.

These tests exercise the real routes and the real repositories against the
suite's temporary database. Only the external probe is faked: network access is
not part of a unit test, and the point here is the API contract -- discovery,
refusal codes, acknowledgement, and the fact that approval adds an account
without arming it.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from accounts.onboarding import (
    MT5_TRADE_MODE_REAL,
    ProbeResult,
)
from operations.api import app
from persistence.repositories_onboarding import OnboardingRepository


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def acting_user(monkeypatch):
    import governance.identity as gov
    from governance.identity import SubscriptionPlan, SubscriptionStatus, User

    idents = gov.identity
    saved = (idents._users, idents._subscriptions, idents._audit)
    idents._users = {}
    idents._subscriptions = {}
    idents._audit = []

    uid = "onboarding-user-1"
    user = User(user_id=uid, email=f"{uid}@x.co", display_name="Onboard",
                plan=SubscriptionPlan.FREE,
                subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    idents._users[uid] = user
    monkeypatch.setattr("operations.api._acting_actor", lambda: uid)
    monkeypatch.setattr("operations.api.owner_scope", lambda: uid)
    yield uid
    idents._users, idents._subscriptions, idents._audit = saved


@pytest.fixture()
def verified_mt5(monkeypatch):
    def fake_verify(self, *, venue, credentials, requested_kind="", server=""):
        return ProbeResult(
            ok=True, venue="mt5",
            login=str(credentials.get("login") or ""),
            server=str(credentials.get("server") or server or ""),
            provider="ForTraders", currency="USD",
            trade_mode=MT5_TRADE_MODE_REAL, trade_allowed=False,
            permissions={"read": "verified", "trade": "blocked_by_broker",
                         "withdraw": "unknown"},
            balances_present=True,
            evidence=["probe:mt5:trade_mode=2"],
        )

    monkeypatch.setattr("accounts.onboarding.MT5Probe.verify", fake_verify)


def test_policy_names_the_guarantees(client):
    r = client.get("/accounts/onboarding/policy")
    assert r.status_code == 200
    body = r.json()
    assert body["is_authorisation"] is False
    assert body["trade_authority"] == "risk/governor.py"
    assert body["guarantees"]["challenge_requires_binding_and_policy"] is True
    assert body["guarantees"]["approval_arms_trading"] is False
    assert body["guarantees"]["report_contains_credentials"] is False


def test_discovery_returns_memory_candidates(client, acting_user):
    OnboardingRepository().remember_server(
        source="mt5", venue="mt5", provider="ForTraders",
        server="Route-Memory-Server", account_kind="challenge",
        connector="mt5_terminal")

    r = client.post("/accounts/onboarding/discover", json={
        "source": "mt5", "account_kind": "challenge",
        "hint": "ForTraders"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert any(c["server"] == "Route-Memory-Server"
               for c in body["candidates"])
    server_q = next(q for q in body["questions"] if q["field"] == "server")
    assert server_q["prefill"] == "Route-Memory-Server"
    assert body["is_authorisation"] is False


def test_verified_scan_then_approve_adds_an_account(client, acting_user,
                                                   verified_mt5):
    scan = client.post("/accounts/onboarding/scan", json={
        "source": "mt5", "account_kind": "real", "venue": "mt5",
        "login": "910001", "password": "not-a-real-password",
        "server": "Route-Server-1"})
    assert scan.status_code == 200
    body = scan.json()
    report = body["report"]
    assert report["verification"]["status"] == "verified"
    assert report["account_kind"] == "real"
    assert report["kind_confirmed"] is True
    assert report["approval"]["allowed"] is True
    assert report["approval"]["arms_trading"] is False
    assert "not-a-real-password" not in json.dumps(body, default=str)
    scan_id = body["scan_id"]

    approved = client.post("/accounts/onboarding/approve",
                           json={"scan_id": scan_id})
    assert approved.status_code == 200
    result = approved.json()
    assert result["approved"] is True
    assert result["credentials_stored"] is False
    assert result["arms_trading"] is False
    assert result["is_authorisation"] is False
    assert result["account"]["venue_login"] == "910001"
    assert result["account"]["binding_source"] == "onboarding:verified_scan"

    accounts = client.get("/accounts").json()
    rows = accounts if isinstance(accounts, list) else accounts.get("accounts", [])
    assert any(a["account_id"] == result["account"]["account_id"] for a in rows)


def test_challenge_without_binding_is_refused_end_to_end(client, acting_user):
    scan = client.post("/accounts/onboarding/scan", json={
        "source": "mt5", "account_kind": "challenge", "venue": "mt5",
        "login": "910002", "password": "x", "server": "Prop-Looking-Server"})
    assert scan.status_code == 200
    body = scan.json()
    # No MT5 probe is enabled in this test, so the kind is unknown either way;
    # what matters is that a prop-looking server name produced no challenge.
    assert body["report"]["account_kind"] == "unknown"
    assert "challenge_requires_binding" in body["report"]["approval"]["refusals"]

    approved = client.post("/accounts/onboarding/approve",
                           json={"scan_id": body["scan_id"]})
    assert approved.status_code == 409
    assert approved.json()["reason"] == "challenge_requires_binding"


def test_unverified_scan_needs_acknowledgement(client, acting_user):
    scan = client.post("/accounts/onboarding/scan", json={
        "source": "mt5", "account_kind": "real", "venue": "mt5",
        "login": "910003", "password": "x", "server": "Route-Server-3"})
    body = scan.json()
    assert body["report"]["verification"]["status"] == "unverified"

    refused = client.post("/accounts/onboarding/approve",
                          json={"scan_id": body["scan_id"]})
    assert refused.status_code == 409
    assert refused.json()["reason"] == "acknowledgement_required"

    approved = client.post("/accounts/onboarding/approve", json={
        "scan_id": body["scan_id"], "acknowledge_unverified": True})
    assert approved.status_code == 200
    assert approved.json()["account"]["binding_source"] == \
        "onboarding:unverified_acknowledged"


def test_missing_credentials_are_a_400(client, acting_user):
    r = client.post("/accounts/onboarding/scan", json={
        "source": "mt5", "account_kind": "real", "venue": "mt5",
        "login": "910004"})
    assert r.status_code == 400
    body = r.json()
    assert body["reason"] == "credentials_incomplete"
    assert "password" in body["missing_fields"]


def test_unknown_scan_is_a_404(client, acting_user):
    r = client.post("/accounts/onboarding/approve", json={"scan_id": "nope"})
    assert r.status_code == 404
    assert r.json()["reason"] == "unknown_scan"


def test_recent_scans_are_scoped_and_carry_no_secret(client, acting_user,
                                                     verified_mt5):
    secret = "route-secret-value"
    client.post("/accounts/onboarding/scan", json={
        "source": "mt5", "account_kind": "real", "venue": "mt5",
        "login": "910005", "password": secret, "server": "Route-Server-5"})

    r = client.get("/accounts/onboarding/scans")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["count"] >= 1
    assert secret not in json.dumps(body, default=str)
    assert all(row["owner_user_id"] == acting_user for row in body["scans"])
