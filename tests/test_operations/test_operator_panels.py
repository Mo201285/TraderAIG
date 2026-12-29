"""Phase-1 operator panels: server claim, 404, closed schema, freshness.

Design: phase1-operator-design-2026-12-26.md. The properties pinned here
are the security contract, not the rendering:

- no Cognito ID token, a non-operator token, a local session alone, and a
  service token all receive **404** (never 403/401 that would announce the
  surface, and never data);
- an operator-group token verified server-side on every request receives
  counts/status payloads with ``Cache-Control: no-store``;
- non-GET methods on the panel path are 404, not 405;
- the flow-split payload structurally cannot carry performance fields and
  no payload can carry identifier fields -- a snapshot file containing one
  fails that panel closed by name;
- freshness is server-computed from source ``as_of``; a missing snapshot
  is ``unavailable`` with a named reason, never zero.
"""
from __future__ import annotations

import json
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt

from governance import cognito_auth
from governance.auth import auth as auth_svc
from operations import api as api_module
from operations import operator_panels
from operations.api import app

POOL = "eu-north-1_testpool"
CLIENT = "test-client-id"
ISSUER = f"https://cognito-idp.eu-north-1.amazonaws.com/{POOL}"


@pytest.fixture(scope="module")
def signing_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    return private_pem, public_pem


@pytest.fixture(autouse=True)
def configured(monkeypatch, signing_key, tmp_path):
    monkeypatch.setenv("COGNITO_USER_POOL_ID", POOL)
    monkeypatch.setenv("COGNITO_CLIENT_ID", CLIENT)
    monkeypatch.setenv("COGNITO_REGION", "eu-north-1")
    monkeypatch.setenv("TRADERAIG_OPERATOR_PANELS_DIR", str(tmp_path))
    cognito_auth.reset_key_cache()
    monkeypatch.setattr(
        cognito_auth, "signing_keys",
        lambda force=False: {"test-kid": signing_key[1]})
    yield tmp_path
    cognito_auth.reset_key_cache()


def _token(signing_key, *, groups=None, extra=None):
    now = int(time.time())
    claims = {
        "sub": "operator-sub",
        "email": "operator@example.com",
        "email_verified": True,
        "token_use": "id",
        "aud": CLIENT,
        "iss": ISSUER,
        "iat": now,
        "exp": now + 3600,
    }
    if groups is not None:
        claims["cognito:groups"] = groups
    if extra:
        claims.update(extra)
    return jwt.encode(claims, signing_key[0], algorithm="RS256",
                      headers={"kid": "test-kid"})


@pytest.fixture()
def client():
    return TestClient(app)


def test_no_token_is_404_not_401(client):
    response = client.get("/operator/panels/flow-split")
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"


def test_non_operator_token_is_404(client, signing_key):
    token = _token(signing_key, groups=["registered"])
    response = client.get(
        "/operator/panels/flow-split",
        headers={"X-Cognito-Id-Token": token})
    assert response.status_code == 404


def test_garbage_token_is_404(client):
    response = client.get(
        "/operator/panels/flow-split",
        headers={"X-Cognito-Id-Token": "not-a-token"})
    assert response.status_code == 404


def test_service_token_never_opens_panels(client, monkeypatch):
    monkeypatch.setenv("TRADERAIG_SERVICE_TOKEN", "machine-secret")
    assert auth_svc.service_token_allowed(
        "GET", "/operator/panels/flow-split") is False
    response = client.get(
        "/operator/panels/flow-split",
        headers={"X-Service-Token": "machine-secret"})
    assert response.status_code == 404


def test_operator_claim_opens_all_seven_panels(client, signing_key):
    token = _token(signing_key, groups=["operator"])
    for panel in operator_panels.PANEL_IDS:
        response = client.get(
            f"/operator/panels/{panel}",
            headers={"X-Cognito-Id-Token": token})
        assert response.status_code == 200, panel
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["panel"] == panel
        assert body["freshness"] in (
            "fresh", "stale", "unavailable", "fixed")
        assert operator_panels.validate_payload(panel, body) is None


def test_custom_operator_claim_opens_panels(client, signing_key):
    token = _token(signing_key, extra={"custom:operator": "true"})
    response = client.get(
        "/operator/panels/simulation",
        headers={"X-Cognito-Id-Token": token})
    assert response.status_code == 200
    assert response.json()["freshness"] == "fixed"
    assert response.json()["data"]["verdict"] == "P1_dead"


def test_unknown_panel_is_404_even_for_operator(client, signing_key):
    token = _token(signing_key, groups=["operator"])
    response = client.get(
        "/operator/panels/nope",
        headers={"X-Cognito-Id-Token": token})
    assert response.status_code == 404


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_non_get_is_404_not_405(client, signing_key, method):
    token = _token(signing_key, groups=["operator"])
    response = client.request(
        method, "/operator/panels/flow-split",
        headers={"X-Cognito-Id-Token": token})
    assert response.status_code == 404


def test_missing_snapshot_is_unavailable_named_never_zero(
        client, signing_key):
    token = _token(signing_key, groups=["operator"])
    body = client.get(
        "/operator/panels/flow-split",
        headers={"X-Cognito-Id-Token": token}).json()
    assert body["freshness"] == "unavailable"
    assert body["unavailable_reason"] == "snapshot_file_missing"
    assert body["data"] is None


def test_flow_split_snapshot_counts_only_and_freshness(
        client, signing_key, configured):
    now = time.time()
    (configured / "flow-split.json").write_text(json.dumps({
        "as_of": now - 60,
        "source": "flow-split collector state",
        "window_start": "2026-12-25T20:43:16+02:00",
        "candidates_v3": 12,
        "taken_p1_records": 4,
        "chain_ok": True,
        "minimums": {"eligible_days": 40, "v1_unique": 30,
                     "taken": 350, "v3_candidates": 800},
        "cap_days": 90,
        "unexpected_field": "dropped by allowlist",
    }), encoding="utf-8")
    token = _token(signing_key, groups=["operator"])
    body = client.get(
        "/operator/panels/flow-split",
        headers={"X-Cognito-Id-Token": token}).json()
    assert body["freshness"] == "fresh"
    assert body["data"]["candidates_v3"] == 12
    assert "unexpected_field" not in body["data"]


def test_flow_split_performance_key_fails_panel_closed(
        client, signing_key, configured):
    (configured / "flow-split.json").write_text(json.dumps({
        "as_of": time.time(), "source": "bad producer",
        "candidates_v3": 1, "pf": 1.5,
    }), encoding="utf-8")
    token = _token(signing_key, groups=["operator"])
    body = client.get(
        "/operator/panels/flow-split",
        headers={"X-Cognito-Id-Token": token}).json()
    assert body["freshness"] == "unavailable"
    assert body["unavailable_reason"] == "snapshot_forbidden_key:pf"
    assert body["data"] is None


def test_identifier_key_fails_any_panel_closed(
        client, signing_key, configured):
    (configured / "register-snapshot.json").write_text(json.dumps({
        "as_of": time.time(), "source": "bad producer",
        "accounts": {"حساب-أ": {"finished": 95}},
        "balance": 1000,
    }), encoding="utf-8")
    token = _token(signing_key, groups=["operator"])
    body = client.get(
        "/operator/panels/register-snapshot",
        headers={"X-Cognito-Id-Token": token}).json()
    assert body["freshness"] == "unavailable"
    assert body["unavailable_reason"] == "snapshot_forbidden_key:balance"


def test_stale_snapshot_is_named_stale(client, signing_key, configured):
    (configured / "scalping-collector.json").write_text(json.dumps({
        "as_of": time.time() - 3600,
        "source": "scalping collector state",
        "tick_records_total": 2893, "chain_ok": True,
    }), encoding="utf-8")
    token = _token(signing_key, groups=["operator"])
    body = client.get(
        "/operator/panels/scalping-collector",
        headers={"X-Cognito-Id-Token": token}).json()
    assert body["freshness"] == "stale"
    assert body["data"]["tick_records_total"] == 2893


def test_panel_path_own_auth_policy():
    # Own-auth route: session middleware must not 401 it (the handler
    # answers 404), and the machine token is never sufficient.
    assert auth_svc.requires_session(
        "GET", "/operator/panels/flow-split") is False
    assert auth_svc.requires_session(
        "POST", "/operator/panels/flow-split") is False
    assert auth_svc.service_token_allowed(
        "GET", "/operator/panels/flow-split") is False


# --- Coded refusal reasons (2026-12-26 repair carried into the repo) ---
# The response stays an indistinguishable 404; only a coded reason is
# logged server-side. Neither the token nor any identity (sub/email/groups)
# may appear in the log, on refusal or on serve.

class _RecordingLog:
    """Stand-in for operations.api's AsyncLogger (propagate=False, so
    caplog cannot see its records): records formatted messages only."""

    def __init__(self):
        self.messages = []

    def info(self, msg, *args):
        self.messages.append(msg % args if args else msg)

    @property
    def text(self):
        return "\n".join(self.messages)


@pytest.fixture()
def refusal_log(monkeypatch):
    api_module._OPERATOR_PANEL_ACCESS.clear()
    api_module._OPERATOR_PANEL_ACCESS.update({"served": 0, "refused_404": 0})
    recording = _RecordingLog()
    monkeypatch.setattr(api_module, "log", recording)
    return recording


def test_refusal_reason_no_token_coded_and_identity_free(
        client, refusal_log):
    assert client.get("/operator/panels/flow-split").status_code == 404
    assert "reason=no_token" in refusal_log.text
    assert api_module._OPERATOR_PANEL_ACCESS["no_token"] == 1


def test_refusal_reason_verify_failed_coded(client, refusal_log):
    response = client.get(
        "/operator/panels/flow-split",
        headers={"X-Cognito-Id-Token": "not-a-token"})
    assert response.status_code == 404
    assert "reason=verify_failed" in refusal_log.text
    assert "not-a-token" not in refusal_log.text


def test_refusal_reason_no_claim_coded(client, signing_key, refusal_log):
    token = _token(signing_key, groups=["registered"])
    response = client.get(
        "/operator/panels/flow-split",
        headers={"X-Cognito-Id-Token": token})
    assert response.status_code == 404
    assert "reason=no_claim" in refusal_log.text
    assert "operator-sub" not in refusal_log.text
    assert "operator@example.com" not in refusal_log.text


def test_refusal_reason_unknown_panel_and_non_get_not_found(
        client, signing_key, refusal_log):
    token = _token(signing_key, groups=["operator"])
    assert client.get(
        "/operator/panels/nope",
        headers={"X-Cognito-Id-Token": token}).status_code == 404
    assert client.post("/operator/panels/flow-split").status_code == 404
    assert refusal_log.text.count("reason=not_found") == 2


def test_served_log_carries_no_identity(client, signing_key, refusal_log):
    token = _token(signing_key, groups=["operator"])
    response = client.get(
        "/operator/panels/simulation",
        headers={"X-Cognito-Id-Token": token})
    assert response.status_code == 200
    assert "operator panel served panel=simulation" in refusal_log.text
    assert "operator-sub" not in refusal_log.text
    assert token not in refusal_log.text


def test_unknown_refusal_reason_coerced_never_logged(refusal_log):
    api_module._operator_panel_denied("evil-identity")
    assert "evil-identity" not in refusal_log.text
    assert "reason=not_found" in refusal_log.text
