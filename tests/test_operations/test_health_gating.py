"""Gate the public diagnostic/auth-info paths on the DEVICE (Phase 4).

Device port of the cloud test_health_gating.py (same contract, device
differences noted):
- GET /system/health answers an anonymous caller with liveness plus one
  boolean ({ok, overall, generated_at} plus auth: {enforcement_enabled});
  the full report needs a session, a service token, a developer token, or
  loopback. On this box the full report carries LIVE venue state (MT5
  availability, reconciliation passes, history sync), so the strip matters
  more here, not less. The one boolean names no principal, no tenancy
  model and no venue state.
- GET /openapi.json, /docs, /redoc, /auth/session, /auth/rate-limit need a
  session (a service token also reads); anonymous callers get 401.
- GET /auth/firebase/policy stays open HERE: Firebase is still live on the
  device until the separate Firebase-removal patch is applied. When that
  patch landed, so test_firebase_policy_is_gone below asserts the
  middleware's 401 instead. There is no Cognito on this box, so there is
  no cognito-policy test.

Hermetic like the other auth tests: temp DB via conftest, temp revocation
file, enforcement explicitly ON here (the gate is what is being pinned).
"""

import os
import tempfile

import pytest
from fastapi.testclient import TestClient

import operations.api as api
from governance.auth import auth as auth_svc
from governance.identity import (
    IdentityService,
    SubscriptionPlan,
    identity as _global_identity,
)


@pytest.fixture()
def client():
    return TestClient(api.app)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """No identity or credential may leak between tests here either."""
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.delenv("AUTH_SERVICE_TOKEN", raising=False)
    monkeypatch.delenv("IDENTITY_PRIMARY_EMAIL", raising=False)
    monkeypatch.setenv("TRADERAIG_REVOCATION_FILE",
                       os.path.join(tempfile.mkdtemp(prefix="revocations-"),
                                    "session_revocations.json"))
    users = dict(_global_identity._users)
    subs = dict(_global_identity._subscriptions)
    try:
        yield
    finally:
        _global_identity._users.clear()
        _global_identity._users.update(users)
        _global_identity._subscriptions.clear()
        _global_identity._subscriptions.update(subs)


@pytest.fixture()
def operator(monkeypatch):
    """One user on a fresh identity store + a session token for them."""
    svc = IdentityService()
    svc.rehydrate()
    user = svc.create_user(email="gate-op@x.com", display_name="Op",
                           plan=SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setattr(_global_identity, "_users", svc._users)
    monkeypatch.setattr(_global_identity, "_subscriptions", svc._subscriptions)
    monkeypatch.setattr(_global_identity, "_audit", svc._audit)
    token, _ = auth_svc.issue(user.user_id)
    return user, {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def service_headers(monkeypatch):
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "test-service-token-123")
    return {"X-Service-Token": "test-service-token-123"}


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# /system/health: liveness for anonymous callers, full report for the rest
# ---------------------------------------------------------------------------

def test_anonymous_health_is_liveness_only(client):
    res = client.get("/system/health")
    assert res.status_code == 200
    body = res.json()
    assert set(body.keys()) == {"ok", "overall", "generated_at", "auth"}
    assert isinstance(body["ok"], bool)
    assert body["overall"] in ("Healthy", "Degraded", "Disconnected", "Error")
    # The liveness response carries exactly one auth field: whether the
    # session gate is on. Everything else stays stripped.
    assert body["auth"] == {"enforcement_enabled": True}
    for leaked in ("components", "tenancy", "governance",
                   "mt5_history_sync"):
        assert leaked not in body, leaked


def test_anonymous_health_reports_enforcement_off(monkeypatch, client):
    """With TRADERAIG_AUTH=0 the liveness boolean is False, not absent."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    body = client.get("/system/health").json()
    assert set(body.keys()) == {"ok", "overall", "generated_at", "auth"}
    assert body["auth"] == {"enforcement_enabled": False}


def test_authenticated_health_is_full(client, operator):
    _, headers = operator
    body = client.get("/system/health", headers=headers).json()
    for key in ("components", "tenancy", "auth", "governance",
                "mt5_history_sync", "overall", "generated_at"):
        assert key in body, key
    assert "ownership_enforced_on" in body["tenancy"]
    assert "open_paths" in body["auth"]


def test_service_token_health_is_full(client, service_headers):
    body = client.get("/system/health", headers=service_headers).json()
    assert "components" in body and "tenancy" in body and "auth" in body


def test_health_full_for_unit():
    """The credential/loopback decision, including a spoofed X-Forwarded-For."""
    from types import SimpleNamespace

    def _req(session=None, auth_kind=None, host="203.0.113.7", headers=None):
        return SimpleNamespace(
            state=SimpleNamespace(session=session, auth_kind=auth_kind),
            client=SimpleNamespace(host=host),
            headers=headers or {})

    assert api._health_full_for(_req(session=object())) is True
    for kind in ("service", "api_token", "mt5_boot"):
        assert api._health_full_for(_req(auth_kind=kind)) is True
    assert api._health_full_for(_req(host="127.0.0.1")) is True
    assert api._health_full_for(_req(host="::1")) is True
    assert api._health_full_for(_req()) is False
    assert api._health_full_for(_req(auth_kind="invalid")) is False
    # A caller-controlled header must never claim loopback.
    assert api._health_full_for(
        _req(headers={"X-Forwarded-For": "127.0.0.1"})) is False


def test_open_paths_no_longer_lists_gated(client, operator):
    _, headers = operator
    paths = client.get("/system/health", headers=headers).json()["auth"]["open_paths"]
    for gated in ("/auth/session", "/auth/rate-limit", "/docs",
                  "/openapi.json", "/redoc"):
        assert gated not in paths, gated
    for kept in ("/system/health", "/auth/login",
                 "/site", "/payments/webhook"):
        assert kept in paths, kept
    # The Firebase policy route is gone with the Firebase removal: it is
    # neither kept open nor gated, it simply is not listed at all.
    assert "/auth/firebase/policy" not in paths


# ---------------------------------------------------------------------------
# docs + schema: gated like any other read
# ---------------------------------------------------------------------------

def test_anonymous_docs_are_401(client):
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(path).status_code == 401, path


def test_authenticated_openapi_is_200(client, operator):
    _, headers = operator
    res = client.get("/openapi.json", headers=headers)
    assert res.status_code == 200
    assert "/system/health" in res.json()["paths"]


# ---------------------------------------------------------------------------
# /auth/session: a caller holding a token asks it; holding nothing learns nothing
# ---------------------------------------------------------------------------

def test_anonymous_auth_session_is_401(client):
    assert client.get("/auth/session").status_code == 401


def test_authenticated_auth_session(client, operator):
    user, headers = operator
    res = client.get("/auth/session", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["authenticated"] is True
    assert body["user_id"] == user.user_id
    assert "server_selected_principal" not in body


def test_invalid_token_auth_session_is_401(client):
    res = client.get("/auth/session",
                     headers=_bearer("v1.bad.bad"))
    assert res.status_code == 401


# ---------------------------------------------------------------------------
# /auth/rate-limit: gated; the 429 response carries the retry time instead
# ---------------------------------------------------------------------------

def test_anonymous_rate_limit_is_401(client):
    assert client.get("/auth/rate-limit").status_code == 401


def test_authenticated_rate_limit_is_200(client, operator):
    _, headers = operator
    body = client.get("/auth/rate-limit", headers=headers).json()
    assert body["ok"] is True
    assert body["max_attempts"] == 10


# ---------------------------------------------------------------------------
# the login flow itself is untouched
# ---------------------------------------------------------------------------

def test_login_still_works(client):
    res = client.post("/auth/login", json={})
    assert res.status_code == 401
    assert res.json()["detail"] == "invalid credentials"


def test_firebase_policy_is_gone(client):
    # Route removed by the Firebase cancellation: no session, no route, 401
    # from the middleware before routing (a nonexistent path answers the
    # same) -- this file runs with enforcement ON, so the gate answers
    # before the router ever sees the path, exactly like the cloud file.
    assert client.get("/auth/firebase/policy").status_code == 401
