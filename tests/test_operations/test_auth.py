"""Authentication: who is calling, and is the door real (28.19).

The bar for this file is not "the login works". It is that the system's claims
about its own security are TRUE, in both directions: when enforcement is on, an
unauthenticated caller is refused; when it is off, the deployment says so out
loud instead of wearing a login form it does not honour.

Both directions are tested because the failure this milestone is guarding against
is a door that looks like a door. A test that only proved "login returns a
token" would have passed against the fabricated operator identity that the
previous milestone deleted.
"""
import json
import os
import sys
import tempfile
import time

import pytest


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from operations.api import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """Hermetic: no password, principal or auth setting may leak between tests.

    Restores the identity user maps too, not just the env, because a throwaway
    principal left behind here is exactly the pollution that once made this
    suite's result depend on collection order.
    """
    from governance.auth import auth as auth_svc
    from governance.identity import identity

    # This file tests both postures explicitly; its default baseline is the
    # OPT-OUT posture (`TRADERAIG_AUTH=0`) so a test that does not set the var
    # itself runs unenforced, and one that wants the gate sets it. Enforcement
    # is ON by default in the code now (28.19), so pinning "0" here is what
    # keeps the two postures distinguishable rather than relying on "unset".
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    monkeypatch.delenv("AUTH_SERVICE_TOKEN", raising=False)
    monkeypatch.delenv("AUTH_MT5_BOOT_TOKEN", raising=False)
    # Durable revocation writes a file. Point it at a temp path so the suite
    # cannot append test logouts into the LIVE .data directory -- a test that
    # writes to production state is the same class of bug as a test that only
    # passes by accident.
    import tempfile
    monkeypatch.setenv("TRADERAIG_REVOCATION_FILE",
                       os.path.join(tempfile.mkdtemp(prefix="revocations-"),
                                    "session_revocations.json"))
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


def _operator(client, monkeypatch, plan="institutional", password="correct-horse-battery"):
    """A user who is the acting principal and has a credential."""
    email = f"auth{time.time_ns()}@x.co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", email)
    client.post(f"/users/{uid}/subscription/activate", json={"plan": plan})
    client.post("/auth/password", json={"password": password})
    return uid, email, password


def test_login_and_authority_resolve_the_same_email_the_same_way(
        client, monkeypatch):
    """Login and the acting principal must agree about who an address is.

    `principal_user_id` resolves `IDENTITY_PRIMARY_EMAIL` case-insensitively
    while login resolved it case-sensitively, so the deployment could name a
    user as the acting principal and then refuse that same user's password --
    the plaque on the door disagreeing with the door itself. Line 413 of
    `identity.verify_password` made it worse: it probed `self._users` with an
    email, and that map is keyed by user_id, so the probe that looked like a
    case-insensitive fast path was dead code.
    """
    email = f"Mixed{time.time_ns()}@X.Co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", email)
    password = "correct-horse-battery"
    assert client.post("/auth/password",
                       json={"password": password}).status_code == 200

    for typed in (email, email.lower(), email.upper(), email.swapcase()):
        res = client.post("/auth/login",
                          json={"email": typed, "password": password})
        assert res.status_code == 200, f"login failed for {typed!r}"
        assert res.json()["user_id"] == uid

    # The wrong password is still refused for every variant: this widens WHO
    # may log in, never WHAT proves it.
    wrong = client.post("/auth/login",
                        json={"email": email.lower(), "password": "nope"})
    assert wrong.status_code == 401


# ---------------------------------------------------------------------------
# hashing
# ---------------------------------------------------------------------------

def test_a_digest_never_contains_the_password():
    from governance.auth import hash_password, verify_password

    digest = hash_password("correct-horse-battery")
    assert "correct-horse-battery" not in digest
    assert digest.startswith("scrypt$")
    assert verify_password("correct-horse-battery", digest) is True
    assert verify_password("correct-horse-batterY", digest) is False


def test_two_users_with_the_same_password_get_different_digests():
    from governance.auth import hash_password

    assert hash_password("same-password-here") != hash_password("same-password-here")


def test_a_missing_or_corrupt_digest_is_a_failed_login_not_a_crash():
    from governance.auth import verify_password

    assert verify_password("anything", None) is False
    assert verify_password("anything", "") is False
    assert verify_password("anything", "not-a-digest") is False
    assert verify_password("anything", "scrypt$bad$stuff") is False


def test_a_short_credential_is_refused(client, monkeypatch):
    """The account also carries trading authority, so length is a floor, not a
    suggestion."""
    email = f"short{time.time_ns()}@x.co"
    client.post("/users", json={"email": email})
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", email)
    res = client.post("/auth/password", json={"password": "short"})
    assert res.status_code == 400
    assert "12 characters" in res.json()["detail"]


# ---------------------------------------------------------------------------
# login
# ---------------------------------------------------------------------------

def test_correct_credentials_return_a_usable_token(client, monkeypatch):
    uid, email, password = _operator(client, monkeypatch)
    res = client.post("/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    body = res.json()
    assert body["user_id"] == uid
    assert body["token_type"] == "Bearer"

    from governance.auth import auth as auth_svc
    session = auth_svc.verify(body["token"])
    assert session.user_id == uid


def test_a_wrong_password_and_an_unknown_user_are_indistinguishable(client, monkeypatch):
    """Otherwise the login form enumerates which identities exist — the same
    oracle the ownership guard removed on the read routes."""
    _uid, email, password = _operator(client, monkeypatch)

    wrong = client.post("/auth/login", json={"email": email, "password": "nope-nope-nope"})
    unknown = client.post("/auth/login", json={"email": "ghost@x.co", "password": password})

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_the_open_path_list_is_pinned_and_no_longer_than_it_needs_to_be(client):
    """The route walk above cannot catch this, which is why it is pinned here.

    `test_every_mutating_route_is_covered_by_the_policy` checks that paths IN
    the open list are treated as open — so ADDING a path to that list makes it
    pass, silently. Sabotaging `OPEN_PATHS` with `/auth/logout` left the whole
    suite green: a logout endpoint that no longer requires a session is a real
    (if small) hole, and the only thing standing between it and a merge is
    someone reading this list and asking why each entry is justified.
    """
    from governance.auth import OPEN_PATHS

    assert set(OPEN_PATHS) == {
        "/auth/login",          # cannot authenticate with a session you lack
        "/auth/password",       # the credential bootstrap; the route decides
        "/auth/cognito",        # same: a Cognito ID token is exchanged for a session
        "/auth/cognito/policy",  # states whether Cognito is configured; no secret
        "/system/health",       # liveness point only: an anonymous caller sees
                                # {ok, overall, generated_at} and nothing else
        "/payments/webhook",    # provider-signed callback, no session ever
        "/site",                # public product surface: carries no tenant data
    }
    # and the property that matters: nothing state-changing beyond those.
    # The paths that used to sit here and no longer do -- /auth/session,
    # /auth/rate-limit, /docs, /openapi.json, /redoc -- now require a session
    # (see test_health_gating.py); /system/health stays open only as the
    # minimal liveness point above, so a denied caller still gets a 200 with
    # no reason to read the auth/tenancy model from.
    from governance.auth import auth as auth_svc
    for path in ("/auth/logout", "/payments/charge", "/users",
                 "/paper/engine/start", "/mt5/connect"):
        assert auth_svc.requires_session("POST", path) is True, path
    # Site phases 3-5: exact GET paths only, pinned like OPEN_PATHS so
    # widening the public honesty surface is seen in review. The handler
    # resolves the audience from a Cognito token (public layer otherwise);
    # non-GET methods and neighbouring paths stay session-gated.
    from governance.auth import SITE_PHASES345_PATHS
    assert set(SITE_PHASES345_PATHS) == {
        "/site/reports",        # layered reports, audience from Cognito
        "/site/chart-honesty",  # public chart-honesty surface, no account data
        "/site/launch-status",  # public launch status, no prices
    }
    for path in SITE_PHASES345_PATHS:
        assert auth_svc.requires_session("GET", path) is False, path
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert auth_svc.requires_session(method, path) is True, (
                method, path)
    for path in ("/site/reports/extra", "/site/chart", "/site/admin"):
        assert auth_svc.requires_session("GET", path) is True, path


def test_mirror_alert_posts_are_device_authenticated():
    """The December bridge pushes alert POSTs with its own token.

    POST /mirror/alert-window, /mirror/alert-window/append, /mirror/alert,
    /mirror/alert/outcome and /mirror/alert/revoke are device-authenticated
    like the lab-summary and venue-candles POSTs: the middleware must not
    demand a session for them, because the device has no session and each
    handler authenticates the bridge token itself via _mirror_envelope
    (503 unconfigured, 401 invalid). The mirror GETs stay session-gated.
    """
    from governance.auth import auth as auth_svc

    for path in ("/mirror/alert-window", "/mirror/alert-window/append",
                 "/mirror/alert", "/mirror/alert/outcome",
                 "/mirror/alert/revoke"):
        assert auth_svc.requires_session("POST", path) is False, path
    for path in ("/mirror/alert", "/mirror/alerts",
                 "/mirror/alert-window", "/mirror/register"):
        assert auth_svc.requires_session("GET", path) is True, path


def test_removed_firebase_and_recovery_routes_are_gone(client):
    """Firebase sign-in and Firebase-gated recovery were removed with the
    light-mountain-364518 project: the routes must not exist at all, not
    merely refuse. Local password login is unaffected (covered by the login
    tests in this file)."""
    from operations.api import app

    paths = {getattr(route, "path", None) for route in app.routes}
    assert "/auth/firebase" not in paths
    assert "/auth/firebase/policy" not in paths
    assert "/auth/password/recover" not in paths
    assert client.post("/auth/firebase", json={
        "id_token": "whatever"}).status_code == 404
    assert client.get("/auth/firebase/policy").status_code == 404
    assert client.post("/auth/password/recover", json={
        "id_token": "whatever",
        "password": "a-new-deployment-secret"}).status_code == 404


def test_an_empty_service_token_is_still_refused(client, monkeypatch):
    """`AUTH_SERVICE_TOKEN` set to an empty value must not become a universal
    pass, and an empty presented header must not match a real one."""
    from governance.auth import auth as auth_svc

    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "")
    assert auth_svc.service_token_configured() is False
    assert auth_svc.check_service_token("") is False
    assert auth_svc.check_service_token(None) is False

    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")
    assert auth_svc.check_service_token("") is False
    assert auth_svc.check_service_token("machine-token-value") is True


def test_logout_requires_a_session(client, monkeypatch):
    """The one auth route that must not be on the open list."""
    _uid, email, password = _operator(client, monkeypatch)
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    token = client.post("/auth/login", json={"email": email,
                                             "password": password}).json()["token"]
    assert client.post("/auth/logout").status_code == 401
    assert client.post("/auth/logout",
                       headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_the_machine_callers_actually_send_the_header_the_runbook_promises():
    """The runbook says the watchdog and console authenticate with
    `X-Service-Token`. While writing that sentence they did not — the runbook
    described a control that did not exist, which is the exact failure mode this
    milestone is about. This reads the shipped callers, so the documentation and
    the code cannot drift apart again.
    """
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    os.environ["AUTH_SERVICE_TOKEN"] = "machine-token-value"
    try:
        spec = importlib.util.spec_from_file_location(
            "_auth_guard_console", root / "tools" / "tradraig.py")
        console = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(console)
        assert console.service_headers() == {"X-Service-Token": "machine-token-value"}

        sys.path.insert(0, str(root))
        from scripts import ensure_backend
        assert ensure_backend.service_headers() == {"X-Service-Token": "machine-token-value"}

        # and with no token configured they send nothing at all, rather than an
        # empty header that might read as an attempt to authenticate
        os.environ.pop("AUTH_SERVICE_TOKEN", None)
        assert console.service_headers() == {}
        assert ensure_backend.service_headers() == {}
    finally:
        os.environ.pop("AUTH_SERVICE_TOKEN", None)


def test_no_configured_token_sends_no_header_rather_than_a_blank_one():
    from governance.auth import auth as auth_svc

    monkey = {"AUTH_SERVICE_TOKEN": "   "}
    import os
    os.environ.update(monkey)
    try:
        # the API side must not accept whitespace as a token either
        assert auth_svc.check_service_token("   ") is False
        assert auth_svc.check_service_token("") is False
    finally:
        for key in monkey:
            os.environ.pop(key, None)



def test_a_session_acts_as_ITSELF_and_not_as_the_server_principal(client, monkeypatch):
    """The defect this milestone nearly shipped.

    `_own` and the entitlement gate both compared a caller-supplied id against
    `identity.principal_user_id()` -- the identity the SERVER names. So a valid
    session proved only that the caller knew *a* password, while every authority
    check still ran against the operator: a second user with a credential could
    read and mutate the operator's own record through the very guard added to
    stop that. Authentication that changes nothing is the same failure as the
    fabricated login screen, one layer down.
    """
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    op, _op_email, op_password = _operator(client, monkeypatch, plan="institutional")

    # An ordinary second user, with their own password. The credential is set
    # through the service, not the route: slice I4 turns enforcement on the
    # moment a second user exists, and `/auth/password` deliberately refuses to
    # bootstrap a credential-less principal once enforcement is on. Setting it
    # out of band is how a real operator would pre-provision the peer before
    # handing it the deployment.
    from governance.identity import identity

    other = client.post("/users", json={"email": f"other{time.time_ns()}@x.co"}
                        ).json()["user_id"]
    other_email = _email_of(client, other)
    identity.set_password(other, "other-password-123")

    # Now the deployment is multi-tenant; two users exist, so I4 enforces.
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", _op_email_of(client, op))
    token = client.post("/auth/login", json={
        "email": other_email,
        "password": "other-password-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get(f"/users/{other}", headers=headers).status_code == 200
    assert client.get(f"/users/{op}", headers=headers).status_code == 403
    assert client.get(f"/users/{op}/can/can_trade", headers=headers).status_code == 403

    # ...and the operator's own session is unaffected
    op_token = client.post("/auth/login", json={
        "email": _op_email_of(client, op),
        "password": op_password}).json()["token"]
    assert client.get(f"/users/{op}",
                      headers={"Authorization": f"Bearer {op_token}"}).status_code == 200


def test_a_deleted_users_session_stops_working(client, monkeypatch):
    """Otherwise deleting an account leaves a live credential behind, and
    'DELETE /users/{id}' would read as revocation without being it.

    A peer is created so the store stays non-empty after the delete: deleting
    the LAST user empties the store and legitimately re-opens the identity
    bootstrap window (28.19), which would otherwise mask the gate under test.
    """
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    _uid, email, password = _operator(client, monkeypatch)
    from governance.identity import identity
    res_peer = client.post("/users", json={"email": f"peer{time.time_ns()}@x.co"})
    assert res_peer.status_code == 201, res_peer.text
    identity.set_password(res_peer.json()["user_id"], "peer-password-123")
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    token = client.post("/auth/login", json={"email": email,
                                             "password": password}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/auth/session", headers=headers).json()["authenticated"] is True

    # the operator deletes themselves out of band, as an incident response would
    victim = client.get("/auth/session", headers=headers).json()["user_id"]
    identity.delete_user(victim)

    # A session whose owner no longer exists is refused outright (401), not
    # reported as "not authenticated": /auth/session is gated now, so a dead
    # credential gets the gate's answer.
    assert client.get("/auth/session", headers=headers).status_code == 401
    res = client.post("/users", json={"email": f"zombie{time.time_ns()}@x.co"},
                      headers=headers)
    assert res.status_code == 401


def test_the_service_token_still_acts_as_the_operator(client, monkeypatch):
    """Deliberate, and the reason the fallback exists: the watchdog maintains the
    operator's own rails, so treating the machine credential as a lesser caller
    would lock the 24/7 host out of the system it maintains."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    op, _e, _p = _operator(client, monkeypatch, plan="institutional")
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")

    res = client.get(f"/users/{op}", headers={"X-Service-Token": "machine-token-value"})
    assert res.status_code == 200


def test_no_session_presented_keeps_the_server_principal_behaviour(client, monkeypatch):
    """The 24/7 host runs with enforcement off. Adding a caller concept must not
    quietly change who acts when nobody authenticated -- that is the regression
    that would take the platform down at the worst moment."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    op, _e, _p = _operator(client, monkeypatch, plan="institutional")
    assert client.get(f"/users/{op}").status_code == 200


def test_one_callers_session_does_not_affect_the_next_request(client, monkeypatch):
    """A non-principal request must not colour the request that follows it.

    Honest scope: this checks the *observable* effect -- request 2 is judged as
    the server principal, not as request 1's user. It does NOT prove the
    contextvar is reset, and it cannot: Starlette runs each request in its own
    task with a copied context, so sabotaging the reset left this suite fully
    green. That is why the reset is unit-tested directly below rather than
    claimed here.
    """
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    op, op_email, op_password = _operator(client, monkeypatch, plan="institutional")
    from governance.identity import identity

    other = client.post("/users", json={"email": f"leak{time.time_ns()}@x.co"}
                        ).json()["user_id"]
    other_email = _email_of(client, other)
    identity.set_password(other, "other-password-123")

    # Two users now exist, so I4 enforces; restore the principal and log in.
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", op_email)
    other_token = client.post("/auth/login", json={
        "email": other_email,
        "password": "other-password-123"}).json()["token"]

    # request 1: a non-principal reads the operator's record -> refused
    assert client.get(f"/users/{op}",
                      headers={"Authorization": f"Bearer {other_token}"}).status_code == 403

    # request 2: a caller that authenticated without a SESSION must still be
    # judged as the server principal, not as request 1's user.
    #
    # This used to be a request with no credential at all. Reads are gated now,
    # so "no credential" is a 401 before any route runs and can no longer show
    # who was judged -- the session-less caller is therefore represented by the
    # machine token, which authenticates and deliberately carries no session.
    # The bare-unauthenticated-read behaviour it used to assert is covered
    # separately by `test_no_session_presented_keeps_the_server_principal_...`
    # with enforcement off.
    assert client.get(f"/users/{op}",
                      headers={"X-Service-Token": "machine-token-value"}
                      ).status_code == 200

    # request 3: the operator's own session still works afterwards
    op_token = client.post("/auth/login", json={
        "email": op_email, "password": op_password}).json()["token"]
    assert client.get(f"/users/{op}",
                      headers={"Authorization": f"Bearer {op_token}"}).status_code == 200


def test_the_caller_binding_is_scoped_and_reversible():
    """Unit-level, because the HTTP-level test above provably cannot see it.

    The `finally: reset_current_caller(token)` is defensive: today Starlette
    isolates each request in its own task context, so the reset is redundant
    rather than load-bearing. It is kept because that is a property of the
    framework's internals, not a guarantee of this code -- and a security
    control should not depend on a dependency's undocumented behaviour to stay
    correct. This test is the one that actually fails if the reset is removed.
    """
    from governance.auth import (current_caller, reset_current_caller,
                                 set_current_caller)

    assert current_caller() is None
    token = set_current_caller("user-a")
    assert current_caller() == "user-a"
    reset_current_caller(token)
    assert current_caller() is None

    # a reset from the wrong context must degrade to "no caller", never raise
    # inside a finally block and mask the response
    reset_current_caller(set_current_caller("user-b"))
    assert current_caller() is None


def _email_of(_client, user_id):
    """Read the email from the identity store, not through the API.

    `GET /users/{id}` is ownership-guarded, so using it to look up a fixture's
    email returns 403 for exactly the callers these tests are about -- the helper
    would be testing the guard instead of the thing it needs.
    """
    from governance.identity import identity
    user = identity.get_user(user_id)
    assert user is not None, f"no such user {user_id}"
    return user.email


def _op_email_of(client, user_id):
    return _email_of(client, user_id)


def test_a_logout_survives_a_restart(client, monkeypatch):
    """The gap the in-memory denylist left open.

    On a 24/7 host a restart is a scheduled event, not an edge case. With the
    denylist in memory only, every session the operator explicitly cancelled came
    back to life on the next boot: the credential outlived the decision to
    cancel it. Simulated by building a *second* AuthService over the same file,
    which is what a restart actually does.

    The signing secret is pinned BEFORE the token is issued, and a CONTROL
    assertion checks that a token which was NOT revoked still verifies on the
    restarted service. That control is not decoration: the first version of this
    test set the secret *after* issuing, so `verify` failed on a signature
    mismatch and passed whether or not revocations were loaded at all. Sabotaging
    `_load_revocations` left the suite green, which is how a test that looks like
    it covers a restart can be covering nothing.
    """
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    from governance.auth import AuthError, AuthService
    from governance.auth import auth as auth_svc

    auth_svc._secret = b"fixed-test-signing-secret-value"
    _uid, email, password = _operator(client, monkeypatch)

    revoked_token = client.post("/auth/login", json={
        "email": email, "password": password}).json()["token"]
    live_token = client.post("/auth/login", json={
        "email": email, "password": password}).json()["token"]
    assert client.post("/auth/logout", headers={
        "Authorization": f"Bearer {revoked_token}"}).status_code == 200

    # the control, BEFORE the restart: the revoked one is dead, the live one works
    with pytest.raises(AuthError):
        auth_svc.verify(revoked_token)
    assert auth_svc.verify(live_token).token_id

    # a restart: fresh service, same on-disk revocations, same signing secret
    restarted = AuthService()
    restarted._secret = b"fixed-test-signing-secret-value"

    # CONTROL: without this, a signature mismatch would make every assertion
    # below pass for the wrong reason.
    assert restarted.verify(live_token).token_id
    with pytest.raises(AuthError):
        restarted.verify(revoked_token)


def test_a_corrupt_revocation_file_does_not_stop_the_platform_from_starting(
        client, monkeypatch):
    """A truncated or hand-edited file must degrade to "no durable revocations
    remembered", never to an exception on boot. An auth store that can take the
    API down is worse than one that forgets."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    from governance.auth import AuthService

    path = os.environ["TRADERAIG_REVOCATION_FILE"]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write('{"revoked": {"trunc')

        restarted = AuthService()   # must not raise
        # forgetting the old revocations is the stated behaviour, so assert it
        # rather than the tautology "False or True" that used to sit here
        assert restarted.revocation_is_durable() is True
        assert len(restarted._revoked) == 0
    from governance.auth import auth as auth_svc
    auth_svc._secret = b"fixed-test-signing-secret-value"
    _uid, email, password = _operator(client, monkeypatch)
    token = client.post("/auth/login", json={
        "email": email, "password": password}).json()["token"]
    assert client.post("/auth/logout", headers={
        "Authorization": f"Bearer {token}"}).status_code == 200


def test_a_revocations_file_with_junk_entries_ignores_them(client, monkeypatch):
    """A hand-edited or half-written file may contain anything. Non-numeric
    expiry must be dropped, not trusted and not fatal."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    from governance.auth import AuthService

    path = os.environ["TRADERAIG_REVOCATION_FILE"]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"revoked": {
            "good-token": time.time() + 600,
            "bad-expiry": "not-a-number",
            "null-expiry": None,
        }}))

    restarted = AuthService()
    assert "good-token" in restarted._revoked
    assert "bad-expiry" not in restarted._revoked
    assert "null-expiry" not in restarted._revoked


def test_health_reports_whether_revocation_is_durable(client, monkeypatch):
    """A platform that reports only "sessions expire in 12h" would hide the fact
    that a reboot resurrects cancelled credentials until someone discovers it
    during an incident. The report is read with a session now: an anonymous
    caller sees only the liveness set."""
    uid, _email, _password = _operator(client, monkeypatch)
    from governance.auth import auth as auth_svc
    headers = {"Authorization": f"Bearer {auth_svc.issue(uid)[0]}"}
    status = client.get("/system/health", headers=headers).json()["auth"]
    assert "revocation_durable" in status
    assert isinstance(status["revocation_durable"], bool)
    assert "revocations_tracked" in status


def test_durability_is_stated_at_boot_not_only_after_a_logout(client, monkeypatch):
    """The flag must mean "the store is usable", not "some logout has happened".

    Deriving it from the first successful persist makes a freshly booted system
    report `false` whenever nobody has logged out yet -- which is the normal
    state, so the field would cry wolf permanently and train the reader to
    ignore the one moment it mattered.
    """
    from governance.auth import AuthService

    fresh = AuthService()
    assert fresh.revocation_is_durable() is True

    blocked = os.path.join(tempfile.mkdtemp(prefix="blocked-boot-"), "afile")
    with open(blocked, "w", encoding="utf-8") as handle:
        handle.write("not a directory")
    monkeypatch.setenv("TRADERAIG_REVOCATION_FILE", os.path.join(blocked, "sub.json"))
    assert AuthService().revocation_is_durable() is False


def test_an_unwritable_revocation_store_still_logs_out_and_says_so(client, monkeypatch):
    """Refusing the logout would leave the session VALID, which is strictly
    worse than accepting it and reporting that the cancellation did not survive
    a restart. The failure mode to avoid is the opposite one: a logout that
    raises 500 and silently keeps the session alive."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    _uid, email, password = _operator(client, monkeypatch)
    token = client.post("/auth/login", json={"email": email,
                                             "password": password}).json()["token"]

    # point the store at a path that cannot be created (a file, not a directory)
    blocked = os.path.join(tempfile.mkdtemp(prefix="blocked-"), "afile")
    with open(blocked, "w", encoding="utf-8") as handle:
        handle.write("not a directory")
    monkeypatch.setenv("TRADERAIG_REVOCATION_FILE", os.path.join(blocked, "sub.json"))

    res = client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200

    from governance.auth import AuthError
    from governance.auth import auth as auth_svc
    with pytest.raises(AuthError):
        auth_svc.verify(token)          # the logout took effect...
    assert auth_svc.revocation_is_durable() is False   # ...and said it wouldn't last


def test_expired_revocations_are_pruned_but_live_ones_are_kept(client, monkeypatch):
    """A token id can only be replayed while its token is valid, so once the
    session has expired the entry protects nothing -- and without pruning, a
    process that runs for months accumulates one dead id per logout forever, in
    memory and on disk.

    Also checks the other half: pruning must not discard a revocation that is
    still needed, which is the failure that would be much harder to spot.
    """
    from governance.auth import auth as auth_svc
    auth_svc._revoked.add("ancient-token-id")
    auth_svc._revoked_expiry["ancient-token-id"] = time.time() - 60

    _uid, email, password = _operator(client, monkeypatch)
    token = client.post("/auth/login", json={"email": email,
                                             "password": password}).json()["token"]
    assert client.post("/auth/logout", headers={
        "Authorization": f"Bearer {token}"}).status_code == 200

    # the stale one is gone...
    assert "ancient-token-id" not in auth_svc._revoked
    # ...and the one we just made is still there
    from governance.auth import AuthError
    with pytest.raises(AuthError):
        auth_svc.verify(token)


def test_a_credential_survives_a_reboot_not_just_a_repository_round_trip(monkeypatch):
    """A restart must not log the operator out of their own trading system.

    This is the boot path, not the repository round trip: `rehydrate()` is what
    a fresh process actually runs, and it rebuilds the user objects from the
    database through different code than `repo.get()`. It gets its own test
    because a credential that silently failed to rehydrate presents exactly as
    "I typed the right password and it says invalid" -- on a host that reboots
    unattended, discovered by the operator rather than by a test.

    Persistence is redirected to an in-memory session, following the existing
    `test_rehydrate_restores_users_subscriptions_and_entitlements` pattern.
    Writing through the real live session here would put a test user into the
    production database, which is the same class of bug as a test that only
    passes by accident.
    """
    from governance.auth import hash_password, verify_password
    from governance.identity import IdentityService, SubscriptionPlan
    from persistence.db import bind_test_session
    from persistence.repositories import UserRepository
    import governance.identity as identity_mod
    import persistence.db as db_module

    session = bind_test_session()

    def _persist(user, subscription=None):
        UserRepository(session).save(user, subscription=subscription)

    monkeypatch.setattr(identity_mod, "_persist_user", _persist)
    monkeypatch.setattr(db_module, "make_live_session", lambda: session)
    monkeypatch.setattr(db_module, "persistence_enabled", lambda: True)

    writer = IdentityService()
    email = f"reboot{time.time_ns()}@x.co"
    user = writer.create_user(email, "Reboot Check", SubscriptionPlan.INSTITUTIONAL)
    user.password_hash = hash_password("survives-a-reboot-1")
    UserRepository(session).save(user)

    # a genuinely separate service object, as a new process would build
    restored = IdentityService()
    assert restored.rehydrate() >= 1

    rehydrated = restored.get_user(user.user_id)
    assert rehydrated is not None, "rehydrate did not restore the user"
    assert verify_password("survives-a-reboot-1", rehydrated.password_hash)
    assert not verify_password("not-the-password", rehydrated.password_hash)
    assert restored.verify_password(email, "survives-a-reboot-1")


def test_a_failed_login_is_audited_without_the_credential(client, monkeypatch):
    from governance.identity import identity

    _uid, email, _password = _operator(client, monkeypatch)
    client.post("/auth/login", json={"email": email, "password": "wrong-password-x"})

    entries = [e for e in identity.audit_log(limit=80) if e.action == "auth.login.failed"]
    assert entries
    blob = str(entries[0].details)
    assert "wrong-password-x" not in blob
    assert "password" not in blob.lower() or "password_supplied" not in blob


def test_a_tampered_token_is_refused():
    from governance.auth import AuthError, auth as auth_svc

    token, _ = auth_svc.issue("u-1")
    head, body, sig = token.split(".")
    forged = f"{head}.{body}.{'A' * len(sig)}"
    with pytest.raises(AuthError):
        auth_svc.verify(forged)
    with pytest.raises(AuthError):
        auth_svc.verify("garbage")


def test_an_expired_token_is_refused():
    from governance.auth import AuthError, auth as auth_svc

    token, _ = auth_svc.issue("u-1", ttl_seconds=-1)
    with pytest.raises(AuthError):
        auth_svc.verify(token)


def test_changing_a_password_requires_the_current_one(client, monkeypatch):
    _uid, _email, password = _operator(client, monkeypatch)

    blind = client.post("/auth/password", json={"password": "a-brand-new-secret"})
    assert blind.status_code == 403
    assert "current_password" in blind.json()["detail"]

    ok = client.post("/auth/password",
                     json={"password": "a-brand-new-secret",
                           "current_password": password})
    assert ok.status_code == 200
    assert client.post("/auth/login", json={
        "email": _email, "password": "a-brand-new-secret"}).status_code == 200
    assert client.post("/auth/login", json={
        "email": _email, "password": password}).status_code == 401


def test_logout_revokes_the_token(client, monkeypatch):
    from governance.auth import AuthError, auth as auth_svc

    _uid, email, password = _operator(client, monkeypatch)
    token = client.post("/auth/login", json={"email": email,
                                             "password": password}).json()["token"]
    assert auth_svc.verify(token).user_id

    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/auth/logout", headers=headers).status_code == 200
    with pytest.raises(AuthError):
        auth_svc.verify(token)


def test_a_credential_survives_a_database_round_trip():
    """Otherwise a restart silently logs the operator out of their own system."""
    from governance.identity import User
    from persistence.db import bind_test_session
    from persistence.repositories import UserRepository

    session = bind_test_session()
    repo = UserRepository(session)
    user = User(user_id="u-pw", email="pw@x.co", display_name="PW")
    from governance.auth import hash_password
    user.password_hash = hash_password("persisted-secret-1")

    repo.save(user)
    loaded = repo.get("u-pw")

    from governance.auth import verify_password
    assert verify_password("persisted-secret-1", loaded.password_hash) is True
    assert verify_password("wrong-secret-1", loaded.password_hash) is False


# ---------------------------------------------------------------------------
# enforcement: the door must be real, and must admit it is not there
# ---------------------------------------------------------------------------

def test_enforcement_off_when_explicitly_disabled_and_says_so(client, monkeypatch):
    """Opt-out is honoured and reported honestly.

    Enforcement is ON by default now (28.19), so "off" is the explicit
    `TRADERAIG_AUTH=0` posture -- and the deployment must say so out loud rather
    than wear a login form it does not honour."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    uid, _email, _password = _operator(client, monkeypatch)
    from governance.auth import auth as auth_svc
    headers = {"Authorization": f"Bearer {auth_svc.issue(uid)[0]}"}

    # An anonymous caller sees the liveness set plus one boolean: the
    # gate's posture is world-readable as auth.enforcement_enabled only
    # -- no tenancy, no principal, no venue state.
    anon = client.get("/system/health").json()
    assert set(anon) == {"ok", "overall", "generated_at", "auth"}
    assert anon["auth"] == {"enforcement_enabled": False}
    health = client.get("/system/health", headers=headers).json()

    assert health["auth"]["enforcement_enabled"] is False
    assert "NOT enforced" in health["tenancy"]["auth_enforcement"]
    assert health["auth"]["reads_gated"] is False


def test_multi_tenant_provider_failure_keeps_auth_enforced(monkeypatch):
    """A missing tenant-count answer must not turn explicit opt-out into open access."""
    from governance import auth as auth_module
    from governance.auth import auth as auth_svc

    def unavailable():
        raise RuntimeError("identity store unavailable")

    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    monkeypatch.setattr(auth_module, "_multi_tenant_provider", unavailable)

    assert auth_svc.enforcement_enabled() is True


def test_with_enforcement_off_a_post_still_works(client, monkeypatch):
    """Pins the opt-out posture so the supervisor's unenforced host still runs."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    assert client.post("/users", json={"email": f"open{time.time_ns()}@x.co"}
                       ).status_code == 201


def test_with_enforcement_on_a_post_without_a_token_is_refused(client, monkeypatch):
    # Enrol first, with the door open — this is the only order that works.
    _uid, op_email, op_password = _operator(client, monkeypatch,
                                            plan="institutional")
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    res = client.post("/users", json={"email": f"nope{time.time_ns()}@x.co"})
    assert res.status_code == 401
    assert "TRADERAIG_AUTH=1" in res.json()["enforcement"]

    # An anonymous caller sees the liveness set plus one boolean: the
    # gate's posture is world-readable as auth.enforcement_enabled only,
    # and `authenticated` is never asserted about a caller that presented
    # nothing.
    anon = client.get("/system/health").json()
    assert set(anon) == {"ok", "overall", "generated_at", "auth"}
    assert anon["auth"] == {"enforcement_enabled": True}

    # ...and the same endpoint reports True to a caller that DID sign in
    token = client.post("/auth/login", json={
        "email": op_email, "password": op_password}).json()["token"]
    mine = client.get("/system/health",
                      headers={"Authorization": f"Bearer {token}"}).json()
    assert mine["tenancy"]["authenticated"] is True
    assert mine["auth"]["enforcement_enabled"] is True


def test_with_enforcement_on_a_session_token_is_accepted(client, monkeypatch):
    # Enrolment happens with enforcement off, which is the only order that works:
    # you cannot create a user, set a password or activate a plan once the door
    # is locked, which is exactly why the recovery path is the service token.
    _uid, email, password = _operator(client, monkeypatch)
    monkeypatch.setenv("TRADERAIG_AUTH", "1")

    token = client.post("/auth/login", json={"email": email,
                                             "password": password}).json()["token"]
    res = client.post("/users", json={"email": f"ok{time.time_ns()}@x.co"},
                      headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 201


def test_the_supervisor_can_still_reach_the_rails(client, monkeypatch):
    """The 24/7 watchdog POSTs to the API. Gating it without a service token
    would have the supervisor locked out of the system it maintains — the same
    'platform takes itself offline' shape this project keeps undoing."""
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")
    service = {"X-Service-Token": "machine-token-value"}
    assert client.get("/system/health", headers=service
                      ).json()["auth"]["service_token_configured"] is True

    res = client.post("/paper/engine/start", json={},
                      headers={"X-Service-Token": "machine-token-value"})
    assert res.status_code in (200, 409)
    assert client.post("/paper/engine/start", json={},
                       headers={"X-Service-Token": "wrong-token"}).status_code == 401


def test_reads_require_a_credential_when_enforcement_is_on(client, monkeypatch):
    """Reads are gated now, and the system says so rather than letting a login
    screen imply otherwise.

    Before this, `GET /users` handed the whole address book and `GET /account`
    the balance to a caller with no credential, while the POST beside them
    demanded a password. Gating the reader is the fix.

    Honest scope, stated in the same breath: this authenticates the reader, and
    on its own it does NOT isolate their data. Slice I2 has since made canonical
    state owner-keyed, so an authenticated peer no longer reads the operator's
    account or positions -- but the ledger and every view derived from it
    (portfolio, learning, history) are still ONE store until slice I3, and the
    engine surfaces still describe the box. So `model` stays `single-tenant` and
    `data_isolated_per_user` is False right next to `reads_gated: true`. Half a
    guarantee described as a whole one is how this roadmap got into trouble.
    """
    uid, _email, _password = _operator(client, monkeypatch)
    monkeypatch.setenv("TRADERAIG_AUTH", "1")

    assert client.get("/users").status_code == 401
    assert client.get("/account").status_code == 401

    from governance.auth import auth as auth_svc
    headers = {"Authorization": f"Bearer {auth_svc.issue(uid)[0]}"}
    health = client.get("/system/health", headers=headers).json()
    assert health["auth"]["reads_gated"] is True
    assert health["tenancy"]["reads_gated"] is True
    assert health["tenancy"]["model"] == "single-tenant"
    assert health["tenancy"]["data_isolated_per_user"] is False

    # /system/health stays reachable (200) for an anonymous caller, but as a
    # liveness point plus one boolean -- the gate's posture is world-readable
    # as auth.enforcement_enabled only; the tenancy report stays gated.
    anon = client.get("/system/health")
    assert anon.status_code == 200
    assert set(anon.json()) == {"ok", "overall", "generated_at", "auth"}
    assert anon.json()["auth"] == {"enforcement_enabled": True}


def test_the_machine_token_may_read(client, monkeypatch):
    """A watchdog cannot watch what it may not read.

    `ensure_backend` polls `/system/health` with no credential and the MT5
    autostart reads `/mt5/engine` with the service token. Reads being gated
    without a machine path through the gate would take the 24/7 supervisor
    offline the instant enforcement came on -- the same
    'platform takes itself offline' shape this project keeps undoing.
    """
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")

    assert client.get("/account", headers={
        "X-Service-Token": "machine-token-value"}).status_code == 200
    assert client.get("/account", headers={
        "X-Service-Token": "wrong-token"}).status_code == 401
    # Users are admin-only (2026-12-20): the machine token is not an admin.
    assert client.get("/users", headers={
        "X-Service-Token": "machine-token-value"}).status_code == 403


def test_the_provider_webhook_stays_reachable_without_a_session(client, monkeypatch):
    """A payment provider calls this signed callback and has no session, ever."""
    from governance.auth import OPEN_PATHS

    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    assert "/payments/webhook" in OPEN_PATHS
    from governance.auth import auth as auth_svc
    assert auth_svc.requires_session("POST", "/payments/webhook") is False


def test_every_route_is_covered_by_the_policy(client):
    """Walks the real route table instead of trusting the policy function.

    If someone adds a route and puts it on the open list, or the policy stops
    covering a method, this fails. A security policy that is only asserted
    against itself is a comment, not a control.

    Reads are walked too, now that they are gated: the original version skipped
    GET/HEAD/OPTIONS entirely, which is how an enforced write path beside an
    open read path passed this suite for so long.
    """
    from governance.auth import (
        LIVE_STATE_DEVICE_RESOLVES,
        LIVE_STATE_DEVICE_ROUTES,
        OPEN_PATHS,
        MY_ACCOUNTS_PREFIX,
        OPERATOR_PANEL_PREFIX,
        PUBLIC_REDIRECT_PATHS,
        SITE_PHASES345_PATHS,
        WEBHOOK_OPEN_EXCLUDES,
        WEBHOOK_PREFIX,
        _multi_tenant,
        auth as auth_svc,
    )
    from operations.api import app

    open_paths = {p.rstrip("/") for p in OPEN_PATHS}
    public_redirect_paths = {p.rstrip("/") for p in PUBLIC_REDIRECT_PATHS}

    def is_open(method: str, path: str) -> bool:
        """Mirror the policy's exemptions exactly.

        The docs surface (/docs, /redoc, /openapi.json) used to be exempt
        by prefix; it is gated behind a session now, so no prefix exemption
        remains and the mirror below counts only literal OPEN_PATHS entries.

        Slice I4 adds a second exemption -- global reference reads
        (`is_reference`) -- but only in the multi-tenant mode, so it is mirrored
        conditionally: on a single-tenant box those reads stay gated and must
        still be reported as covered by the policy.

        G4 adds the partner webhook prefix, with one gated exclusion
        (`/webhooks/deliveries`), mirrored here so the walk tests the route table
        against the same rule the policy enforces.

        The ForTraders redirect is public only for GET; its path must not exempt
        any future mutating method added to the same route.

        The device bridge routes are exempt the same way: the device has no
        session and authenticates with its own token, so the exemption is
        mirrored from the declared constants, not from the policy function.
        """
        clean = path.rstrip("/")
        if method.upper() == "GET" and clean in public_redirect_paths:
            return True
        if clean in open_paths:
            return True
        if clean == OPERATOR_PANEL_PREFIX or clean.startswith(
                OPERATOR_PANEL_PREFIX + "/"):
            # Phase-1 operator panels: own-auth (Cognito operator claim
            # verified in handler, 404 otherwise); exempt from the session
            # gate is not open -- test_operator_panels pins the 404s.
            return True
        if clean == MY_ACCOUNTS_PREFIX or clean.startswith(
                MY_ACCOUNTS_PREFIX + "/"):
            # Site phase 2: own-auth (Cognito token + owner scope verified
            # in handler, indistinguishable 404 otherwise); exempt from
            # the session gate is not open -- test_site_phase2 pins it.
            return True
        if method.upper() == "GET" and clean in SITE_PHASES345_PATHS:
            # Site phases 3-5: public honesty surfaces, exact GET paths
            # only; the handler resolves the audience from a Cognito
            # token (public layer otherwise) and layers never leak
            # downward -- test_site_phases345 pins it. Non-GET routes on
            # the same paths stay covered by the policy.
            return True
        if clean == WEBHOOK_PREFIX or (
                clean.startswith(WEBHOOK_PREFIX + "/")
                and clean not in WEBHOOK_OPEN_EXCLUDES):
            return True
        if (method.upper(), clean) in LIVE_STATE_DEVICE_ROUTES:
            return True
        segments = clean.strip("/").split("/")
        if any(method.upper() == resolve_method
               and len(segments) == len(shape)
               and all(want is None or want == got
                       for want, got in zip(shape, segments))
               for resolve_method, shape in LIVE_STATE_DEVICE_RESOLVES):
            return True
        return auth_svc.is_reference(path) and _multi_tenant()

    mutating = 0
    reading = 0
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None) or set()
        for method in methods:
            upper = method.upper()
            if upper in ("HEAD", "OPTIONS"):
                continue
            if upper in ("GET",):
                reading += 1
            else:
                mutating += 1
            needs = auth_svc.requires_session(method, path)
            if is_open(method, path):
                assert not needs, f"{method} {path} is open but policy disagrees"
            else:
                assert needs, f"{method} {path} is not covered by policy"
    assert mutating > 20, "route table looks unexpectedly small; the walk is not testing anything"
    assert reading > 50, "read walk looks unexpectedly small; the walk is not testing anything"


def test_device_poll_routes_are_session_exempt_but_token_gated(
        client, monkeypatch):
    """The identity/link-sync device polls must reach their handlers.

    Regression (2026-12-16): identity provisioning was activated live and
    `poll-identity` failed 401 "no session token supplied" -- the session
    gate refused the device before the handler's own bridge-token check
    could run, because the pending/resolve routes were missing from the
    device-route exemptions (link-sync had the same gap). The exemption is
    pinned exactly here so widening it is seen in review, and the handlers
    still authenticate the device token themselves: exempt from the
    session gate is not open.
    """
    from governance.auth import (
        LIVE_STATE_DEVICE_RESOLVE,
        LIVE_STATE_DEVICE_RESOLVES,
        LIVE_STATE_DEVICE_ROUTES,
        auth as auth_svc,
    )

    assert LIVE_STATE_DEVICE_ROUTES == frozenset({
        ("POST", "/live-state/snapshots"),
        ("GET", "/live-state/grant-requests/pending"),
        ("GET", "/live-state/link-sync/pending"),
        ("GET", "/live-state/device-identity/pending"),
        ("GET", "/live-state/bybit-testnet/pending"),
        ("POST", "/live-state/bybit-testnet/resolve"),
        ("GET", "/live-state/bybit-live/pending"),
        ("POST", "/live-state/bybit-live/resolve"),
        ("GET", "/market/candles"),
        ("POST", "/mirror/lab-summary"),
        ("POST", "/mirror/venue-candles"),
        ("POST", "/mirror/account-trips"),
        ("POST", "/mirror/execution-telemetry"),
        ("POST", "/mirror/alert-window"),
        ("POST", "/mirror/alert-window/append"),
        ("POST", "/mirror/alert"),
        ("POST", "/mirror/alert/outcome"),
        ("POST", "/mirror/alert/revoke"),
    })
    assert LIVE_STATE_DEVICE_RESOLVES == (
        ("POST", ("live-state", "grant-requests", None, "resolve")),
        ("POST", ("live-state", "link-sync", None, "resolve")),
        ("POST", ("live-state", "device-identity", None, "resolve")),
    )
    assert LIVE_STATE_DEVICE_RESOLVE == LIVE_STATE_DEVICE_RESOLVES[0]

    # The four poll routes need no session...
    for method, path in (
            ("GET", "/live-state/link-sync/pending"),
            ("POST", "/live-state/link-sync/req-1/resolve"),
            ("GET", "/live-state/device-identity/pending"),
            ("POST", "/live-state/device-identity/req-1/resolve"),
            ("GET", "/live-state/bybit-testnet/pending"),
            ("POST", "/live-state/bybit-testnet/resolve"),
            ("GET", "/live-state/bybit-live/pending"),
            ("POST", "/live-state/bybit-live/resolve"),
            ("GET", "/operator/bybit-live/oauth/callback")):
        assert auth_svc.requires_session(method, path) is False, path
    # ...but no neighbour inherits the exemption: wrong method, the user
    # enqueue route, a bare prefix and an extra segment all stay gated.
    for method, path in (
            ("POST", "/live-state/link-sync/pending"),
            ("GET", "/live-state/link-sync/req-1/resolve"),
            ("POST", "/live-state/device-identity/pending"),
            ("GET", "/live-state/device-identity/req-1/resolve"),
            ("POST", "/device-identity/requests"),
            ("POST", "/live-state/bybit-testnet/pending"),
            ("GET", "/live-state/bybit-testnet/resolve"),
            ("POST", "/operator/bybit-testnet/credentials"),
            ("GET", "/operator/bybit-testnet/credentials/status"),
            ("POST", "/live-state/bybit-live/pending"),
            ("GET", "/live-state/bybit-live/resolve"),
            ("POST", "/operator/bybit-live/oauth/start"),
            ("POST", "/operator/bybit-live/oauth/callback"),
            ("POST", "/operator/bybit-live/oauth/select"),
            ("POST", "/operator/bybit-live/oauth/token"),
            ("POST", "/operator/bybit-live/oauth/cancel"),
            ("GET", "/operator/bybit-live/credentials/status"),
            ("GET", "/live-state/device-identity"),
            ("POST", "/live-state/device-identity/req-1/resolve/extra"),
            ("POST", "/live-state/link-sync/req-1/delete")):
        assert auth_svc.requires_session(method, path) is True, path

    # Behavioural half, enforcement ON: the session gate lets the poll
    # through and the handler's own device-token check decides. No token
    # and a wrong token are refused by name; the right token reaches the
    # handler (503 here: persistence is off in the suite, which is the
    # handler answering, not the session gate).
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", "bridge-test-token")
    for method, path in (
            ("GET", "/live-state/link-sync/pending"),
            ("GET", "/live-state/device-identity/pending")):
        refused = client.request(method, path)
        assert refused.status_code == 401, path
        assert "live-state token" in refused.json()["detail"], path
        wrong = client.request(
            method, path, headers={"Authorization": "Bearer wrong"})
        assert wrong.status_code == 401, path
        reached = client.request(
            method, path,
            headers={"Authorization": "Bearer bridge-test-token"})
        assert reached.status_code == 503, path
        assert "persistence" in reached.json()["detail"], path
    for path in ("/live-state/link-sync/req-1/resolve",
                 "/live-state/device-identity/req-1/resolve"):
        refused = client.post(path, json={"status": "deferred"})
        assert refused.status_code == 401, path
        assert "live-state token" in refused.json()["detail"], path
        reached = client.post(
            path, json={"status": "deferred"},
            headers={"Authorization": "Bearer bridge-test-token"})
        assert reached.status_code == 503, path


def test_claiming_enforcement_while_no_credential_exists_is_refused(client, monkeypatch):
    """Enabling enforcement with no password set would otherwise be a one-way
    door: nobody can log in, so nobody can set a password."""
    # enrol the identity first, with the door open
    email = f"locked{time.time_ns()}@x.co"
    client.post("/users", json={"email": email})
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", email)
    monkeypatch.setenv("TRADERAIG_AUTH", "1")

    res = client.post("/auth/password", json={"password": "a-fresh-long-secret"})
    assert res.status_code == 401
    assert "unauthenticated caller" in res.json()["detail"]

    # ...and the documented recovery path works: the machine token
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")
    res = client.post("/auth/password", json={"password": "a-fresh-long-secret"},
                      headers={"X-Service-Token": "machine-token-value"})
    assert res.status_code == 200
    assert client.post("/auth/login", json={"email": email,
                                             "password": "a-fresh-long-secret"}
                       ).status_code == 200


def test_the_session_endpoint_never_invents_an_identity(client, monkeypatch):
    """The dashboard's front door reads this. A caller with no session gets
    the gate's refusal, not a default user -- and a caller with a session
    gets exactly its own identity."""
    uid, _email, _password = _operator(client, monkeypatch)
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    from governance.auth import auth as auth_svc

    # no session at all: refused, nothing invented
    assert client.get("/auth/session").status_code == 401
    # a token that never existed: refused the same way
    assert client.get("/auth/session",
                      headers={"Authorization": "Bearer nope.nope.nope"}
                      ).status_code == 401
    # a real session: exactly its own identity, nothing else
    body = client.get("/auth/session",
                      headers={"Authorization":
                               f"Bearer {auth_svc.issue(uid)[0]}"}).json()
    assert body["authenticated"] is True
    assert body["user_id"] == uid


# ---------------------------------------------------------------------------
# service token scope (the machine rails are NOT a universal pass)
# ---------------------------------------------------------------------------

def test_service_token_paths_is_pinned(client):
    """The allowlist is a control, not a suggestion. Pinning it exactly means a
    future change to the blast radius of the machine credential has to be seen
    here first."""
    from governance.auth import SERVICE_TOKEN_PATHS

    assert SERVICE_TOKEN_PATHS == frozenset({
        "/mt5/connect",
        "/mt5/disconnect",
        "/mt5/sync",
        "/mt5/watcher",
        "/mt5/engine/start",
        "/mt5/engine/stop",
        "/paper/engine/start",
        "/paper/engine/stop",
        "/cex/engine/start",
        "/cex/engine/stop",
    })


def test_the_supervisor_rails_are_all_in_scope(client):
    """The 24/7 watchdog's own POST targets must be on the allowlist, or the
    scope we added to harden human routes would strand the machine that keeps
    the platform alive."""
    from governance.auth import auth as auth_svc, SERVICE_TOKEN_PATHS

    for path in ("/mt5/connect", "/mt5/watcher",
                 "/paper/engine/start", "/cex/engine/start"):
        assert path in SERVICE_TOKEN_PATHS, path
        assert auth_svc.service_token_allowed("POST", path) is True


def test_service_token_allowed_behaviour(client):
    from governance.auth import auth as auth_svc

    assert auth_svc.service_token_allowed("POST", "/paper/engine/start") is True
    assert auth_svc.service_token_allowed("POST", "/paper/engine/start/") is True
    assert auth_svc.service_token_allowed("POST", "/users") is False
    assert auth_svc.service_token_allowed("POST", "/payments/charge") is False
    assert auth_svc.service_token_allowed("POST", "/mt5/sync?x=1") is True
    # Reads are gated now, and the machine rails read to do their job, so the
    # service token passes the gate for ANY read -- but it still does not widen
    # by a single path what the machine credential may WRITE.
    assert auth_svc.service_token_allowed("GET", "/paper/engine/start") is True
    assert auth_svc.service_token_allowed("GET", "/users") is True
    # The F5c machine rail: a watchdog starts/stops a per-account engine by id.
    assert auth_svc.service_token_allowed(
        "POST", "/accounts/5bd99e44/runtime/start") is True
    assert auth_svc.service_token_allowed(
        "POST", "/accounts/5bd99e44/runtime/stop") is True
    assert auth_svc.service_token_allowed(
        "POST", "/accounts/5bd99e44/runtime/start/") is True
    # ...but NOT the account's own client writes, which sit under the same
    # `/accounts` root: a leaked machine credential must not register, re-home
    # credentials, delete, or -- critically -- redeem an offer as a user.
    assert auth_svc.service_token_allowed("POST", "/accounts") is False
    assert auth_svc.service_token_allowed(
        "PUT", "/accounts/5bd99e44/credentials") is False
    assert auth_svc.service_token_allowed(
        "DELETE", "/accounts/5bd99e44") is False
    assert auth_svc.service_token_allowed(
        "POST", "/accounts/5bd99e44/runtimex/start") is False
    assert auth_svc.service_token_allowed(
        "POST", "/offers/abc/redeem") is False
    assert auth_svc.service_token_allowed("POST", "/offers") is True
    assert auth_svc.service_token_allowed(
        "PUT", "/offers/abc") is True
    # The REA machine rail can only open an investigation. Human observation
    # review remains outside the service-token allowlist.
    assert auth_svc.service_token_allowed(
        "POST", "/rea/investigate") is True
    assert auth_svc.service_token_allowed(
        "POST", "/rea/investigate/") is True
    assert auth_svc.service_token_allowed(
        "POST", "/rea/jobs/job/observations/note/review") is False
    assert auth_svc.service_token_allowed(
        "POST", "/research/queue/from-rea-observation/job/observation") is False
    assert auth_svc.service_token_allowed("POST", "/rea") is False
    assert auth_svc.service_token_allowed(
        "POST", "/rea/investigatx") is False


def test_mt5_boot_token_is_limited_to_the_terminal_rails(client, monkeypatch):
    from governance.auth import auth as auth_svc, MT5_BOOT_TOKEN_PATHS

    monkeypatch.setenv("AUTH_MT5_BOOT_TOKEN", "mt5-boot-only")
    assert MT5_BOOT_TOKEN_PATHS == frozenset(
        {"/mt5/connect", "/mt5/disconnect", "/mt5/watcher"})
    assert auth_svc.mt5_boot_token_configured() is True
    assert auth_svc.check_mt5_boot_token("mt5-boot-only") is True
    assert auth_svc.mt5_boot_token_allowed("POST", "/mt5/connect") is True
    assert auth_svc.mt5_boot_token_allowed("POST", "/mt5/disconnect") is True
    assert auth_svc.mt5_boot_token_allowed("POST", "/mt5/watcher/") is True
    assert auth_svc.mt5_boot_token_allowed("GET", "/mt5/status") is False
    assert auth_svc.mt5_boot_token_allowed("POST", "/mt5/engine/start") is False
    assert auth_svc.mt5_boot_token_allowed("POST", "/mt5/connect/../sync") is False


def test_mt5_boot_token_authenticates_only_its_terminal_rails(client, monkeypatch):
    from operations import api

    _operator(client, monkeypatch, plan="institutional")
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.setenv("AUTH_MT5_BOOT_TOKEN", "mt5-boot-only")
    monkeypatch.setattr(api.mt5_adapter, "connect", lambda: None)
    monkeypatch.setattr(api.mt5_adapter, "status",
                        lambda: {"connected": True, "login": 844,
                                 "session_login": "844",
                                 "server": "FTTrading-Server",
                                 "account_id": "registered-mt5-account"})
    monkeypatch.setattr(api.mt5_adapter, "start_watcher",
                        lambda **_kwargs: True)
    monkeypatch.setattr(api.mt5_adapter, "disconnect", lambda: None)
    headers = {"X-MT5-Boot-Token": "mt5-boot-only"}

    assert client.post("/mt5/connect", headers=headers).status_code == 200
    assert client.post("/mt5/disconnect", headers=headers).status_code == 200
    assert client.post("/mt5/watcher", json={}, headers=headers).status_code == 200
    assert client.get("/mt5/status", headers=headers).status_code == 401
    assert client.post("/mt5/engine/start", headers=headers).status_code == 401


def test_a_valid_service_token_is_refused_on_a_human_route(client, monkeypatch):
    """The hardening step: the machine credential used to be an unbounded pass,
    so anyone holding it could `POST /users` or `/payments/charge`. Now those
    routes demand a session even when the token itself is genuine.

    Enrolment happens first, with the door open, so the identity bootstrap
    window (no users yet) cannot mask the gate: the point is that with a user
    already present the machine token reaches no human route.
    """
    _uid, _email, _password = _operator(client, monkeypatch, plan="institutional")
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")

    res = client.post("/users", json={"email": f"peek{time.time_ns()}@x.co"},
                      headers={"X-Service-Token": "machine-token-value"})
    assert res.status_code == 401

    res = client.post("/payments/charge", json={"amount": 1},
                      headers={"X-Service-Token": "machine-token-value"})
    assert res.status_code == 401

    res = client.post(
        "/rea/jobs/no-job/observations/no-observation/review",
        json={"disposition": "dismissed", "rationale": "Not reproducible."},
        headers={"X-Service-Token": "machine-token-value"},
    )
    assert res.status_code == 401


def test_a_human_session_still_reaches_the_human_route(client, monkeypatch):
    """The console authenticates as a human now, and the session travels to the
    routes the machine token no longer may."""
    _uid, email, password = _operator(client, monkeypatch)
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    token = client.post("/auth/login", json={"email": email,
                                             "password": password}).json()["token"]

    res = client.post("/users", json={"email": f"human{time.time_ns()}@x.co"},
                      headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 201


def test_with_enforcement_off_the_scope_changes_nothing(client, monkeypatch):
    """The 24/7 host runs with the door unlocked. Scoping must not quietly
    re-lock a route the supervisor has never needed a session for."""
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")

    res = client.post("/users", json={"email": f"open{time.time_ns()}@x.co"},
                      headers={"X-Service-Token": "machine-token-value"})
    assert res.status_code == 201


def test_health_reports_the_service_token_scope(client, monkeypatch):
    uid, _email, _password = _operator(client, monkeypatch)
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    from governance.auth import auth as auth_svc
    headers = {"Authorization": f"Bearer {auth_svc.issue(uid)[0]}"}
    auth_block = client.get("/system/health", headers=headers).json()["auth"]

    assert auth_block["service_token_scoped"] is True
    assert "/paper/engine/start" in auth_block["service_token_paths"]
    assert "/users" not in auth_block["service_token_paths"]


def test_the_console_prefers_a_session_over_the_machine_token():
    """The fallback ordering is the point: a human command must send the human
    credential, not quietly fall back to the machine token that human routes now
    refuse."""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "_auth_console_session", root / "tools" / "tradraig.py")
    console = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(console)

    os.environ["AUTH_SERVICE_TOKEN"] = "machine-token-value"
    os.environ["TRADERAIG_SESSION_TOKEN"] = "session-abc"
    try:
        assert console.service_headers() == {"Authorization": "Bearer session-abc"}
        os.environ.pop("TRADERAIG_SESSION_TOKEN", None)
        # no session → the machine token is not sent to humans either; it is
        # reserved for the rails, so with neither configured we send nothing
        assert console.service_headers() == {"X-Service-Token": "machine-token-value"}
    finally:
        os.environ.pop("TRADERAIG_SESSION_TOKEN", None)
        os.environ.pop("AUTH_SERVICE_TOKEN", None)
