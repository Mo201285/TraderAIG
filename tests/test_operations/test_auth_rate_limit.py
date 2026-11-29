"""Public auth endpoints fail closed under repeated failure.

The three doors that need no session -- password login, Cognito exchange and
owner password recovery -- are the only ones exposed to brute force and
credential stuffing. This file pins that a spent failure budget is refused with
a structured 429 *before* any credential verifier runs, that a real success
forgives the target but not the source, and that every refusal spends exactly
one attempt. The limiter itself is tested as a standalone sliding-window
counter so its arithmetic is not hidden behind HTTP.
"""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    return TestClient(app)


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    import os
    import tempfile

    from governance.auth import auth as auth_svc
    from governance.identity import identity

    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    monkeypatch.delenv("AUTH_SERVICE_TOKEN", raising=False)
    monkeypatch.setenv("TRADERAIG_REVOCATION_FILE", os.path.join(
        tempfile.mkdtemp(prefix="rate-revocations-"), "revocations.json"))
    users = dict(identity._users)
    subs = dict(identity._subscriptions)
    revoked = set(auth_svc._revoked)
    revoked_expiry = dict(auth_svc._revoked_expiry)
    secret, persistent = auth_svc._secret, auth_svc._secret_persistent
    try:
        yield
    finally:
        identity._users.clear()
        identity._users.update(users)
        identity._subscriptions.clear()
        identity._subscriptions.update(subs)
        auth_svc._revoked.clear()
        auth_svc._revoked.update(revoked)
        auth_svc._revoked_expiry.clear()
        auth_svc._revoked_expiry.update(revoked_expiry)
        auth_svc._secret, auth_svc._secret_persistent = secret, persistent


@pytest.fixture()
def limiter(monkeypatch):
    """A small controllable budget injected into the routes."""
    from governance.auth_rate_limit import AuthAttemptLimiter

    small = AuthAttemptLimiter(max_attempts=3, window_seconds=300.0)
    monkeypatch.setattr("operations.api._auth_attempt_limiter", lambda: small)
    return small


def _user(client, monkeypatch, password="correct-horse-battery"):
    email = f"rate{time.time_ns()}@x.co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", email)
    client.post("/auth/password", json={"password": password})
    return uid, email, password


# ---------------------------------------------------------------------------
# the limiter as a standalone counter
# ---------------------------------------------------------------------------


def test_budget_counts_failures_and_reports_a_retry_hint():
    from governance.auth_rate_limit import AuthAttemptLimiter

    lim = AuthAttemptLimiter(max_attempts=2, window_seconds=100.0)
    at = 1_000_000.0
    assert lim.is_limited("ip", "id", now=at) is None
    lim.record_failure("ip", "id", now=at)
    lim.record_failure("ip", "id", now=at + 1)
    retry = lim.is_limited("ip", "id", now=at + 1)
    assert retry is not None and 0 < retry <= 100.0
    # Success clears only the keys the caller names; the IP key survives.
    lim.clear("id")
    assert lim.is_limited("id", now=at + 1) is None
    assert lim.is_limited("ip", now=at + 1) is not None


def test_window_slides_old_failures_out():
    from governance.auth_rate_limit import AuthAttemptLimiter

    lim = AuthAttemptLimiter(max_attempts=2, window_seconds=10.0)
    lim.record_failure("ip", now=1_000.0)
    lim.record_failure("ip", now=1_001.0)
    assert lim.is_limited("ip", now=1_009.0) is not None
    assert lim.is_limited("ip", now=1_011.0) is None


def test_each_key_has_its_own_budget_and_the_longest_hint_wins():
    from governance.auth_rate_limit import AuthAttemptLimiter

    lim = AuthAttemptLimiter(max_attempts=2, window_seconds=100.0)
    lim.record_failure("ip", now=1_000.0)
    lim.record_failure("ip", now=1_050.0)   # frees at 1_100
    lim.record_failure("id", now=1_090.0)   # frees at 1_190
    lim.record_failure("id", now=1_095.0)
    retry = lim.is_limited("ip", "id", now=1_096.0)
    # The ip budget already freed; the id budget is the one still spent.
    assert retry is not None and 90 < retry <= 100.0


def test_configuration_fails_closed_on_invalid_limits():
    from governance.auth_rate_limit import AuthAttemptLimiter

    with pytest.raises(ValueError):
        AuthAttemptLimiter(max_attempts=0)
    with pytest.raises(ValueError):
        AuthAttemptLimiter(max_attempts=3, window_seconds=float("nan"))
    with pytest.raises(ValueError):
        AuthAttemptLimiter(max_attempts=3, window_seconds=-1)


def test_policy_is_truthful_and_secret_free():
    from governance.auth_rate_limit import auth_attempt_limiter

    body = auth_attempt_limiter.policy()
    assert body["durable"] is True
    assert body["distributed"] is True
    assert body["shared_store"] is True
    assert body["degraded"] is False
    assert body["counts"] == "failed_attempts_only"
    assert "secret" not in str(body).lower()


# ---------------------------------------------------------------------------
# the shared, cross-worker failure ledger
# ---------------------------------------------------------------------------


def _shared_pair(max_attempts=2):
    from governance.auth_rate_limit import AuthAttemptLimiter
    from persistence.repositories_auth import AuthRateAttemptRepository

    store = AuthRateAttemptRepository()
    return (AuthAttemptLimiter(max_attempts=max_attempts, window_seconds=300.0,
                               shared_store=store),
            AuthAttemptLimiter(max_attempts=max_attempts, window_seconds=300.0,
                               shared_store=store))


def test_shared_budget_is_visible_across_limiter_instances():
    """Two workers share one failure budget through the durable ledger."""
    first, second = _shared_pair()
    key = f"auth:test:cross:{time.time_ns()}"
    try:
        assert first.is_limited(key) is None
        assert second.is_limited(key) is None
        first.record_failure(key)
        second.record_failure(key)
        # Each instance wrote only one local failure, but the shared ledger
        # holds both, so both workers now refuse the same budget.
        assert second.is_limited(key) is not None
        assert first.is_limited(key) is not None
    finally:
        first.clear(key)


def test_shared_success_forgiveness_is_cross_instance():
    """A real success clears the target for every worker, not just its own."""
    attacker, owner = _shared_pair()
    key = f"auth:test:forgive:{time.time_ns()}"
    try:
        attacker.record_failure(key)
        attacker.record_failure(key)
        assert owner.is_limited(key) is not None
        owner.clear(key)  # authenticated success on another worker
        assert attacker.is_limited(key) is None
        assert owner.is_limited(key) is None
    finally:
        attacker.clear(key)


def test_shared_repository_counts_only_rows_newer_than_cutoff():
    from persistence.repositories_auth import AuthRateAttemptRepository

    repo = AuthRateAttemptRepository()
    key = f"auth:test:window:{time.time_ns()}"
    try:
        repo.add(key, 1_000.0)
        repo.add(key, 1_010.0)
        assert repo.count_since(key, 999.0)[0] == 2
        assert repo.count_since(key, 1_005.0)[0] == 1
        count, oldest = repo.count_since(key, 1_005.0)
        assert count == 1 and oldest == 1_010.0
        assert repo.count_since(key, 1_020.0) == (0, None)
    finally:
        repo.clear(key)


def test_shared_store_failure_degrades_to_local_and_reports_it():
    from governance.auth_rate_limit import AuthAttemptLimiter

    class BrokenStore:
        def add(self, key, at):
            raise RuntimeError("store down")

        def count_since(self, key, cutoff):
            raise RuntimeError("store down")

        def clear(self, key):
            raise RuntimeError("store down")

        def reset(self):
            raise RuntimeError("store down")

    lim = AuthAttemptLimiter(max_attempts=2, window_seconds=100.0,
                             shared_store=BrokenStore())
    # The in-process backstop still enforces the budget, so a DB hiccup does not
    # lock every legitimate user out of login.
    lim.record_failure("k")
    lim.record_failure("k")
    assert lim.is_limited("k") is not None
    body = lim.policy()
    assert body["degraded"] is True
    assert body["distributed"] is True  # configured, but loudly degraded
    assert "degraded" in body["note"]
    assert "WARNING" in body["note"]


# ---------------------------------------------------------------------------
# login route
# ---------------------------------------------------------------------------


def test_login_route_writes_failures_to_the_shared_ledger(client):
    """The real route (no injected limiter) spends the durable shared budget."""
    from governance.auth_rate_limit import (
        AuthAttemptLimiter,
        auth_attempt_limiter,
    )
    from persistence.repositories_auth import AuthRateAttemptRepository

    email = f"shared-{time.time_ns()}@x.co"
    key = f"auth:login:id:{email.lower()}"
    assert auth_attempt_limiter.is_limited(key) is None
    failed = client.post("/auth/login", json={"email": email, "password": "wrong"})
    assert failed.status_code == 401

    # The singleton's own budget (10) is not spent by one failure, but a fresh
    # limiter over the same durable ledger with a budget of one sees it.
    assert auth_attempt_limiter.is_limited(key) is None
    observer = AuthAttemptLimiter(max_attempts=1, window_seconds=300.0,
                                  shared_store=AuthRateAttemptRepository())
    assert observer.is_limited(key) is not None


def test_repeated_bad_logins_are_refused_before_verification(
        client, limiter, monkeypatch):
    from governance import identity as identity_mod

    calls = {"n": 0}
    real = identity_mod.identity.verify_password

    def _counting(email, password):
        calls["n"] += 1
        return real(email, password)

    monkeypatch.setattr(identity_mod.identity, "verify_password", _counting)
    email = "grind@example.com"
    for _ in range(3):
        assert client.post("/auth/login", json={
            "email": email, "password": "wrong"}).status_code == 401
    assert calls["n"] == 3

    throttled = client.post("/auth/login", json={
        "email": email, "password": "wrong"})
    assert throttled.status_code == 429
    body = throttled.json()
    assert body["reason"] == "too_many_attempts"
    assert body["retry_after_seconds"] >= 1
    assert "token" not in body
    # The verifier was never reached on the throttled request.
    assert calls["n"] == 3


def _clear_ip_budget(limiter):
    """Drop only the source-IP keys so a test can isolate the identifier budget."""
    for key in list(limiter._attempts):
        if ":ip:" in key:
            limiter.clear(key)


def test_login_budget_is_per_email_case_insensitive(client, limiter):
    for email in ("Victim@Example.com", "victim@example.com",
                  "VICTIM@example.com"):
        assert client.post("/auth/login", json={
            "email": email, "password": "wrong"}).status_code == 401
        _clear_ip_budget(limiter)
    # The identifier budget is spent (all three casings share it). With a fresh
    # IP budget, only the per-email key can refuse this one.
    assert client.post("/auth/login", json={
        "email": "victim@example.com", "password": "wrong"}).status_code == 429


def test_login_has_a_per_ip_budget_across_distinct_emails(client, limiter):
    for email in ("a@example.com", "b@example.com", "c@example.com"):
        assert client.post("/auth/login", json={
            "email": email, "password": "wrong"}).status_code == 401
    # Each email has its own fresh budget, but the shared source IP is spent.
    assert client.post("/auth/login", json={
        "email": "d@example.com", "password": "wrong"}).status_code == 429


def test_a_real_login_forgives_the_email_but_not_the_source(
        client, limiter, monkeypatch):
    uid, email, password = _user(client, monkeypatch)
    for _ in range(2):
        assert client.post("/auth/login", json={
            "email": email, "password": "wrong"}).status_code == 401
    ok = client.post("/auth/login", json={"email": email, "password": password})
    assert ok.status_code == 200 and ok.json()["user_id"] == uid
    # The email budget was cleared by success; the IP budget still has 2 hits.
    assert client.post("/auth/login", json={
        "email": "someone-else@example.com", "password": "wrong"}).status_code == 401
    assert client.post("/auth/login", json={
        "email": "yet-another@example.com", "password": "wrong"}).status_code == 429


def test_auth_rate_limit_policy_is_open_and_truthful(client):
    body = client.get("/auth/rate-limit").json()
    assert body["ok"] is True
    assert body["enforcement"] == "shared_db_with_in_process_backstop"
    assert body["distributed"] is True
    assert body["durable"] is True
    assert body["trade_authority"] == "risk/governor.py"


def test_rate_limit_policy_needs_a_session_when_enforced(client,
                                                        monkeypatch):
    """The lockout budget is no longer world-readable: a caller that just got
    a 429 reads WHY with a session -- the 429 response itself already carries
    `retry_after_seconds`, so an unauthenticated caller is not left blind.
    The endpoint answers 401 without a credential, 200 with one."""
    from governance.auth import auth as auth_svc

    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    uid = client.post("/users", json={"email": "ratelimit@x.co"}
                      ).json()["user_id"]
    monkeypatch.setenv("TRADERAIG_AUTH", "1")

    assert client.get("/auth/rate-limit").status_code == 401
    response = client.get("/auth/rate-limit",
                          headers={"Authorization":
                                   f"Bearer {auth_svc.issue(uid)[0]}"})
    assert response.status_code == 200
    assert response.json()["ok"] is True


# ---------------------------------------------------------------------------
# token-exchange and recovery routes
# ---------------------------------------------------------------------------


def test_repeated_bad_cognito_tokens_are_refused(client, limiter, monkeypatch):
    from governance import cognito_auth

    def _reject(_token):
        raise cognito_auth.CognitoAuthError("invalid_id_token", status_code=401)

    monkeypatch.setattr(cognito_auth, "verify_id_token", _reject)
    for _ in range(3):
        assert client.post("/auth/cognito", json={
            "id_token": "bad"}).status_code == 401
    throttled = client.post("/auth/cognito", json={"id_token": "bad"})
    assert throttled.status_code == 429
    assert throttled.json()["reason"] == "too_many_attempts"


def test_repeated_failed_recoveries_are_refused_deployment_wide(
        client, limiter, monkeypatch):
    from governance import cognito_auth

    def _reject(_token):
        raise cognito_auth.CognitoAuthError("invalid_id_token", status_code=401)

    monkeypatch.setattr(cognito_auth, "verify_id_token", _reject)
    for _ in range(3):
        assert client.post("/auth/password/recover", json={
            "password": "long-enough-password", "id_token": "bad",
            "provider": "cognito"}).status_code == 401
    throttled = client.post("/auth/password/recover", json={
        "password": "long-enough-password", "id_token": "bad",
        "provider": "cognito"})
    assert throttled.status_code == 429
    assert throttled.json()["reason"] == "too_many_attempts"
    assert "token" not in throttled.json()
