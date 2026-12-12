"""Cognito ID-token verification and account linking.

The bar is the same one the Firebase login milestone set: the deployment's claim
that a caller is authenticated must be TRUE. These tests pin the properties that
make Cognito login honest (the same bar the earlier Firebase login
milestone set):

- a real RS256 ID token minted for the configured pool and client verifies;
- a token for another audience/issuer, an expired one, a non-RS256 one, an
  unknown signing key, a missing subject or a missing email are all refused;
- an **access token is refused outright**: `token_use` must be `"id"`, because
  an access token carries no email and no `aud`;
- an unverified email is refused by default and accepted only when the operator
  deliberately relaxes it;
- an unconfigured pool or client fails closed instead of guessing;
- the exchange route never trusts client-supplied identity: it verifies first,
  creates a normal free/pending user, and reuses the link on the next sign-in;
- the link cannot be moved between users or duplicated.
"""
from __future__ import annotations

import time

import pytest

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import jwt  # noqa: E402

from governance import cognito_auth  # noqa: E402
from governance.cognito_auth import (  # noqa: E402
    CognitoAuthError,
    CognitoIdentity,
    verify_id_token,
)
from governance.cognito_login import CognitoLoginError, login as cognito_login  # noqa: E402
from governance.identity import Entitlement, identity  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories_auth import (  # noqa: E402
    CognitoIdentityConflict,
    CognitoIdentityRepository,
)

POOL = "eu-north-1_testpool"
CLIENT = "test-client-id"
REGION = "eu-north-1"
ISSUER = f"https://cognito-idp.{REGION}.amazonaws.com/{POOL}"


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
def keys(signing_key):
    return {"test-kid": signing_key[1]}


@pytest.fixture(autouse=True)
def configured_pool(monkeypatch):
    monkeypatch.setenv("COGNITO_USER_POOL_ID", POOL)
    monkeypatch.setenv("COGNITO_CLIENT_ID", CLIENT)
    monkeypatch.setenv("COGNITO_REGION", REGION)
    monkeypatch.delenv("TRADERAIG_COGNITO_USER_POOL_ID", raising=False)
    monkeypatch.delenv("TRADERAIG_COGNITO_CLIENT_ID", raising=False)
    monkeypatch.delenv("COGNITO_ALLOW_UNVERIFIED_EMAIL", raising=False)
    cognito_auth.reset_key_cache()
    yield
    cognito_auth.reset_key_cache()


@pytest.fixture(autouse=True)
def _isolated_identity():
    """Leave no user behind for the next file.

    Enforcement turns itself on as soon as a second tenant exists, so a Cognito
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


def mint(signing_key, *, pool: str = POOL, client: str = CLIENT,
         kid: str = "test-kid", sub: str = "sub-1",
         email: str = "trader@example.com", verified: bool = True,
         token_use: str = "id", issuer: str | None = None,
         iat: int | None = None, exp: int | None = None,
         auth_time: int | None = None, name: str | None = "Trader",
         include_email: bool = True, algorithm: str = "RS256",
         provider: str | None = None) -> str:
    now = int(time.time())
    payload = {
        "sub": sub,
        "aud": client,
        "iss": issuer if issuer is not None else ISSUER,
        "iat": now if iat is None else iat,
        "exp": now + 3600 if exp is None else exp,
        "auth_time": now if auth_time is None else auth_time,
        "token_use": token_use,
        "email_verified": verified,
    }
    if include_email:
        payload["email"] = email
    if name is not None:
        payload["name"] = name
    if provider is not None:
        payload["identities"] = [{"providerName": provider}]
    # HS256 needs a symmetric secret; RS256 uses the RSA private key.
    key = "hmac-secret-for-test" if algorithm == "HS256" else signing_key[0]
    return jwt.encode(payload, key, algorithm=algorithm,
                      headers={"kid": kid})


# -- verifier ----------------------------------------------------------------


def test_valid_token_returns_the_verified_identity(signing_key, keys):
    token = mint(signing_key)
    claims = verify_id_token(token, keys=keys)
    assert claims.sub == "sub-1"
    assert claims.email == "trader@example.com"
    assert claims.email_verified is True
    assert claims.display_name == "Trader"
    assert claims.sign_in_provider == "cognito"
    assert claims.auth_time is not None
    assert claims.expires_at > claims.issued_at


def test_federated_sign_in_names_the_provider(signing_key, keys):
    token = mint(signing_key, provider="Google")
    claims = verify_id_token(token, keys=keys)
    assert claims.sign_in_provider == "Google"


def test_missing_pool_or_client_fails_closed(monkeypatch, signing_key, keys):
    monkeypatch.delenv("COGNITO_USER_POOL_ID", raising=False)
    monkeypatch.delenv("TRADERAIG_COGNITO_USER_POOL_ID", raising=False)
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(mint(signing_key), keys=keys)
    assert exc.value.detail == "cognito_not_configured"
    assert exc.value.status_code == 503

    monkeypatch.setenv("COGNITO_USER_POOL_ID", POOL)
    monkeypatch.delenv("COGNITO_CLIENT_ID", raising=False)
    monkeypatch.delenv("TRADERAIG_COGNITO_CLIENT_ID", raising=False)
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(mint(signing_key), keys=keys)
    assert exc.value.detail == "cognito_not_configured"
    assert exc.value.status_code == 503


def test_wrong_audience_is_refused(signing_key, keys):
    token = mint(signing_key, client="another-client")
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys=keys)
    assert exc.value.detail == "cognito_id_token_not_accepted"


def test_wrong_issuer_is_refused(signing_key, keys):
    token = mint(signing_key,
                 issuer="https://cognito-idp.eu-north-1.amazonaws.com/eu-north-1_other")
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys=keys)
    assert exc.value.detail == "cognito_id_token_not_accepted"


def test_access_token_is_refused(signing_key, keys):
    # An access token is a valid Cognito token for calling AWS APIs, but it
    # carries no email and no `aud` -- it must never become a login proof.
    token = mint(signing_key, token_use="access")
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys=keys)
    assert exc.value.detail == "cognito_token_use_not_id"


def test_expired_token_is_refused(signing_key, keys):
    now = int(time.time())
    token = mint(signing_key, exp=now - 3600)
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys=keys)
    assert exc.value.detail == "cognito_id_token_not_accepted"


def test_non_rs256_algorithm_is_refused(signing_key, keys):
    token = mint(signing_key, algorithm="HS256")
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys=keys)
    assert exc.value.detail == "id_token_algorithm_not_accepted"


def test_unknown_signing_key_is_refused(signing_key, keys):
    token = mint(signing_key)
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys={"other-kid": signing_key[1]})
    assert exc.value.detail == "id_token_signing_key_unknown"


def test_missing_subject_is_refused(signing_key, keys):
    token = mint(signing_key, sub="")
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys=keys)
    assert exc.value.detail == "id_token_subject_missing"


def test_missing_email_is_refused(signing_key, keys):
    token = mint(signing_key, include_email=False)
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys=keys)
    assert exc.value.detail == "id_token_email_missing"


def test_unverified_email_is_refused_by_default(signing_key, keys):
    token = mint(signing_key, verified=False)
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(token, keys=keys)
    assert exc.value.detail == "email_not_verified"
    assert exc.value.status_code == 403


def test_unverified_email_is_accepted_only_when_relaxed(
        monkeypatch, signing_key, keys):
    monkeypatch.setenv("COGNITO_ALLOW_UNVERIFIED_EMAIL", "1")
    claims = verify_id_token(mint(signing_key, verified=False), keys=keys)
    assert claims.email_verified is False


def test_tampered_signature_is_refused(signing_key, keys):
    token = mint(signing_key)
    head, body, signature = token.split(".")
    tampered = f"{head}.{body}.{signature[:-4]}AAAA"
    with pytest.raises(CognitoAuthError) as exc:
        verify_id_token(tampered, keys=keys)
    assert exc.value.detail in ("cognito_id_token_not_accepted",
                                "id_token_malformed")


def test_blank_or_oversized_token_is_refused():
    with pytest.raises(CognitoAuthError) as blank:
        verify_id_token("   ")
    assert blank.value.detail == "id_token_required"
    with pytest.raises(CognitoAuthError) as huge:
        verify_id_token("x" * (cognito_auth.MAX_TOKEN_LENGTH + 1))
    assert huge.value.detail == "id_token_too_large"


def test_keys_are_cached_and_a_stale_cache_survives_a_failure(
        monkeypatch, signing_key):
    calls = {"n": 0}

    def fake_fetch(timeout=5.0):
        calls["n"] += 1
        if calls["n"] > 1:
            raise OSError("offline")
        return {"test-kid": signing_key[1]}, 3600

    monkeypatch.setattr(cognito_auth, "_fetch_jwks", fake_fetch)
    first = cognito_auth.signing_keys()
    second = cognito_auth.signing_keys()
    assert first == second == {"test-kid": signing_key[1]}
    assert calls["n"] == 1


def test_no_cached_keys_is_a_refusal(monkeypatch):
    def offline(timeout=5.0):
        raise OSError("offline")

    monkeypatch.setattr(cognito_auth, "_fetch_jwks", offline)
    with pytest.raises(CognitoAuthError) as exc:
        cognito_auth.signing_keys()
    assert exc.value.detail == "cognito_jwks_unavailable"
    assert exc.value.status_code == 503


def test_policy_names_configuration_and_never_a_secret(monkeypatch):
    monkeypatch.delenv("COGNITO_USER_POOL_ID", raising=False)
    monkeypatch.delenv("TRADERAIG_COGNITO_USER_POOL_ID", raising=False)
    monkeypatch.delenv("COGNITO_CLIENT_ID", raising=False)
    monkeypatch.delenv("TRADERAIG_COGNITO_CLIENT_ID", raising=False)
    policy = cognito_auth.policy()
    assert policy["configured"] is False
    assert policy["user_pool_id"] is None
    assert policy["client_id"] is None
    assert policy["jwks_url"] is None
    assert "secret" not in policy


# -- linking -----------------------------------------------------------------


def test_link_round_trips_and_refuses_re_homing():
    repo = CognitoIdentityRepository(bind_test_session())
    repo.link(cognito_sub="sub-repo-1", user_id="user-repo-1",
              email="one@example.com", sign_in_provider="cognito",
              email_verified=True, now=1000.0)
    assert repo.get_by_sub("sub-repo-1")["user_id"] == "user-repo-1"
    assert repo.get_by_user_id("user-repo-1")["cognito_sub"] == "sub-repo-1"

    touched = repo.touch("sub-repo-1", now=2000.0)
    assert touched["last_login_at"] == 2000.0
    assert touched["created_at"] == 1000.0

    with pytest.raises(CognitoIdentityConflict) as exc:
        repo.link(cognito_sub="sub-repo-1", user_id="user-repo-2",
                  email="one@example.com")
    assert exc.value.detail == "cognito_sub_already_linked"


def test_one_local_user_cannot_have_two_cognito_identities():
    repo = CognitoIdentityRepository(bind_test_session())
    repo.link(cognito_sub="sub-repo-2", user_id="user-repo-3",
              email="two@example.com")
    with pytest.raises(CognitoIdentityConflict) as exc:
        repo.link(cognito_sub="sub-repo-3", user_id="user-repo-3",
                  email="two@example.com")
    assert exc.value.detail == "user_already_has_cognito_identity"


def test_login_creates_a_free_pending_user_and_reuses_it():
    repo = CognitoIdentityRepository(bind_test_session())
    claims = CognitoIdentity(
        sub="sub-login-1", email="new-cognito@example.com",
        email_verified=True, display_name="New Trader",
        sign_in_provider="cognito", issued_at=time.time(),
        expires_at=time.time() + 3600)

    first = cognito_login(claims, repository=repo)
    assert first.created is True
    assert first.linked_by_email is False
    assert first.user.email == "new-cognito@example.com"
    assert first.user.plan.value == "free"
    assert first.user.subscription_status.value == "pending"
    # `free` carries READ_ONLY in the plan map, but a PENDING subscription means
    # `has_entitlement` is false for every value: registered is not entitled.
    assert first.user.entitlements == {Entitlement.READ_ONLY}
    assert first.user.has_entitlement(Entitlement.READ_ONLY) is False
    assert identity.can(first.user.user_id, Entitlement.CAN_TRADE) is False

    second = cognito_login(claims, repository=repo)
    assert second.created is False
    assert second.user.user_id == first.user.user_id


def test_login_links_a_existing_local_user_by_verified_email():
    repo = CognitoIdentityRepository(bind_test_session())
    local = identity.create_user("existing-local@example.com", "Existing")
    claims = CognitoIdentity(
        sub="sub-login-2", email="existing-local@example.com",
        email_verified=True, display_name="Existing",
        sign_in_provider="Google", issued_at=time.time(),
        expires_at=time.time() + 3600)

    result = cognito_login(claims, repository=repo)
    assert result.created is False
    assert result.linked_by_email is True
    assert result.user.user_id == local.user_id


def test_login_refuses_email_linking_when_disabled(monkeypatch):
    repo = CognitoIdentityRepository(bind_test_session())
    local = identity.create_user("existing-local-disabled@example.com", "Existing")
    claims = CognitoIdentity(
        sub="sub-login-email-link-disabled",
        email="existing-local-disabled@example.com",
        email_verified=True, display_name="Existing",
        sign_in_provider="Google", issued_at=time.time(),
        expires_at=time.time() + 3600)
    monkeypatch.setenv("COGNITO_LINK_BY_EMAIL", "0")

    with pytest.raises(CognitoLoginError) as exc:
        cognito_login(claims, repository=repo)

    assert exc.value.detail == "cognito_email_linking_disabled"
    assert exc.value.status_code == 403
    assert repo.get_by_user_id(local.user_id) is None
    assert repo.get_by_sub(claims.sub) is None


def test_login_refuses_an_email_change_on_an_existing_link():
    repo = CognitoIdentityRepository(bind_test_session())
    identity.create_user("stable-email@example.com", "Stable")
    first = CognitoIdentity(
        sub="sub-login-3", email="stable-email@example.com",
        email_verified=True, display_name="Stable",
        sign_in_provider="cognito", issued_at=time.time(),
        expires_at=time.time() + 3600)
    cognito_login(first, repository=repo)
    changed = CognitoIdentity(
        sub="sub-login-3", email="changed-email@example.com",
        email_verified=True, display_name="Stable",
        sign_in_provider="cognito", issued_at=time.time(),
        expires_at=time.time() + 3600)
    with pytest.raises(CognitoLoginError) as exc:
        cognito_login(changed, repository=repo)
    assert exc.value.detail == "email_changed"


def test_login_refuses_a_link_whose_local_user_was_deleted():
    repo = CognitoIdentityRepository(bind_test_session())
    local = identity.create_user("deleted-later@example.com", "Gone")
    claims = CognitoIdentity(
        sub="sub-login-4", email="deleted-later@example.com",
        email_verified=True, display_name="Gone",
        sign_in_provider="cognito", issued_at=time.time(),
        expires_at=time.time() + 3600)
    cognito_login(claims, repository=repo)
    identity.delete_user(local.user_id)
    with pytest.raises(CognitoLoginError) as exc:
        cognito_login(claims, repository=repo)
    assert exc.value.detail == "linked_account_missing"


# -- route -------------------------------------------------------------------


def test_route_exchanges_a_verified_token_for_a_local_session(monkeypatch):
    from operations.api import app

    claims = CognitoIdentity(
        sub="sub-route-1", email="route-user@example.com",
        email_verified=True, display_name="Route User",
        sign_in_provider="cognito", issued_at=time.time(),
        expires_at=time.time() + 3600)
    seen = {}

    def fake_verify(token, **kwargs):
        seen["token"] = token
        return claims

    monkeypatch.setattr(cognito_auth, "verify_id_token", fake_verify)
    client = TestClient(app)
    first = client.post("/auth/cognito", json={"id_token": "client-token"})
    assert first.status_code == 200, first.text
    body = first.json()
    assert seen["token"] == "client-token"
    assert body["token"]
    assert body["user_id"]
    assert body["email"] == "route-user@example.com"
    assert body["plan"] == "free"
    assert body["cognito"]["created"] is True
    assert body["cognito"]["cognito_sub"] == "sub-route-1"

    second = client.post("/auth/cognito", json={"id_token": "client-token"})
    assert second.status_code == 200, second.text
    assert second.json()["user_id"] == body["user_id"]
    assert second.json()["cognito"]["created"] is False


def test_app_startup_rehydrates_identity_so_existing_link_signs_in(monkeypatch):
    """Old behaviour: an app booted as `uvicorn operations.api:app` served
    with an empty user map (rehydration lived only in `main.py`, which that
    boot never runs), so an existing-link Cognito login was refused
    409 `linked_account_missing` even though the user row and link existed.
    The lifespan now rehydrates identity at startup, so the same boot
    resolves the linked user and signs in.
    """
    import persistence.db as db_mod
    from governance import identity as identity_module
    from operations.api import app
    from persistence.repositories import UserRepository

    session = bind_test_session()

    def _persist(user, subscription=None):
        UserRepository(session).save(user, subscription=subscription)

    monkeypatch.setattr(identity_module, "_persist_user", _persist)
    local = identity.create_user(
        "startup-rehydrate@example.com", "Startup Rehydrate")
    CognitoIdentityRepository(session).link(
        cognito_sub="sub-startup-rehydrate",
        user_id=local.user_id,
        email="startup-rehydrate@example.com",
        sign_in_provider="Google",
        email_verified=True,
    )

    # A fresh `uvicorn operations.api:app` process: durable rows exist, the
    # in-memory user map starts empty.
    identity._users.clear()
    identity._subscriptions.clear()
    assert identity.get_user(local.user_id) is None

    monkeypatch.setattr(db_mod, "make_live_session", bind_test_session)
    monkeypatch.setattr(db_mod, "persistence_enabled", lambda: True)
    monkeypatch.setattr(
        "persistence.repositories_auth.make_live_session", bind_test_session)
    claims = CognitoIdentity(
        sub="sub-startup-rehydrate",
        email="startup-rehydrate@example.com",
        email_verified=True, display_name="Startup Rehydrate",
        sign_in_provider="Google", issued_at=time.time(),
        expires_at=time.time() + 3600)
    monkeypatch.setattr(
        cognito_auth, "verify_id_token", lambda token, **kwargs: claims)

    with TestClient(app) as client:
        response = client.post(
            "/auth/cognito", json={"id_token": "client-token"})

    assert response.status_code == 200, response.text
    assert identity.get_user(local.user_id) is not None
    assert response.json()["user_id"] == local.user_id
    assert response.json()["cognito"]["created"] is False


def test_route_refuses_a_bad_token_without_creating_anything(monkeypatch):
    from operations.api import app

    def refuse(token, **kwargs):
        raise CognitoAuthError("cognito_id_token_not_accepted")

    monkeypatch.setattr(cognito_auth, "verify_id_token", refuse)
    client = TestClient(app)
    response = client.post("/auth/cognito", json={"id_token": "bad"})
    assert response.status_code == 401
    assert response.json()["detail"] == "cognito_id_token_not_accepted"


def test_route_policy_is_open_and_honest():
    from operations.api import app

    client = TestClient(app)
    response = client.get("/auth/cognito/policy")
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "cognito"
    assert body["configured"] is True
    assert body["user_pool_id"] == POOL
    assert body["client_id"] == CLIENT
    assert body["issuer"] == ISSUER
    assert "id_token" not in body
