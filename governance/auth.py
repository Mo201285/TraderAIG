"""Authentication policy and caller credentials for the control plane.

Why this module exists
----------------------
Authentication identifies the request caller when a valid user session or
developer token is presented. Without a user credential, the application may
still resolve the configured principal for its single-operator compatibility
mode; that fallback is not proof of caller identity. The policy is exposed
through `auth_policy()` so authentication and tenant data isolation are not
mistaken for the same guarantee.

What this is NOT
----------------
This is **not** multi-tenancy, and it does not become multi-tenancy by having a
login. It authenticates a caller; it does not give each caller their own
canonical state, ledger or engine. `PROJECT_MAP` Phase A stays open for that.

Stdlib only, deliberately
-------------------------
`hashlib.scrypt` and `hmac` cover password hashing and token signing, so this
adds no dependency. The signing secret comes from the existing DPAPI vault, so
it is encrypted at rest on this host rather than sitting in a `.env` like the
credential that was committed by mistake last week.

Enforcement is on by default and opt-out only with an explicit false-like
`TRADERAIG_AUTH` value. Multi-tenant mode can force it on regardless. The
effective policy is described by `auth_policy()` rather than assumed. The 24/7
supervisor POSTs to the API, so turning enforcement on without a service token
would have the watchdog authenticating the rails and failing — the same
"platform takes itself offline" shape this project keeps having to undo.
`service_token_configured()` is reported in `/system/health` for that reason.
"""
from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional, Set

log = logging.getLogger(__name__)

# scrypt cost parameters. n=2**14 with r=8 is ~16MB and ~50-100ms per hash on
# this host: slow enough to make an offline guess expensive, fast enough that a
# human logging in does not notice. Stored in the hash string so the parameters
# can be raised later without invalidating existing credentials.
_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SALT_BYTES = 16

TOKEN_TTL_SECONDS = 12 * 3600
TOKEN_VERSION = "v1"

# Routes that must stay reachable WITHOUT a session while enforcement is on.
# Each one is a deliberate exception, not an oversight:
#   /auth/*        - you cannot authenticate with a session you do not have yet
#   /system/health - liveness plus one boolean: the handler answers
#                       an anonymous caller with {ok, overall,
#                       generated_at} plus auth: {enforcement_enabled}
#                       and nothing else, so a watchdog or a human
#                       can see the box is up and whether the session
#                       gate is on, without being handed the
#                       auth/tenancy model or live venue state. The
#                       full report needs a session (or a service
#                       token, or loopback).
#   /payments/webhook - a payment provider calls this signed callback, has no
#                       session and never will; it is verified by HMAC instead
#   GET /r/fortraders - a fixed public affiliate redirect; only an aggregate
#                       request counter is stored, never visitor data
#   /site          - the public product surface (28.2.A): curated to carry no
#                       tenant data, so it must answer an anonymous visitor on
#                       any deployment, single-tenant included
# Deliberately NOT open (health-gating, Phase 4): /auth/session (a caller
# holding a token asks it; a caller holding nothing learns nothing),
# /auth/rate-limit (the 429 response itself carries retry_after_seconds),
# /docs, /openapi.json, /redoc (the API schema is not a public document).
OPEN_PATHS = frozenset({
    "/auth/login",
    "/auth/password",
    "/auth/cognito",
    "/auth/cognito/policy",
    "/system/health",
    "/payments/webhook",
    "/site",
})

# This exact redirect is public for GET only. Unsupported methods remain
# session-gated rather than inheriting the broader OPEN_PATHS exception.
PUBLIC_REDIRECT_PATHS = frozenset({
    "/r/fortraders",
    # Bybit redirects the browser here with a one-time code; handler
    # validates the one-time PKCE state before any provider exchange.
    "/operator/bybit-live/oauth/callback",
})
# NOTE: `/auth/logout` is deliberately NOT in this list. It is the one auth route
# that requires a session, because its whole job is to revoke the session it is
# given — an earlier version excluded the entire `/auth/` prefix for convenience
# and logout then had no way to know which session to end.

# Inbound partner webhooks (G4): a third-party provider calls these signed
# callbacks, has no session and never will. Like `/payments/webhook` they are
# authenticated by the caller's own signature (HMAC over the body with a
# per-provider secret held in the vault), so demanding a session would make them
# unreachable while adding no security. This is a *prefix* rather than an exact
# path because the route is `/webhooks/{provider_id}/referral`; the shared root
# is `/webhooks`, and the route itself refuses any provider whose signing secret
# is not enrolled (verify-then-accept, fail-closed).
#
# One path under the root is deliberately NOT open: `/webhooks/deliveries` is an
# operator's read of the delivery log, which is gated like any other read. A
# partner must not be able to enumerate the platform's view of its traffic, so
# the exclusion is explicit rather than left to chance.
# Phase-1 operator panels (2026-12-26): own-auth routes like the webhooks
# above, but stricter. The handler verifies a Cognito ID token's operator
# claim server-side on EVERY request and answers 404 to everyone else --
# public, registered, account owner, admin without the claim, local session
# alone, and the machine service token (explicitly excluded in
# service_token_allowed below). Session middleware must not 401 the path
# first: a 401 would announce the surface the 404 exists to hide.
OPERATOR_PANEL_PREFIX = "/operator/panels"

# Site phase 2 «حساباتي والمراقبة» (2027-01-01): own-auth owner routes.
# The handler verifies a Cognito ID token server-side on EVERY request
# and answers an indistinguishable 404 to everyone else (no token, bad
# token, non-owner, machine service token). Registration is monitoring
# only and grants no clearance/consent/Algo. Session middleware must not
# 401 the prefix first, for the same reason as the operator panels.
MY_ACCOUNTS_PREFIX = "/my/accounts"

# Site phases 3-5 (2027-01-01): public honesty surfaces, GET only.
# The handler resolves the audience server-side from a Cognito ID token
# on EVERY request (no/invalid token = public layer only, valid token =
# registered, operator claim = operator; layers never leak downward),
# and the payloads carry no account, price, order, clearance or consent
# data. Session middleware must not 401 these exact GET paths first, or
# the public layer is unreachable anonymously (proven live 2027-01-02:
# all three answered 401). Exact paths, GET only: neighbouring paths and
# every non-GET method stay session-gated.
SITE_PHASES345_PATHS = frozenset({
    "/site/reports",
    "/site/chart-honesty",
    "/site/launch-status",
})

WEBHOOK_PREFIX = "/webhooks"
WEBHOOK_OPEN_EXCLUDES = frozenset({"/webhooks/deliveries"})

# Device bridge (Phase 1, bundle §3): the device pushes snapshots and polls
# deferred grant/revoke requests with its own provisioned token
# (TRADERAIG_LIVE_STATE_TOKEN). Like the partner webhooks above, the device
# has no session and never will, so demanding one would make the bridge
# unreachable in production while adding no security: the route itself
# authenticates the bridge token (503 unconfigured, 401 invalid).
# Only the device-authenticated routes match -- GET
# /live-state/snapshots/{account_id} and GET /mirror/* are deliberately NOT
# here: the site reads them with a session, and the routes enforce
# ownership. The mirror POSTs are device-authenticated the same way as the
# live-state POST: the device has no session and authenticates with the
# same bridge token (TRADERAIG_LIVE_STATE_TOKEN); the route itself
# authenticates it (503 unconfigured, 401 invalid).
# The five alert POSTs (alert-window, alert-window/append, alert,
# alert/outcome, alert/revoke) belong here too: the December bridge pushes
# them with the same token, and each handler authenticates it via
# _mirror_envelope before any write.
# The link-sync and device-identity polls belong here for the same reason:
# the device pulls pending cloud->device rows (GET .../pending) and reports
# the outcome (POST .../<request_id>/resolve) with the bridge token, and
# every one of those handlers calls _live_state_device_token before any
# read or write. Leaving them out did not add security -- it made the
# session gate refuse the device poll with 401 "no session token supplied"
# before the handler's own device-token check could run (proven live
# 2026-12-16 when identity provisioning was activated: poll-identity could
# never reach the cloud queue). The cloud enqueue route
# POST /device-identity/requests is deliberately NOT here: it is a user
# action for the acting principal and stays session-gated.
# The routes are declared as importable constants (webhook precedent) so the
# policy-coverage test can mirror the exemption without calling the policy
# itself: a policy asserted only against itself is a comment, not a control.
LIVE_STATE_DEVICE_ROUTES = frozenset({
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
# The resolve routes carry a variable request id:
# POST /live-state/grant-requests/<request_id>/resolve,
# POST /live-state/link-sync/<request_id>/resolve and
# POST /live-state/device-identity/<request_id>/resolve.
# None marks the variable segment; every other segment must match
# literally, so no neighbouring route inherits the exemption.
LIVE_STATE_DEVICE_RESOLVES = (
    ("POST", ("live-state", "grant-requests", None, "resolve")),
    ("POST", ("live-state", "link-sync", None, "resolve")),
    ("POST", ("live-state", "device-identity", None, "resolve")),
)
# Backwards-compatible alias: the original grant-requests shape.
LIVE_STATE_DEVICE_RESOLVE = LIVE_STATE_DEVICE_RESOLVES[0]


def _live_state_device_route(method: str, path: str) -> bool:
    """Whether (method, path) is a device-authenticated bridge route."""
    clean = path.split("?")[0].rstrip("/") or "/"
    if (method.upper(), clean) in LIVE_STATE_DEVICE_ROUTES:
        return True
    segments = clean.strip("/").split("/")
    return any(
        method.upper() == resolve_method
        and len(segments) == len(shape)
        and all(want is None or want == got
                for want, got in zip(shape, segments))
        for resolve_method, shape in LIVE_STATE_DEVICE_RESOLVES)

# The machine rails the 24/7 supervisor is allowed to drive with the service
# token. The service token is a MACHINE credential for keeping the engine and the
# venue connections alive — `scripts/ensure_backend.py` POSTs exactly these after
# a reboot — and it is deliberately NOT a universal pass for every mutating
# route. A human action (the console, a dashboard click) uses a session.
#
# This closes a real hole rather than a theoretical one: with an unbounded
# service token, anyone holding it could `POST /users`, `POST /payments/charge`
# or activate an institutional subscription — the row-730 escalation reached
# through a different credential. With enforcement OFF (the default on the 24/7
# host) this scope has no effect, because nothing is gated; with it ON, a service
# token satisfies the session requirement ONLY on these rails, and every other
# mutation needs a real session.
# NOTE (cognito-migration): `/auth/cognito` and `/auth/cognito/policy` are
# deliberately NOT added to SERVICE_TOKEN_PATHS below. They are user login
# routes, not machine rails: a service token must never be able to mint a
# user session.
SERVICE_TOKEN_PATHS = frozenset({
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

# A separate boot credential for attaching the configured MT5 account and
# starting its in-process data watcher. It cannot read status or control engines.
MT5_BOOT_TOKEN_PATHS = frozenset({
    "/mt5/connect",
    "/mt5/disconnect",
    "/mt5/watcher",
})

# Mutating rails whose path carries a dynamic id, so an exact set cannot name
# them: the service token satisfies a mutation whose path *starts with* one of
# these roots AND is not a client route. The one client mutation under the offer
# root is `/offers/{id}/redeem`, which is ownership-gated and must never be
# reachable by a leaked machine credential acting as a user, so `/redeem` is
# excluded explicitly rather than left to chance.
SERVICE_TOKEN_PREFIXES = (
    "/offers",
)

# Path fragments under a SERVICE_TOKEN_PREFIXES root that are explicitly NOT
# service-token-eligible, because they are per-user client actions.
SERVICE_TOKEN_PREFIX_EXCLUDES = (
    "/redeem",
)

# Mutating rails whose path carries a dynamic id *in the middle*, so neither an
# exact set nor a root prefix can name them without also swallowing the client
# routes beside them (a `/accounts` prefix would cover `POST /accounts`,
# `PUT /accounts/{id}/credentials` and `DELETE /accounts/{id}` -- every one of
# them ownership-gated client writes). Each pattern is a path split into
# segments, where `*` matches exactly one segment. This names the F5c runtime
# rail and nothing else: a machine watchdog may start/stop an account's engine
# by id, while the account's own writes stay user-scoped.
SERVICE_TOKEN_SEGMENT_PATTERNS = (
    ("accounts", "*", "runtime"),
    ("accounts", "*", "runtime", "start"),
    ("accounts", "*", "runtime", "stop"),
    ("rea", "investigate"),
)

# Global reference reads: data that belongs to no tenant (broker/provider
# directories, raw market data). They stay reachable without a session once
# multi-tenant enforcement is active, because gating them would not protect any
# tenant's data -- there is no tenant in them -- and would only blind a watchdog
# or a new user trying to look up a venue. Matched by prefix so `/providers/{id}`
# and `/market/quote` are covered by their roots. Deliberately NOT `/auth`: its
# `/auth/logout` is state-changing and must stay gated. `/system/health` stays
# in OPEN_PATHS as a liveness point (the handler strips its payload for
# anonymous callers), the docs routes are gated like any other read, and the
# public product surface `/site` is in OPEN_PATHS too so it answers anonymous
# visitors on any deployment.
REFERENCE_PATHS = (
    "/providers",
    "/market",
)


# Whether more than one tenant exists is a fact only the identity store knows,
# and this module must not import it (identity already imports auth). The API
# layer wires the answer in once; until it does, this is a single-tenant box.
_multi_tenant_provider: Optional["Callable[[], bool]"] = None


def set_multi_tenant_provider(provider: "Optional[Callable[[], bool]]") -> None:
    """Wire "does a second tenant exist?" into the enforcement policy.

    Slice I4: once a second user exists, leaving enforcement off because the
    operator never set `TRADERAIG_AUTH` would gate nothing while a real tenant
    can log in -- the worst of both. The policy therefore turns itself on, and
    `enforcement_enabled()` is the one place that decides it.
    """
    global _multi_tenant_provider
    _multi_tenant_provider = provider


def _multi_tenant() -> bool:
    if _multi_tenant_provider is None:
        return False
    try:
        return bool(_multi_tenant_provider())
    except Exception:  # noqa: BLE001
        # If tenant count cannot be established, retain the stronger auth
        # boundary. A false result here would silently open access precisely
        # when the policy source is unavailable.
        log.exception(
            "multi-tenant provider failed; enabling authentication enforcement")
        return True


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    """Return a self-describing scrypt digest: `scrypt$n$r$p$salt$hash`.

    Self-describing on purpose. A bare hash column silently becomes wrong the
    day the cost parameters change, and every existing credential breaks at
    once with nothing in the data to explain why.
    """
    if not isinstance(password, str) or not password:
        raise ValueError("password must be a non-empty string")
    salt = salt or secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N,
                            r=_SCRYPT_R, p=_SCRYPT_P, dklen=_SCRYPT_DKLEN)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    """Constant-time check of a password against a stored digest.

    Returns False for a missing or unparseable digest rather than raising, so a
    user without a password is a failed login and not a 500.
    """
    if not stored or not isinstance(password, str) or not password:
        return False
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        candidate = hashlib.scrypt(
            password.encode("utf-8"), salt=_unb64(salt_b64), n=int(n), r=int(r),
            p=int(p), dklen=len(_unb64(hash_b64)))
        return hmac.compare_digest(candidate, _unb64(hash_b64))
    except (ValueError, TypeError) as exc:
        log.warning(f"unparseable password digest rejected: {type(exc).__name__}")
        return False


def password_is_set(stored: Optional[str]) -> bool:
    return bool(stored)


@dataclass
class Session:
    user_id: str
    issued_at: float
    expires_at: float
    token_id: str

    def as_dict(self) -> Dict:
        return {"user_id": self.user_id, "issued_at": self.issued_at,
                "expires_at": self.expires_at, "token_id": self.token_id,
                "ttl_seconds": int(self.expires_at - self.issued_at)}


class AuthError(Exception):
    """Authentication or authorisation failure. Never carries the credential."""

    def __init__(self, detail: str, status_code: int = 401) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class AuthService:
    """Issues and verifies session tokens, and owns the signing secret.

    The secret is read from the vault slot `auth.token_secret` (env
    `AUTH_TOKEN_SECRET`) and, when absent, generated once and persisted. If the
    vault cannot persist — a non-Windows host with no env fallback — the secret
    is process-lifetime only and `status()` says so, because otherwise tokens
    would silently stop verifying after a restart and the symptom would look
    like random logouts.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secret: Optional[bytes] = None
        self._secret_persistent = False
        self._revoked: Set[str] = set()
        self._revoked_expiry: Dict[str, float] = {}
        self._load_revocations()
        self._revocation_durable = self._store_writable()

    # -- secret -------------------------------------------------------------
    def _signing_secret(self) -> bytes:
        if self._secret is not None:
            return self._secret
        with self._lock:
            if self._secret is not None:
                return self._secret
            from core.secrets_vault import vault

            existing = vault.read("auth.token_secret")
            if existing:
                self._secret = existing.encode("utf-8")
                self._secret_persistent = vault.is_persistable()
                return self._secret
            generated = secrets.token_urlsafe(48)
            try:
                self._secret_persistent = vault.set("auth.token_secret", generated)
            except Exception:  # noqa: BLE001
                self._secret_persistent = False
            self._secret = generated.encode("utf-8")
            log.info("generated a new token signing secret (persistent=%s)",
                     self._secret_persistent)
            return self._secret

    # -- tokens -------------------------------------------------------------
    def issue(self, user_id: str, ttl_seconds: float = TOKEN_TTL_SECONDS) -> tuple:
        now = time.time()
        payload = {"sub": user_id, "iat": round(now, 3),
                   "exp": round(now + ttl_seconds, 3), "jti": uuid.uuid4().hex}
        body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
        signature = hmac.new(self._signing_secret(), f"{TOKEN_VERSION}.{body}".encode(),
                             hashlib.sha256).digest()
        return f"{TOKEN_VERSION}.{body}.{_b64(signature)}", Session(
            user_id=user_id, issued_at=payload["iat"], expires_at=payload["exp"],
            token_id=payload["jti"])

    def verify(self, token: Optional[str]) -> Session:
        """Verify signature, expiry and revocation. Raises AuthError otherwise."""
        if not token:
            raise AuthError("no session token supplied")
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != TOKEN_VERSION:
            raise AuthError("malformed session token")
        version, body, signature = parts
        expected = hmac.new(self._signing_secret(), f"{version}.{body}".encode(),
                            hashlib.sha256).digest()
        try:
            supplied = _unb64(signature)
        except (ValueError, TypeError):
            raise AuthError("malformed session token") from None
        if not hmac.compare_digest(expected, supplied):
            raise AuthError("session token signature does not match")
        try:
            payload = json.loads(_unb64(body))
        except (ValueError, TypeError):
            raise AuthError("malformed session token") from None
        if payload.get("exp", 0) < time.time():
            raise AuthError("session token has expired", status_code=401)
        with self._lock:
            revoked = payload.get("jti") in self._revoked
        if revoked:
            raise AuthError("session has been revoked", status_code=401)
        return Session(user_id=payload["sub"], issued_at=payload["iat"],
                       expires_at=payload["exp"], token_id=payload["jti"])

    def revoke(self, session: Session) -> None:
        """Logout, and make it survive a restart.

        The earlier version kept the denylist in memory only, which meant a
        reboot resurrected every logged-out session. On a 24/7 host that is not a
        theoretical limit: the machine restarts, and a token the operator
        explicitly threw away starts working again — the credential outlives the
        decision to cancel it. The fix is a durable mirror of the same set,
        written atomically, and the in-memory set stays the fast path so no
        request ever waits on a file.

        Only the token id and its expiry are stored. Neither is a secret: a token
        id is a random uuid, and forging a token still requires the HMAC signing
        secret, so this file is safe to keep unencrypted beside the database.
        """
        with self._lock:
            self._prune_locked()
            self._revoked.add(session.token_id)
            self._revoked_expiry[session.token_id] = session.expires_at
        self._persist_revocations()

    def _prune_locked(self) -> None:
        """Drop revocations whose session has already expired. Caller holds the lock.

        A token id can only be replayed while its token is valid, so once the
        session has expired the entry protects nothing -- and without pruning,
        a process that runs for months accumulates one dead id per logout
        forever, in memory and on disk.
        """
        now = time.time()
        stale = [tid for tid, exp in self._revoked_expiry.items() if exp <= now]
        for tid in stale:
            self._revoked.discard(tid)
            self._revoked_expiry.pop(tid, None)
        # ids carried over without a recorded expiry (older files) are kept:
        # an unknown expiry is not evidence of safety, so err toward revoking

    # -- durable revocation -------------------------------------------------

    def _revocations_path(self) -> str:
        base = os.getenv("TRADERAIG_REVOCATION_FILE")
        if base:
            return base
        root = Path(__file__).resolve().parent.parent
        return str(root / ".data" / "session_revocations.json")

    def _store_writable(self) -> bool:
        """Whether the durable store could be written, probed with a real write.

        Reporting durability only after the first successful logout would mean a
        freshly booted system says "not durable" for the ordinary case of nobody
        having logged out yet -- a field that cries wolf until the first logout
        and then stops telling you anything.

        The probe actually creates and removes a file rather than asking
        `os.access`, because the interesting failure is not "is the directory
        writable" but "can this exact path be created" -- and the two disagree in
        the case that matters here, where a parent path component is a regular
        file, which `os.access` happily reports as writable.
        """
        path = self._revocations_path()
        probe = f"{path}.probe"
        try:
            directory = os.path.dirname(path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(probe, "w", encoding="utf-8") as handle:
                handle.write("")
            os.remove(probe)
            return True
        except OSError:
            try:
                if os.path.exists(probe):
                    os.remove(probe)
            except OSError:
                pass
            return False

    def _load_revocations(self) -> None:
        """Restore revocations at boot, dropping the ones that have expired.

        Pruning on load is what keeps the file from becoming an append-only
        ledger of every session the system ever issued: a token id whose session
        has expired cannot be replayed anyway, so retaining it buys nothing.
        """
        path = self._revocations_path()
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (FileNotFoundError, OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        now = time.time()
        entries = data.get("revoked", {})
        if not isinstance(entries, dict):
            return
        with self._lock:
            for token_id, exp in entries.items():
                try:
                    expiry = float(exp)
                except (TypeError, ValueError):
                    continue
                if expiry > now:
                    self._revoked.add(token_id)
                    self._revoked_expiry[token_id] = expiry

    def _persist_revocations(self) -> None:
        """Mirror the denylist to disk. Never raises.

        A logout must not fail because the disk is full or the directory is
        read-only: refusing the logout would leave the session valid, which is
        strictly worse than accepting it and reporting that the revocation could
        not be made durable. Health says which of the two happened.
        """
        with self._lock:
            payload = {
                "version": 1,
                "revoked": {tid: exp for tid, exp
                            in self._revoked_expiry.items()
                            if exp > time.time()},
            }
        path = self._revocations_path()
        try:
            directory = os.path.dirname(path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = f"{path}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            os.replace(tmp, path)
            with self._lock:
                self._revocation_durable = True
        except OSError:
            with self._lock:
                self._revocation_durable = False

    def revocation_is_durable(self) -> bool:
        """Whether a logout would survive a restart. Reported in health.

        False means the platform is running with in-memory revocation, which is
        a real limit and not something to discover during an incident.
        """
        return self._revocation_durable

    # -- machine callers ----------------------------------------------------
    def service_token_configured(self) -> bool:
        """True when a non-interactive caller (watchdog, console, smoke) can
        authenticate. Reported in health so enabling enforcement on a 24/7 host
        cannot silently strand the rails."""
        token = os.getenv("AUTH_SERVICE_TOKEN", "").strip()
        if token:
            return True
        try:
            from core.secrets_vault import vault
            return bool(vault.read("auth.service_token"))
        except Exception:  # noqa: BLE001
            return False

    def check_service_token(self, supplied: Optional[str]) -> bool:
        expected = os.getenv("AUTH_SERVICE_TOKEN", "").strip()
        if not expected:
            try:
                from core.secrets_vault import vault
                expected = (vault.read("auth.service_token") or "").strip()
            except Exception:  # noqa: BLE001
                expected = ""
        if not expected or not supplied:
            return False
        return hmac.compare_digest(expected, supplied)

    def mt5_boot_token_configured(self) -> bool:
        token = os.getenv("AUTH_MT5_BOOT_TOKEN", "").strip()
        if token:
            return True
        try:
            from core.secrets_vault import vault
            return bool(vault.resolve("auth.mt5_boot_token").strip())
        except Exception:  # noqa: BLE001
            return False

    def check_mt5_boot_token(self, supplied: Optional[str]) -> bool:
        expected = os.getenv("AUTH_MT5_BOOT_TOKEN", "").strip()
        if not expected:
            try:
                from core.secrets_vault import vault
                expected = vault.resolve("auth.mt5_boot_token").strip()
            except Exception:  # noqa: BLE001
                expected = ""
        if not expected or not supplied:
            return False
        return hmac.compare_digest(expected, supplied)

    @staticmethod
    def mt5_boot_token_allowed(method: str, path: str) -> bool:
        clean = path.split("?")[0].rstrip("/") or "/"
        return (method.upper() == "POST"
                and clean in MT5_BOOT_TOKEN_PATHS)

    # -- policy -------------------------------------------------------------
    @staticmethod
    def enforcement_enabled() -> bool:
        """Whether the session gate is active. ON by default (28.19).

        An *unset* `TRADERAIG_AUTH` means enforced, not open: a fresh install
        that never touches the variable still refuses an unauthenticated caller,
        so the login screen is a door that locks. Enforcement is opt-OUT on an
        isolated host -- `TRADERAIG_AUTH=0` (or `false`/`no`/`off`/empty) turns
        it off. The multi-tenant trigger (slice I4) still turns it on regardless
        of the variable, because a second tenant that can log in must not be
        served by a gate that is off.
        """
        raw = os.getenv("TRADERAIG_AUTH", "1").strip().lower()
        enabled = raw not in ("0", "false", "no", "off", "")
        return enabled or _multi_tenant()

    @staticmethod
    def set_multi_tenant_provider(provider: "Optional[Callable[[], bool]]") -> None:
        """Instance-level alias for the module wiring seam (slice I4)."""
        set_multi_tenant_provider(provider)

    @staticmethod
    def is_reference(path: str) -> bool:
        """Whether a path is a global reference read (belongs to no tenant)."""
        clean = path.split("?")[0].rstrip("/") or "/"
        return any(clean == root or clean.startswith(root + "/")
                   for root in REFERENCE_PATHS)

    @staticmethod
    def requires_session(method: str, path: str) -> bool:
        """The enforcement policy, in one readable place.

        Stated rather than assumed: when enforcement is on, **every request
        needs a credential — reads included** — except the named open paths.

        Reads used to be exempt. That left `GET /users` handing the whole
        address book, and `GET /account` handing the balance, to anyone who
        could reach the port while every mutation sat behind a password. A write
        path that is enforced and a read path that is not, on one deployment, is
        the "door that looks like a door" this project removed elsewhere: the
        lock is real, but the window beside it is open.

        What this does NOT claim, because it is not true: gating a reader does
        not make this multi-user. There is one shared canonical state, so an
        authenticated reader still reads the operator's positions, ledger and
        audit trail. `/system/health` reports `model: single-tenant` alongside
        `reads_gated: true` for exactly that reason. This is authentication of
        the READER, not isolation of the DATA — half a guarantee described as a
        whole one is how this roadmap got into trouble.

        Slice I4 adds one exemption, and only in the multi-tenant mode: global
        reference reads (`/providers`, `/market`, docs) belong to no tenant, so
        once a second tenant exists they must not demand a session and are
        reported as `reference_paths`. On a single-tenant box the policy is
        unchanged -- those reads stay gated -- so the exemption cannot be used
        to open a hole nobody asked for.
        """
        # CORS preflight must never require a session. An `OPTIONS` request is
        # the browser asking "may I make this call?" -- it carries no credential
        # by design and reaches no handler logic, so demanding a session here
        # refuses the preflight (401) before CORSMiddleware can answer it, and
        # the browser turns that into a `TypeError: Failed to fetch` on every
        # gated read (the console could not reach `/risk/*` the moment the
        # default flipped ON). This is the one method whose policy is decided by
        # the protocol rather than by the path or the tenant.
        if method.upper() == "OPTIONS":
            return False
        clean = path.split("?")[0].rstrip("/") or "/"
        if (method.upper() == "GET"
                and clean in PUBLIC_REDIRECT_PATHS):
            return False
        if clean in {p.rstrip("/") for p in OPEN_PATHS}:
            return False
        if clean == OPERATOR_PANEL_PREFIX or clean.startswith(
                OPERATOR_PANEL_PREFIX + "/"):
            # Own-auth: handler verifies the Cognito operator claim and
            # answers 404 otherwise (see OPERATOR_PANEL_PREFIX note).
            return False
        if clean == MY_ACCOUNTS_PREFIX or clean.startswith(
                MY_ACCOUNTS_PREFIX + "/"):
            # Own-auth: handler verifies the Cognito token and owner
            # scope, answering 404 otherwise (see MY_ACCOUNTS_PREFIX).
            return False
        if method.upper() == "GET" and clean in SITE_PHASES345_PATHS:
            # Public honesty surfaces: handler resolves the audience
            # from a Cognito token, public layer otherwise (see
            # SITE_PHASES345_PATHS). Non-GET stays gated.
            return False
        if clean == WEBHOOK_PREFIX or (
                clean.startswith(WEBHOOK_PREFIX + "/")
                and clean not in WEBHOOK_OPEN_EXCLUDES):
            return False
        if _live_state_device_route(method, clean):
            return False
        # No docs carve-out (health-gating, Phase 4): /docs, /redoc and
        # /openapi.json are gated like any other read. An operator reads them
        # with a session; nothing public consumes them.
        if AuthService.is_reference(clean) and _multi_tenant():
            return False
        return True

    @staticmethod
    def service_token_allowed(method: str, path: str) -> bool:
        """Is the service token sufficient for this request?

        READS: always. Reads are gated now, and the unattended rails decide
        whether the platform is alive by polling GET endpoints —
        `scripts/ensure_backend.py` reads `/system/health`, the MT5 autostart
        reads `/mt5/engine`. A machine credential that cannot read status cannot
        watch, so withholding it from reads would take the 24/7 supervisor
        offline the moment enforcement came on. The token is a vault-held
        machine secret, and this is strictly narrower than the status quo it
        replaces (reads were open to *anyone* with no credential at all).

        MUTATIONS: only the machine rails. Every other mutating route needs a
        real session, so a leaked machine credential cannot mint entitlements,
        create users or move money (the row-730 escalation, reached here by a
        credential instead of a path parameter).
        """
        clean = path.split("?")[0].rstrip("/") or "/"
        if clean == OPERATOR_PANEL_PREFIX or clean.startswith(
                OPERATOR_PANEL_PREFIX + "/"):
            # The machine token is never an operator. Panels require a
            # server-verified Cognito operator claim, full stop.
            return False
        if clean == MY_ACCOUNTS_PREFIX or clean.startswith(
                MY_ACCOUNTS_PREFIX + "/"):
            # The machine token is never an account owner either.
            return False
        if method.upper() in ("GET", "HEAD", "OPTIONS"):
            return True
        if clean in SERVICE_TOKEN_PATHS:
            return True
        for root in SERVICE_TOKEN_PREFIXES:
            if clean == root or clean.startswith(root + "/"):
                if any(frag in clean
                       for frag in SERVICE_TOKEN_PREFIX_EXCLUDES):
                    return False
                return True
        segments = clean.strip("/").split("/")
        for pattern in SERVICE_TOKEN_SEGMENT_PATTERNS:
            if len(pattern) != len(segments):
                continue
            if all(p == "*" or p == s for p, s in zip(pattern, segments)):
                return True
        return False

    def auth_policy(self) -> Dict:
        return {
            "enforcement_enabled": self.enforcement_enabled(),
            "multi_tenant": _multi_tenant(),
            "rule": "every request requires a session token except the named "
                    "open paths — reads included; the machine token may read "
                    "anything but may mutate only its rails",
            "open_paths": sorted(OPEN_PATHS),
            "public_redirect_paths": sorted(PUBLIC_REDIRECT_PATHS),
            "site_phases345_paths": sorted(SITE_PHASES345_PATHS),
            "reference_paths": list(REFERENCE_PATHS),
            "reads_gated": self.enforcement_enabled(),
            "service_token_configured": self.service_token_configured(),
            "service_token_scoped": True,
            "service_token_paths": sorted(SERVICE_TOKEN_PATHS),
            "mt5_boot_token_configured": self.mt5_boot_token_configured(),
            "mt5_boot_token_scoped": True,
            "mt5_boot_token_paths": sorted(MT5_BOOT_TOKEN_PATHS),
            "token_ttl_seconds": TOKEN_TTL_SECONDS,
            "signing_secret_persistent": self._secret_persistent
            if self._secret is not None else vault_will_persist(),
        }

    def status(self) -> Dict:
        policy = self.auth_policy()
        policy["password_auth"] = "scrypt (hashlib), per-credential salt"
        # Whether a logout survives a restart. A platform reporting only
        # "sessions expire in 12h" would hide the fact that until the first
        # logout is persisted, a reboot brings cancelled credentials back.
        policy["revocation_durable"] = self._revocation_durable
        policy["revocations_tracked"] = len(self._revoked)
        return policy


def vault_will_persist() -> bool:
    try:
        from core.secrets_vault import vault
        return vault.is_persistable()
    except Exception:  # noqa: BLE001
        return False


auth = AuthService()

# ---------------------------------------------------------------------------
# The authenticated caller for the request currently being handled
# ---------------------------------------------------------------------------
#
# WHY THIS EXISTS. `identity.principal_user_id()` names WHO THE SERVER PICKS, and
# for most of this system's life that was the only notion of "who is acting" --
# so every ownership check compared a caller-supplied id against the server's
# own choice, and a session, once added, authenticated a caller without ever
# changing what that caller was allowed to do. A second user with a password
# could therefore act with the operator's authority, and could read or mutate the
# operator's own record through routes that `_own` was written to protect. That
# is not a subtle escalation; it is authentication that changes nothing, which is
# the same failure as the fabricated login screen one layer down.
#
# A contextvar rather than a parameter threaded through every route: the actor
# would otherwise have to be added to `_own`, `_guard` and every guarded call
# site. With no session presented it resolves to `None` and every existing code
# path behaves EXACTLY as before -- the 24/7 deployment runs with enforcement
# off and must not change behaviour because a guard was added.
_current_caller: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "traderaig_current_caller", default=None)


def set_current_caller(user_id: Optional[str]) -> contextvars.Token:
    """Bind the authenticated user for this request. Returns a reset token."""
    return _current_caller.set(user_id)


def reset_current_caller(token: contextvars.Token) -> None:
    """Undo `set_current_caller`, so a recycled context cannot inherit a caller."""
    try:
        _current_caller.reset(token)
    except ValueError:
        _current_caller.set(None)


def current_caller() -> Optional[str]:
    """The authenticated user for this request, or None if none was presented."""
    return _current_caller.get()
