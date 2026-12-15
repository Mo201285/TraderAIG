"""HTTP surface of Smart Account Onboarding (step 4 closures).

MT5 onboarding is a device-operator discovery tool only: discover/scan
refuse where the identity probe is off (the cloud), approval creates
no MT5 account (410 -- the unified entry is the sole MT5 path), and
direct MT5 registration is closed. CEX keeps discover/scan/approve and
direct registration. Only the external probe is faked.
"""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from accounts.onboarding import (
    MT5_TRADE_MODE_REAL,
    ProbeResult,
)
from governance.identity import (
    Subscription,
    SubscriptionPlan,
    SubscriptionStatus,
    User,
)
from operations.api import app
from persistence.repositories_onboarding import OnboardingRepository


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def acting_user(monkeypatch):
    import governance.identity as gov

    idents = gov.identity
    saved = (idents._users, idents._subscriptions, idents._audit)
    idents._users = {}
    idents._subscriptions = {}
    idents._audit = []

    uid = "onboarding-user-1"
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "primary-owner@example.com")
    user = User(user_id=uid, email=f"{uid}@x.co", display_name="Onboard",
                plan=SubscriptionPlan.PRO,
                subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    idents._users[uid] = user
    now = time.time()
    idents._subscriptions[uid] = Subscription(
        subscription_id=f"sub-{uid}", user_id=uid,
        plan=SubscriptionPlan.PRO, status=SubscriptionStatus.ACTIVE,
        started_at=now, expires_at=now + 3600)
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

    monkeypatch.setenv("TRADERAIG_MT5_PROBE", "1")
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
    assert body["guarantees"]["mt5_account_creation"] == "unified_entry_only"
    assert body["guarantees"]["mt5_onboarding_discovery"] == \
        "device_operator_only"


def test_discovery_returns_memory_candidates(client, acting_user, monkeypatch):
    monkeypatch.setenv("TRADERAIG_MT5_PROBE", "1")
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


def test_verified_mt5_scan_then_approve_is_closed(client, acting_user,
                                                  verified_mt5):
    """Device-operator discovery still scans, but approval creates no
    MT5 account: the unified entry is the sole path (410)."""
    scan = client.post("/accounts/onboarding/scan", json={
        "source": "mt5", "account_kind": "real", "venue": "mt5",
        "login": "910001", "password": "not-a-real-password",
        "server": "Route-Server-1"})
    assert scan.status_code == 200
    body = scan.json()
    report = body["report"]
    assert report["verification"]["status"] == "verified"
    assert report["account_kind"] == "real"
    assert "not-a-real-password" not in json.dumps(body, default=str)

    approved = client.post("/accounts/onboarding/approve",
                           json={"scan_id": body["scan_id"]})
    assert approved.status_code == 410
    assert approved.json()["reason"] == "mt5_onboarding_approve_closed"
    assert approved.json()["unified_entry"] == \
        "POST /accounts/mt5/register"
    accounts = client.get("/accounts").json()
    rows = accounts if isinstance(accounts, list) else accounts.get("accounts", [])
    assert not any(a.get("venue_login") == "910001" for a in rows)


def test_mt5_onboarding_discovery_is_closed_without_the_probe(
        client, acting_user, monkeypatch):
    """Cloud posture (probe off): MT5 discover/scan refuse outright."""
    monkeypatch.setenv("TRADERAIG_MT5_PROBE", "0")
    for path, payload in (
            ("/accounts/onboarding/discover",
             {"source": "mt5", "account_kind": "real", "hint": "ForTraders"}),
            ("/accounts/onboarding/scan",
             {"source": "mt5", "account_kind": "challenge", "venue": "mt5",
              "login": "910002", "server": "FTTrading-Server"})):
        r = client.post(path, json=payload)
        assert r.status_code == 403, path
        assert r.json()["detail"]["code"] == \
            "mt5_onboarding_device_operator_only"


def test_missing_credentials_are_a_400(client, acting_user, monkeypatch):
    monkeypatch.setenv("TRADERAIG_MT5_PROBE", "1")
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


def test_direct_mt5_registration_is_closed(client, acting_user):
    response = client.post("/accounts", json={
        "venue": "mt5",
        "venue_login": "DIRECT-ROUTE-910011",
        "venue_server": "Direct-Route-Server",
        "display_name": "Direct account",
        "account_kind": "real",
        "owner_user_id": "attacker-controlled-owner",
    })
    assert response.status_code == 410
    detail = response.json()["detail"]
    assert detail["code"] == "mt5_direct_registration_closed"
    assert detail["unified_entry"] == "POST /accounts/mt5/register"


def test_direct_cex_registration_still_uses_the_session_owner(
        client, acting_user):
    """CEX keeps direct registration: the unified entry is MT5-only,
    so closing this would leave CEX with no entry at all."""
    response = client.post("/accounts", json={
        "venue": "binance",
        "venue_login": "DIRECT-CEX-910011",
        "display_name": "Direct CEX account",
        "account_kind": "real",
        "owner_user_id": "attacker-controlled-owner",
    })
    assert response.status_code == 200
    body = response.json()
    assert body["account"]["owner_user_id"] == acting_user
    assert body["account"]["binding_source"] == "direct:unverified_assertion"
    assert body["verification"] == "unverified"
    assert body["credentials_stored"] is False
    assert body["arms_trading"] is False


def test_direct_registration_rejects_credentials(client, acting_user):
    response = client.post("/accounts", json={
        "venue": "binance",
        "venue_login": "DIRECT-ROUTE-910012",
        "password": "must-not-be-accepted",
    })

    assert response.status_code == 400
    assert "credentials are not accepted" in response.json()["detail"]


def test_direct_registration_requires_an_unexpired_subscription(
        client, acting_user):
    import governance.identity as gov

    gov.identity._subscriptions[acting_user].expires_at = time.time() - 1
    response = client.post("/accounts", json={
        "venue": "binance",
        "venue_login": "DIRECT-ROUTE-910013",
    })

    assert response.status_code == 403
    assert "active subscription" in response.json()["detail"]


def test_primary_owner_is_refused_registration_without_an_active_subscription(
        client, acting_user, monkeypatch):
    """The identity-side owner override is gone (removed 2026-12-03,
    review step 8): registration requires an active subscription for
    everyone, including the configured primary owner."""
    import governance.identity as gov

    user = gov.identity.get_user(acting_user)
    user.subscription_status = SubscriptionStatus.EXPIRED
    gov.identity._subscriptions.pop(acting_user)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", user.email)
    response = client.post("/accounts", json={
        "venue": "binance",
        "venue_login": "DIRECT-ROUTE-910016",
    })

    assert response.status_code == 403
    assert "active subscription" in response.json()["detail"]


def test_direct_registration_requires_can_trade(client, acting_user):
    import governance.identity as gov

    user = gov.identity.get_user(acting_user)
    user.plan = SubscriptionPlan.FREE
    user.grant_plan_entitlements()
    subscription = gov.identity.get_subscription(acting_user)
    subscription.plan = SubscriptionPlan.FREE
    response = client.post("/accounts", json={
        "venue": "binance",
        "venue_login": "DIRECT-ROUTE-910014",
    })

    assert response.status_code == 403
    assert "can_trade" in response.json()["detail"]


def test_direct_challenge_registration_is_closed_with_the_mt5_path(
        client, acting_user):
    response = client.post("/accounts", json={
        "venue": "mt5",
        "venue_login": "DIRECT-ROUTE-CHALLENGE",
        "venue_server": "Direct-Route-Server",
        "account_kind": "challenge",
    })
    assert response.status_code == 410
    assert response.json()["detail"]["code"] == \
        "mt5_direct_registration_closed"


def test_onboarding_approval_also_requires_an_active_subscription(
        client, acting_user, verified_mt5):
    scan = client.post("/accounts/onboarding/scan", json={
        "source": "mt5", "account_kind": "real", "venue": "mt5",
        "login": "910015", "password": "not-a-real-password",
        "server": "Route-Server-15"})
    assert scan.status_code == 200

    import governance.identity as gov
    gov.identity._subscriptions[acting_user].expires_at = time.time() - 1
    response = client.post("/accounts/onboarding/approve", json={
        "scan_id": scan.json()["scan_id"]})

    assert response.status_code == 403
    assert "active subscription" in response.json()["detail"]


def test_primary_owner_is_refused_approval_without_an_active_subscription(
        client, acting_user, verified_mt5, monkeypatch):
    """The identity-side owner override is gone (removed 2026-12-03,
    review step 8): approval requires an active subscription for
    everyone, including the configured primary owner."""
    import governance.identity as gov

    scan = client.post("/accounts/onboarding/scan", json={
        "source": "mt5", "account_kind": "real", "venue": "mt5",
        "login": "910017", "password": "not-a-real-password",
        "server": "Route-Server-17"})
    assert scan.status_code == 200

    user = gov.identity.get_user(acting_user)
    user.subscription_status = SubscriptionStatus.EXPIRED
    gov.identity._subscriptions.pop(acting_user)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", user.email)
    response = client.post("/accounts/onboarding/approve", json={
        "scan_id": scan.json()["scan_id"]})

    assert response.status_code == 403
    assert "active subscription" in response.json()["detail"]
