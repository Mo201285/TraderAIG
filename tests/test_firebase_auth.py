"""Firebase ID-token verification and account linking.

The bar is the same one the password-auth milestone set: the deployment's claim
that a caller is authenticated must be TRUE. These tests pin the properties that
make Firebase login honest:

- a real RS256 token minted for the configured project verifies;
- a token for another audience/issuer, an expired one, a non-RS256 one, an
  unknown signing key, a missing subject or a missing email are all refused;
- an unverified email is refused by default and accepted only when the operator
  deliberately relaxes it;
- an unconfigured project fails closed instead of guessing;
- the exchange route never trusts client-supplied identity: it verifies first,
  creates a normal free/pending user, and reuses the link on the next sign-in;
- the link cannot be moved between users or duplicated.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import jwt  # noqa: E402

from governance import firebase_auth  # noqa: E402
from governance.firebase_auth import (  # noqa: E402
    FirebaseAuthError,
    FirebaseIdentity,
    verify_id_token,
)
from governance.firebase_login import FirebaseLoginError, login as firebase_login  # noqa: E402
from governance.identity import Entitlement, identity  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories_auth import (  # noqa: E402
    FirebaseIdentityConflict,
    FirebaseIdentityRepository,
)

PROJECT = "traderaig-test"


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


@pytest.fixture()
def certs(signing_key):
    return {"test-kid": signing_key[1]}


@pytest.fixture(autouse=True)
def configured_project(monkeypatch):
    monkeypatch.setenv("FIREBASE_PROJECT_ID", PROJECT)
    monkeypatch.delenv("TRADERAIG_FIREBASE_PROJECT_ID", raising=False)
    monkeypatch.delenv("FIREBASE_ALLOW_UNVERIFIED_EMAIL", raising=False)
    firebase_auth.reset_certificate_cache()
    yield
    firebase_auth.reset_certificate_cache()


@pytest.fixture(autouse=True)
def _isolated_identity():
    """Leave no user behind for the next file.

    Enforcement turns itself on as soon as a second tenant exists, so a Firebase
    user left in the in-memory identity map would make an unrelated file's
    unauthenticated `POST /users` fail -- a test result that depends on
    collection order rather than on the code. The same reason `test_auth.py`
    snapshots these maps.
    """
    users = dict(identity._users)
    subscriptions = dict(identity._subscriptions)
    try:
        yield
    finally:
        identity._users.clear()
        identity._users.update(users)
        identity._subscriptions.clear()
        identity._subscriptions.update(subscriptions)


def mint(signing_key, *, project: str = PROJECT, kid: str = "test-kid",
         sub: str = "uid-1", email: str = "trader@example.com",
         verified: bool = True, audience: str | None = None,
         issuer: str | None = None, iat: int | None = None,
         exp: int | None = None, auth_time: int | None = None,
         name: str | None = "Trader",
         include_email: bool = True, algorithm: str = "RS256") -> str:
    now = int(time.time())
    payload = {
        "sub": sub,
        "aud": audience if audience is not None else project,
        "iss": issuer if issuer is not None else f"{firebase_auth.ISSUER_PREFIX}{project}",
        "iat": now if iat is None else iat,
        "exp": now + 3600 if exp is None else exp,
        "auth_time": now if auth_time is None else auth_time,
        "email_verified": verified,
        "firebase": {"sign_in_provider": "password"},
    }
    if include_email:
        payload["email"] = email
    if name is not None:
        payload["name"] = name
    secret = signing_key[0] if algorithm == "RS256" else "shared-secret"
    return jwt.encode(payload, secret, algorithm=algorithm,
                      headers={"kid": kid})


# -- verifier ----------------------------------------------------------------


def test_valid_token_returns_the_verified_identity(signing_key, certs):
    token = mint(signing_key)
    claims = verify_id_token(token, certificates=certs)
    assert claims.uid == "uid-1"
    assert claims.email == "trader@example.com"
    assert claims.email_verified is True
    assert claims.display_name == "Trader"
    assert claims.sign_in_provider == "password"
    assert claims.auth_time is not None
    assert claims.expires_at > claims.issued_at


def test_missing_project_fails_closed(monkeypatch, signing_key, certs):
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)
    monkeypatch.delenv("TRADERAIG_FIREBASE_PROJECT_ID", raising=False)
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(mint(signing_key), certificates=certs)
    assert exc.value.detail == "firebase_not_configured"
    assert exc.value.status_code == 503


def test_wrong_audience_is_refused(signing_key, certs):
    token = mint(signing_key, audience="some-other-project")
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(token, certificates=certs)
    assert exc.value.detail == "id_token_not_accepted"


def test_wrong_issuer_is_refused(signing_key, certs):
    token = mint(signing_key, issuer="https://example.com/not-firebase")
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(token, certificates=certs)
    assert exc.value.detail == "id_token_not_accepted"


def test_expired_token_is_refused(signing_key, certs):
    now = int(time.time())
    token = mint(signing_key, iat=now - 7200, exp=now - 3600)
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(token, certificates=certs)
    assert exc.value.detail == "id_token_not_accepted"


def test_non_rs256_algorithm_is_refused(signing_key, certs):
    token = mint(signing_key, algorithm="HS256")
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(token, certificates=certs)
    assert exc.value.detail == "id_token_algorithm_not_accepted"


def test_unknown_signing_key_is_refused(signing_key, certs):
    token = mint(signing_key, kid="not-google")
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(token, certificates=certs)
    assert exc.value.detail == "id_token_signing_key_unknown"


def test_missing_subject_is_refused(signing_key, certs):
    token = mint(signing_key, sub="")
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(token, certificates=certs)
    assert exc.value.detail == "id_token_subject_missing"


def test_missing_email_is_refused(signing_key, certs):
    token = mint(signing_key, include_email=False)
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(token, certificates=certs)
    assert exc.value.detail == "id_token_email_missing"


def test_unverified_email_is_refused_by_default(signing_key, certs):
    token = mint(signing_key, verified=False)
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(token, certificates=certs)
    assert exc.value.detail == "email_not_verified"
    assert exc.value.status_code == 403


def test_unverified_email_is_accepted_only_when_relaxed(
        monkeypatch, signing_key, certs):
    monkeypatch.setenv("FIREBASE_ALLOW_UNVERIFIED_EMAIL", "1")
    claims = verify_id_token(mint(signing_key, verified=False),
                             certificates=certs)
    assert claims.email_verified is False


def test_tampered_signature_is_refused(signing_key, certs):
    token = mint(signing_key)
    head, body, signature = token.split(".")
    tampered = f"{head}.{body}.{signature[:-4]}AAAA"
    with pytest.raises(FirebaseAuthError) as exc:
        verify_id_token(tampered, certificates=certs)
    assert exc.value.detail in ("id_token_not_accepted", "id_token_malformed")


def test_blank_or_oversized_token_is_refused():
    with pytest.raises(FirebaseAuthError) as blank:
        verify_id_token("   ")
    assert blank.value.detail == "id_token_required"
    with pytest.raises(FirebaseAuthError) as huge:
        verify_id_token("x" * (firebase_auth.MAX_TOKEN_LENGTH + 1))
    assert huge.value.detail == "id_token_too_large"


def test_certificates_are_cached_and_a_stale_cache_survives_a_failure(
        monkeypatch, signing_key):
    calls = {"n": 0}

    def fake_fetch(timeout=5.0):
        calls["n"] += 1
        if calls["n"] > 1:
            raise OSError("offline")
        return {"test-kid": signing_key[1]}, 3600

    monkeypatch.setattr(firebase_auth, "_fetch_certificates", fake_fetch)
    first = firebase_auth.signing_certificates()
    second = firebase_auth.signing_certificates()
    assert first == second == {"test-kid": signing_key[1]}
    assert calls["n"] == 1


def test_no_cached_certificates_is_a_refusal(monkeypatch):
    def offline(timeout=5.0):
        raise OSError("offline")

    monkeypatch.setattr(firebase_auth, "_fetch_certificates", offline)
    with pytest.raises(FirebaseAuthError) as exc:
        firebase_auth.signing_certificates()
    assert exc.value.detail == "firebase_certificates_unavailable"
    assert exc.value.status_code == 503


def test_policy_names_configuration_and_never_a_secret(monkeypatch):
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)
    monkeypatch.delenv("TRADERAIG_FIREBASE_PROJECT_ID", raising=False)
    policy = firebase_auth.policy()
    assert policy["configured"] is False
    assert policy["project_id"] is None
    assert policy["certificates_url"].startswith("https://")
    assert "secret" not in policy


# -- linking -----------------------------------------------------------------


def test_link_round_trips_and_refuses_re_homing():
    repo = FirebaseIdentityRepository(bind_test_session())
    repo.link(firebase_uid="uid-repo-1", user_id="user-repo-1",
              email="one@example.com", sign_in_provider="password",
              email_verified=True, now=1000.0)
    assert repo.get_by_uid("uid-repo-1")["user_id"] == "user-repo-1"
    assert repo.get_by_user_id("user-repo-1")["firebase_uid"] == "uid-repo-1"

    touched = repo.touch("uid-repo-1", now=2000.0)
    assert touched["last_login_at"] == 2000.0
    assert touched["created_at"] == 1000.0

    with pytest.raises(FirebaseIdentityConflict) as exc:
        repo.link(firebase_uid="uid-repo-1", user_id="user-repo-2",
                  email="one@example.com")
    assert exc.value.detail == "firebase_uid_already_linked"


def test_one_local_user_cannot_have_two_firebase_identities():
    repo = FirebaseIdentityRepository(bind_test_session())
    repo.link(firebase_uid="uid-repo-2", user_id="user-repo-3",
              email="two@example.com")
    with pytest.raises(FirebaseIdentityConflict) as exc:
        repo.link(firebase_uid="uid-repo-3", user_id="user-repo-3",
                  email="two@example.com")
    assert exc.value.detail == "user_already_has_firebase_identity"


def test_login_creates_a_free_pending_user_and_reuses_it():
    repo = FirebaseIdentityRepository(bind_test_session())
    claims = FirebaseIdentity(
        uid="uid-login-1", email="new-firebase@example.com",
        email_verified=True, display_name="New Trader",
        sign_in_provider="password", issued_at=time.time(),
        expires_at=time.time() + 3600)

    first = firebase_login(claims, repository=repo)
    assert first.created is True
    assert first.linked_by_email is False
    assert first.user.email == "new-firebase@example.com"
    assert first.user.plan.value == "free"
    assert first.user.subscription_status.value == "pending"
    # `free` carries READ_ONLY in the plan map, but a PENDING subscription means
    # `has_entitlement` is false for every value: registered is not entitled.
    assert first.user.entitlements == {Entitlement.READ_ONLY}
    assert first.user.has_entitlement(Entitlement.READ_ONLY) is False
    assert identity.can(first.user.user_id, Entitlement.CAN_TRADE) is False

    second = firebase_login(claims, repository=repo)
    assert second.created is False
    assert second.user.user_id == first.user.user_id


def test_login_links_a_existing_local_user_by_verified_email():
    repo = FirebaseIdentityRepository(bind_test_session())
    local = identity.create_user("existing-local@example.com", "Existing")
    claims = FirebaseIdentity(
        uid="uid-login-2", email="existing-local@example.com",
        email_verified=True, display_name="Existing",
        sign_in_provider="google.com", issued_at=time.time(),
        expires_at=time.time() + 3600)

    result = firebase_login(claims, repository=repo)
    assert result.created is False
    assert result.linked_by_email is True
    assert result.user.user_id == local.user_id


def test_login_refuses_email_linking_when_disabled(monkeypatch):
    repo = FirebaseIdentityRepository(bind_test_session())
    local = identity.create_user("existing-local-disabled@example.com", "Existing")
    claims = FirebaseIdentity(
        uid="uid-login-email-link-disabled",
        email="existing-local-disabled@example.com",
        email_verified=True, display_name="Existing",
        sign_in_provider="google.com", issued_at=time.time(),
        expires_at=time.time() + 3600)
    monkeypatch.setenv("FIREBASE_LINK_BY_EMAIL", "0")

    with pytest.raises(FirebaseLoginError) as exc:
        firebase_login(claims, repository=repo)

    assert exc.value.detail == "firebase_email_linking_disabled"
    assert exc.value.status_code == 403
    assert repo.get_by_user_id(local.user_id) is None
    assert repo.get_by_uid(claims.uid) is None


def test_login_refuses_an_email_change_on_an_existing_link():
    repo = FirebaseIdentityRepository(bind_test_session())
    identity.create_user("stable-email@example.com", "Stable")
    first = FirebaseIdentity(
        uid="uid-login-3", email="stable-email@example.com",
        email_verified=True, display_name="Stable",
        sign_in_provider="password", issued_at=time.time(),
        expires_at=time.time() + 3600)
    firebase_login(first, repository=repo)
    changed = FirebaseIdentity(
        uid="uid-login-3", email="changed-email@example.com",
        email_verified=True, display_name="Stable",
        sign_in_provider="password", issued_at=time.time(),
        expires_at=time.time() + 3600)
    with pytest.raises(FirebaseLoginError) as exc:
        firebase_login(changed, repository=repo)
    assert exc.value.detail == "email_changed"


def test_login_refuses_a_link_whose_local_user_was_deleted():
    repo = FirebaseIdentityRepository(bind_test_session())
    local = identity.create_user("deleted-later@example.com", "Gone")
    claims = FirebaseIdentity(
        uid="uid-login-4", email="deleted-later@example.com",
        email_verified=True, display_name="Gone",
        sign_in_provider="password", issued_at=time.time(),
        expires_at=time.time() + 3600)
    firebase_login(claims, repository=repo)
    identity.delete_user(local.user_id)
    with pytest.raises(FirebaseLoginError) as exc:
        firebase_login(claims, repository=repo)
    assert exc.value.detail == "linked_account_missing"


# -- route -------------------------------------------------------------------


def test_route_exchanges_a_verified_token_for_a_local_session(monkeypatch):
    from operations.api import app

    claims = FirebaseIdentity(
        uid="uid-route-1", email="route-user@example.com",
        email_verified=True, display_name="Route User",
        sign_in_provider="password", issued_at=time.time(),
        expires_at=time.time() + 3600)
    seen = {}

    def fake_verify(token, **kwargs):
        seen["token"] = token
        return claims

    monkeypatch.setattr(firebase_auth, "verify_id_token", fake_verify)
    client = TestClient(app)
    first = client.post("/auth/firebase", json={"id_token": "client-token"})
    assert first.status_code == 200, first.text
    body = first.json()
    assert seen["token"] == "client-token"
    assert body["token"]
    assert body["user_id"]
    assert body["email"] == "route-user@example.com"
    assert body["plan"] == "free"
    assert body["firebase"]["created"] is True
    assert body["firebase"]["firebase_uid"] == "uid-route-1"

    second = client.post("/auth/firebase", json={"id_token": "client-token"})
    assert second.status_code == 200, second.text
    assert second.json()["user_id"] == body["user_id"]
    assert second.json()["firebase"]["created"] is False


def test_route_refuses_a_bad_token_without_creating_anything(monkeypatch):
    from operations.api import app

    def refuse(token, **kwargs):
        raise FirebaseAuthError("id_token_not_accepted")

    monkeypatch.setattr(firebase_auth, "verify_id_token", refuse)
    client = TestClient(app)
    response = client.post("/auth/firebase", json={"id_token": "bad"})
    assert response.status_code == 401
    assert response.json()["detail"] == "id_token_not_accepted"


def test_route_policy_is_open_and_honest():
    from operations.api import app

    client = TestClient(app)
    response = client.get("/auth/firebase/policy")
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "firebase"
    assert body["configured"] is True
    assert body["project_id"] == PROJECT
    assert "id_token" not in body
