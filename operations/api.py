"""Platform & Operations Core: FastAPI service exposing the system APIs."""

from __future__ import annotations

import asyncio
import json
import math
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

if TYPE_CHECKING:
    from research.market_data import ResearchMarketWindow
    from research.strategy_lab.registry import StrategyRegistry

import contextlib
from fastapi import Body, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from core.logging import get_logger
# `state` is re-exported for callers that bind the process singleton directly
# (two test suites do `from operations.api import app, state`); no route in this
# file uses it any more — they all go through `_caller_state()` (slice I2).
from core.state import (  # noqa: F401
    CanonicalState, set_default_owner_provider, state, state_for)
from decision.candidate import candidate_board
from decision.opportunity import OpportunityStatus
from execution.mt5_adapter import mt5_adapter
from governance.auth import (AuthError, Session, auth, current_caller,
                              reset_current_caller, set_current_caller)
from governance.api_tokens import api_tokens, looks_like_api_token
from governance import cognito_auth, cognito_login
from governance.identity import (
    Entitlement,
    RiskPolicy,
    SubscriptionPlan,
    SubscriptionStatus,
    identity,
)
from learning import experience as learning_experience
from learning.experience import ledger
from learning.performance import attributor
from operations.alerts import alerts
from operations import operator_panels, site_phase2, site_phases345


log = get_logger("operations.api")

_SUBSCRIPTION_EXPIRY_CHECK_INTERVAL_SECONDS = 60.0

# Evidence webhooks are external ingestion seams: the URL pins the source kind,
# and the signature authenticates the sender. They are not user sessions and do
# not carry trade authority, but an unsigned body must never enter the trust
# plane -- a planted macro print or news story is still an attack on research.
EVIDENCE_WEBHOOK_KINDS = ("macro", "sentiment", "ssrn", "news")
EVIDENCE_WEBHOOK_SIGNATURE_HEADER = "X-TAIG-Signature"
EVIDENCE_WEBHOOK_TIMESTAMP_HEADER = "X-TAIG-Timestamp"
# Optional provider event id. It travels on a delivery whose body is already
# signed, so it is authenticated by that signature; it is not a trust input on
# its own. Supplying it opts the delivery into a durable cross-worker replay
# guard beyond the bus's per-item content-hash dedupe.
EVIDENCE_WEBHOOK_EVENT_HEADER = "X-TAIG-Event"
EVIDENCE_WEBHOOK_SIGNATURE_SCHEME = (
    "sha256=HMAC_SHA256(secret, unix_timestamp + '.' + raw_body)")


async def _subscription_expiry_loop() -> None:
    while True:
        try:
            expired = identity.check_expirations()
            if expired:
                log.warning(
                    "subscription expiry check expired %d subscription(s)",
                    len(expired))
        except Exception:  # noqa: BLE001
            log.exception("subscription expiry check failed")
        await asyncio.sleep(_SUBSCRIPTION_EXPIRY_CHECK_INTERVAL_SECONDS)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """App lifespan: start the opt-in terminal market-file ingest.

    The poller is the ingest side of `GET /bridge/market`, so the app owns it —
    otherwise the documented way of booting the API (`uvicorn
    operations.api:app`, which is also what the live smoke test does) reports
    `enabled_by_env: true` while never polling anything. `start()` is
    idempotent, and it is opt-in: without `TRADERAIG_MARKET_BRIDGE=1` nothing
    is started. Never raises — a market poller must not block the boot, and the
    poller is a daemon thread so it never delays shutdown either.

    Identity rehydration also lives here, not only in `main.py`: the cloud
    unit boots `uvicorn operations.api:app` directly, so `main.py` never
    runs there and the in-memory user map stayed empty -- every existing-link
    Cognito login was refused `linked_account_missing` as if the account had
    been deleted. `rehydrate()` is fail-soft (persistence off or a load
    failure returns 0 without clearing the map) and reloads from the
    database, so the second call on a `main.py` boot is harmless.
    """
    try:
        restored = identity.rehydrate()
        log.info(f"Governance rehydrated: users={restored}")
    except Exception as exc:  # noqa: BLE001
        log.warning(f"Governance rehydrate failed (continuing in-memory): {exc}")
    mission_runner = None
    try:
        from research.missions.runner import (
            enabled_by_env as mission_runner_enabled_by_env,
            mission_runner as configured_mission_runner,
        )

        mission_runner = configured_mission_runner
        if mission_runner_enabled_by_env():
            mission_runner.start()
            log.info("research mission runner started")
    except Exception:  # noqa: BLE001
        log.exception("research mission runner failed to start")
    try:
        from operations.market_bridge import MarketBridge, market_bridge

        if MarketBridge.enabled_by_env():
            market_bridge.start(float(os.getenv("MARKET_BRIDGE_INTERVAL", "2")))
            log.info(f"market bridge poller started: {market_bridge.status()}")
    except Exception:  # noqa: BLE001
        log.exception("market bridge poller failed to start")
    history_sync = None
    try:
        from operations.mt5_history_sync import (
            enabled_by_env as mt5_history_sync_enabled_by_env,
            mt5_history_sync,
        )

        history_sync = mt5_history_sync
        if mt5_history_sync_enabled_by_env():
            mt5_history_sync.configure(
                interval_seconds=int(os.getenv(
                    "TRADERAIG_MT5_HISTORY_SYNC_INTERVAL", "60")),
                initial_days=int(os.getenv(
                    "TRADERAIG_MT5_HISTORY_INITIAL_DAYS", "10000")),
            )
            mt5_history_sync.start()
            log.info("MT5 history-only sync started: %s",
                     mt5_history_sync.status())
    except Exception as exc:  # noqa: BLE001
        log.exception("MT5 history-only sync failed to start")
        if history_sync is not None:
            history_sync.report_start_error(exc)
    try:
        from providers.seed import seed_default_providers

        seed_default_providers()
    except Exception:  # noqa: BLE001
        log.exception("external provider seed failed to start")
    try:
        from core.events import bus
        from persistence import events as event_log

        if event_log.enabled_by_env():
            event_log.attach(bus)
            log.info("durable event log attached to the bus")
    except Exception:  # noqa: BLE001
        log.exception("durable event log wiring failed to start")
    try:
        from operations.event_archive import event_archive

        if event_archive.attach():
            log.info("event archive attached to the ops/events feed")
    except Exception:  # noqa: BLE001
        log.exception("event archive wiring failed to start")
    try:
        from operations.autonomous import (autonomous_enabled_by_env,
                                           autonomous_ops)

        if autonomous_enabled_by_env():
            autonomous_ops.start(float(os.getenv("AUTONOMOUS_OPS_INTERVAL",
                                                 "900")))
            log.info(f"autonomous ops loop started: {autonomous_ops.status()}")
    except Exception:  # noqa: BLE001
        log.exception("autonomous ops loop failed to start")
    rea_auto_scanner = None
    try:
        from research.rea.auto import enabled_by_env as rea_auto_enabled_by_env
        from research.rea.auto import rea_auto_scanner as configured_rea_auto_scanner

        rea_auto_scanner = configured_rea_auto_scanner
        if rea_auto_enabled_by_env():
            rea_auto_scanner.start(float(os.getenv(
                "TRADERAIG_REA_AUTO_INTERVAL", "3600")))
            log.info("REA automatic scanner started")
    except Exception:  # noqa: BLE001
        log.exception("REA automatic scanner failed to start")
    account_desk_auto_recovery = None
    try:
        from accounts.auto import enabled_by_env as account_desk_auto_enabled
        from accounts.auto import account_desk_auto_recovery as configured_desk_recovery

        account_desk_auto_recovery = configured_desk_recovery
        if account_desk_auto_enabled():
            configured_desk_recovery.start(float(os.getenv(
                "TRADERAIG_ACCOUNT_DESK_AUTO_INTERVAL", "300")))
            log.info("account desk auto-recovery started")
    except Exception:  # noqa: BLE001
        log.exception("account desk auto-recovery failed to start")
    market_exercise_auto = None
    try:
        from operations.market_exercise import (
            enabled_by_env as market_exercise_enabled,
            market_exercise_auto as configured_market_exercise,
        )

        market_exercise_auto = configured_market_exercise
        if market_exercise_enabled():
            configured_market_exercise.start(
                interval_seconds=float(os.getenv(
                    "TRADERAIG_MARKET_EXERCISE_AUTO_INTERVAL", "900")),
                duration_seconds=float(os.getenv(
                    "TRADERAIG_MARKET_EXERCISE_AUTO_DURATION", "15")),
            )
            log.info("synthetic market exercise loop started")
    except Exception:  # noqa: BLE001
        log.exception("synthetic market exercise loop failed to start")
    expiry_task = asyncio.create_task(
        _subscription_expiry_loop(), name="subscription-expiry-check")
    log.info(
        "subscription expiry checker started interval=%.0fs",
        _SUBSCRIPTION_EXPIRY_CHECK_INTERVAL_SECONDS)
    try:
        yield
    finally:
        if mission_runner is not None:
            mission_runner.stop()
        if history_sync is not None:
            history_sync.stop()
        if rea_auto_scanner is not None:
            rea_auto_scanner.stop()
        if account_desk_auto_recovery is not None:
            account_desk_auto_recovery.stop()
        if market_exercise_auto is not None:
            market_exercise_auto.stop()
        expiry_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await expiry_task


#: The one source of the product version (28.4: never re-typed per surface).
#: The FastAPI app, `GET /health` and the public product surface all read this.
APP_VERSION = "1.0.0"

app = FastAPI(
    title="TraderAIG Institutional Operating Core",
    version=APP_VERSION,
    description="Governance, Research, Decision, Risk/Execution, Learning.",
    lifespan=_lifespan,
)


def _guard(ent: Entitlement, owner_user_id: Optional[str] = None) -> Dict:
    """Server-side authoritative entitlement gate (ENGINEERING MAST 28.17).

    The acting identity is the primary (first configured) user, or the
    explicit ``owner_user_id`` when an endpoint scopes to one owner. While NO
    identity is configured the control plane is in bootstrap mode and passes
    (a fresh install has no principal to be checked against); the dashboard
    surfaces "no identity yet — create one via POST /users". Once a primary
    identity exists, this gate is HARD: a decision endpoint that mutates
    durable state (risk policy, engine, allocation, review apply, change
    requests, MT5 connect, research promote/quarantine/revalidate) is rejected
    with 403 when the acting identity lacks the required entitlement — the
    dashboard never substitutes for this authority.
    """
    actor = owner_user_id or _acting_actor()
    if actor is None:
        return {"active": False, "actor": None, "entitlement": ent.value}
    user = identity.get_user(actor)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    allowed = identity.can(actor, ent)
    if not allowed:
        try:
            identity.record_audit(
                "api", "entitlement.denied", "User", actor,
                {"entitlement": ent.value,
                 "status": user.subscription_status.value,
                 "plan": user.plan.value})
        except Exception:  # noqa: BLE001
            pass
        raise HTTPException(
            status_code=403,
            detail=(f"entitlement '{ent.value}' required — "
                    f"subscription={user.subscription_status.value}, "
                    f"plan={user.plan.value}"))
    return {"active": True, "actor": actor, "entitlement": ent.value}


def _own(user_id: str, *, action: str = "access") -> str:
    """Enforce OWNERSHIP of a caller-supplied `user_id` (28.17/28.18).

    This system is single-tenant, and that is stated rather than faked: there is
    one acting principal and one canonical trading state, so the honest rule is
    that the principal may act on its OWN user record and nobody else's. What
    this replaces is a real hole, not a theoretical one: six routes took a
    caller-supplied `user_id` and returned or mutated that user without ever
    asking who was asking, including `POST /users/{id}/subscription/activate`
    (the entitlement self-service path left deliberately ungated so a new
    principal could not be acquisition-deadlocked) and
    `PUT /users/{id}/risk-policy`. With no authentication layer at all, any
    caller that could reach the port could read another user's entitlements and
    downgrade or upgrade their subscription. The gate was advisory exactly
    where it mattered most.

    Bootstrap passes: with no principal there is no owner to compare against and
    nothing exists yet to protect. Once a principal exists this is HARD, and the
    denial is audited like every other refused authority call.

    This is deliberately NOT called multi-tenancy. Real tenancy needs per-user
    canonical state, per-user ledgers, per-user engines and an authenticated
    caller; the requirement is recorded as an open ORPHAN. What this buys is
    that a single-operator deployment stops pretending the boundary is enforced
    when it was previously an unchecked path parameter.

    The tenant this guard compares against comes from `owner_scope()` (through
    `_acting_actor()`), so it is one seam away from every other authority check
    here, and a refusal is audited as `tenancy.denied` as well as
    `ownership.denied`.
    """
    actor = _acting_actor()
    if actor is None:
        return user_id
    if user_id == actor:
        return user_id
    # Two actions on one refusal, and neither is redundant. `tenancy.denied`
    # states the boundary fact — a caller resolved to one tenant reached for
    # another — which is the language the multi-tenant slices speak and the trail
    # per-tenant state will have to explain. `ownership.denied` is the existing
    # contract the IDOR suite and the operator's runbook read, and dropping it to
    # avoid a duplicate row would break a caller for the sake of tidiness.
    try:
        identity.record_audit(
            "api", "tenancy.denied", "User", user_id,
            {"action": action, "actor": actor, "requested_tenant": user_id})
        identity.record_audit(
            "api", "ownership.denied", "User", user_id,
            {"action": action, "actor": actor})
    except Exception:  # noqa: BLE001
        pass
    raise HTTPException(
        status_code=403,
        detail=(f"ownership denied: this deployment has a single acting "
                f"principal and may only {action} its own user record "
                f"(see /system/health.tenancy)"))

@app.middleware("http")
async def _enforce_session(request: Request, call_next):
    """Require a session for every non-open request when enforcement is on.

    ON by default (28.19): an unset `TRADERAIG_AUTH` no longer means "open", so
    a fresh install refuses an unauthenticated caller and `/system/health.auth`
    reports it as on. Enforcement is opt-out (`TRADERAIG_AUTH=0`) for an
    isolated host. One exemption keeps the default from becoming a deadlock: the
    *bootstrap* window, where enforcement is on but no identity exists yet, so
    there is no principal to check against -- the first user is created and the
    gate becomes real from the next caller. When enforcement is on, the policy
    is `auth.requires_session`: every request needs a session EXCEPT the named
    open paths — **reads included**.

    Reads used to be exempt, which meant `GET /users` returned the address book
    and `GET /account` returned the balance to a caller holding no credential at
    all, while the POST beside them demanded a password. A machine caller (the
    24/7 supervisor, the live smoke) may present `X-Service-Token` instead: for
    reads always, because a watchdog cannot watch what it may not read, and for
    mutations only on the machine rails — `auth.service_token_allowed` pins
    those paths, so a leaked machine credential cannot reach a human route. The
    console is a human tool and authenticates with a session (`tradraig login`),
    not the machine token.

    Read-gating is authentication of the reader, not isolation of the data, and
    `/system/health` says both things in the same response: `reads_gated: true`
    AND `model: single-tenant`. Slice I2 made canonical state owner-keyed, so an
    authenticated reader is no longer handed the operator's account and
    positions — but the ledger, the audit trail and the engine surfaces are
    still one shared store, which is why `data_isolated_per_user` stays False
    right beside `reads_gated: true`. Half a guarantee described as a whole one
    is how this roadmap got into trouble.
    """
    if auth.enforcement_enabled() and auth.requires_session(
            request.method, request.url.path):
        # Bootstrap exemption (28.19): enforcement is on, but with NO identity
        # yet there is no principal for a caller to be checked against -- the
        # same rule `_guard`/`_own`/`owner_scope` already apply. Without it a
        # fresh install could not create its first user over the API, and the
        # in-handler "first identity is free" check would be unreachable.
        #
        # It is deliberately NARROW: the exemption opens only the identity
        # bootstrap -- `POST /users`, the one action that establishes a
        # principal -- not every route. An empty-store box must not answer the
        # machine rails to a caller presenting a wrong credential; only the
        # create path is free, and it ends the instant a user exists.
        if (not identity.list_users()
                and request.method.upper() == "POST"
                and request.url.path.rstrip("/") == "/users"):
            _identify_caller(request)
            with _caller_bound(request):
                return await call_next(request)
        denial = _reject_without_session(request)
        if denial is not None:
            return denial
        with _caller_bound(request):
            return await call_next(request)
    _identify_caller(request)
    with _caller_bound(request):
        return await call_next(request)


# CORS is registered AFTER the session middleware on purpose.
# Starlette runs the LAST registered middleware outermost, so this
# order makes the stack timing -> CORS -> session gate -> routes:
# CORS wraps the session gate's rejection, and a 401/403 from
# `_reject_without_session` carries Access-Control-Allow-Origin for
# an allowed origin exactly like a 200 does. Registered before the
# session middleware (the pre-2026-12-22 order) CORS sat INSIDE the
# gate, the rejection left without CORS headers, and the browser hid
# the "session expired" body behind a CORS/network error. The timing
# middleware below is registered last and stays outermost, so
# preflights and rejections are still timed and logged. Do not move
# this block above `_enforce_session`.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8443",
        "http://localhost:8443",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "https://d3hjgigs1uzgvq.cloudfront.net",
        # CloudFront origin (distribution E7C3JUZ6AI9XD, created 2026-11-26).
        # The regex below also allows any *.cloudfront.net origin; this
        # explicit entry pins the exact origin. Without it the published
        # site cannot call this API from a browser at all (preflight
        # refuses with "Disallowed CORS origin"), so the restored Cognito
        # routes below would stay unreachable from the login panel.
    ],
    allow_origin_regex=(
        r"https://([A-Za-z0-9-]+\.)*cloudfront\.net"
        r"|http://(127\.0\.0\.1|localhost):\d+"
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


#: Slow-request threshold for the timing middleware (ms). Above this,
#: a request is logged as a warning so the next thread-pool stall
#: names its culprit instead of needing a log-archaeology pass
#: (2026-12-06: the backend's /market/data + /market/feeds timed out
#: 4x while the pool drained behind slow synchronous worker probes).
SLOW_REQUEST_MS = 2000.0


@app.middleware("http")
async def _log_request_timing(request: Request, call_next):
    """Log method, path, status and duration for every request.

    INFO for every request; WARNING above SLOW_REQUEST_MS. The
    middleware never reads the body and never changes the response;
    an exception from the handler is still timed, logged and
    re-raised. Registered last (after CORS and the session
    middleware), so it runs outermost and measures the full request
    including auth and preflight.
    """
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        duration_ms = (time.perf_counter() - started) * 1000.0
        log.warning("request %s %s raised after %.1f ms",
                    request.method, request.url.path, duration_ms)
        raise
    duration_ms = (time.perf_counter() - started) * 1000.0
    if duration_ms > SLOW_REQUEST_MS:
        log.warning("slow request %s %s -> %s %.1f ms",
                    request.method, request.url.path,
                    response.status_code, duration_ms)
    else:
        log.info("request %s %s -> %s %.1f ms",
                 request.method, request.url.path,
                 response.status_code, duration_ms)
    return response


@contextlib.contextmanager
def _caller_bound(request: Request):
    """Bind the authenticated caller for exactly the duration of one request.

    A `with` block rather than a bare assignment: the endpoint below reads the
    actor synchronously, and without an explicit reset a recycled worker context
    could carry one caller's identity into the next request -- a session
    attributed to the wrong user, which for a security control is worse than no
    control because it looks correct.
    """
    token = set_current_caller(
        getattr(request.state, "session", None) and request.state.session.user_id)
    try:
        yield
    finally:
        reset_current_caller(token)


def owner_scope() -> Optional[str]:
    """The one place a tenant is resolved (step 4, multi-tenant slice I1).

    The order is the contract, and each step is there for a different reason:

    1. `current_caller()` — a session proves WHICH tenant is asking. It wins
       because `IDENTITY_PRIMARY_EMAIL` only says which tenant the server
       expected; if the server's expectation outranked a presented session, a
       valid credential would act as the operator, which is the hole this
       resolver (and the `_acting_actor` it replaces) exists to close.
    2. `identity.principal_user_id()` — the default tenant. With enforcement off
       on a single-operator box nobody presents a session, so this is what keeps
       the 24/7 deployment byte-for-byte identical: the server-named principal.
    3. `None` — bootstrap. No principal and no session means there is no owner to
       compare against and nothing yet to protect, so every guard passes. That is
       a deliberate property, not a gap: a refusal that names a tenant nobody
       configured would be worse than no refusal.

    Every guard reaches this function — `_own`, `_guard` and the 70 actor reads
    all resolve through `_acting_actor()`, which is a thin delegation to this
    seam and is kept only because it is the name those call sites and two test
    suites already use. There must be exactly one place with this order; two
    places that agree today can diverge tomorrow without either being wrong.
    """
    return current_caller() or identity.principal_user_id()


def _tenant_filter() -> Optional[str]:
    """The owner filter for tenant-scoped reads (slice I3).

    `owner_scope()` names the tenant; a tenant-scoped read returns that
    tenant's rows and nothing else. The server-named principal is a tenant like
    any other here: rows that predate partitioning carry no owner and are the
    default tenant's history (`set_default_owner_provider`), so they are not
    lost - but a second tenant can never see them, nor the principal's rows.
    One place decides this; a second one that agrees today can diverge tomorrow
    without either being wrong.
    """
    return owner_scope()


def _acting_actor() -> Optional[str]:
    """Who is acting for this request — resolved by `owner_scope()`.

    Kept as the historical name so the 70 call sites (audit actor fields,
    `_guard_factory`, `_own`, `_guard`) and the two test suites that patch it
    keep working unchanged. It holds no resolution logic of its own on purpose:
    duplicating the order here would give the repo two authorities for the same
    question.

    Its docstring used to carry the resolution rationale; that now lives on
    `owner_scope()`, which is the function to read (or to patch when a test needs
    to move the tenant).
    """
    return owner_scope()


def _caller_state() -> CanonicalState:
    """The canonical state of the tenant this request resolves to (slice I2).

    Every route in this file that answers from `CanonicalState` answers through
    here: `owner_scope()` says WHO is asking, `state_for()` turns that into WHICH
    state replies, so there is one place where a request finds its data instead
    of a dozen sites each reaching for the module singleton.

    The engines deliberately do NOT come through here — they hold no request and
    belong to the box, which is why the default tenant resolves to that same
    singleton and a one-operator deployment reads exactly what it did before this
    slice existed.
    """
    return state_for(owner_scope())


# Slice I3: the ledger learns who owns a write and who owns the unowned past,
# from the same two seams the canonical state uses. Wiring lives here because
# only the API layer knows a request (and therefore a tenant) is in flight.
learning_experience.set_current_owner_provider(owner_scope)
learning_experience.set_default_owner_provider(
    lambda: identity.principal_user_id())


set_default_owner_provider(lambda: identity.principal_user_id())

# Slice I4: enforcement stops being purely an env-var decision. A second tenant
# is a fact only the identity store knows, so it is wired into the auth policy
# here; once it is true, `auth.enforcement_enabled()` requires a session for
# every non-reference route whether or not TRADERAIG_AUTH was set.
auth.set_multi_tenant_provider(lambda: len(identity.list_users()) > 1)


def _verify_presented_session(supplied: Optional[str]):
    """Verify a session token AND confirm the account still exists.

    Deleting a user has to actually revoke them. A token is only 12h of HMAC and
    a user id, so without this check `DELETE /users/{id}` would remove the record
    and leave a working credential pointing at nothing -- and the route would
    read as revocation while being only deletion. The session is refused rather
    than degraded, because "your account no longer exists" must not be
    recoverable by retrying.
    """
    session = auth.verify(supplied)
    user = identity.get_user(session.user_id)
    if user is None:
        raise AuthError("this account no longer exists", status_code=401)
    if getattr(user, "banned", False):
        raise AuthError("account_banned", status_code=403)
    return session


def _session_for_token(principal) -> Session:
    """Shape a verified developer token as a session for caller resolution.

    The token authenticates as its OWNER: this is what makes "operator RBAC
    through the existing identity/entitlement gate" literal -- `_acting_actor()`
    reads the owner out of the session, so `_guard`/`_own` enforce the owner's
    real entitlements and ownership. A token grants nothing the owner lacks.
    """
    return Session(
        user_id=principal.user_id,
        issued_at=principal.created_at,
        expires_at=principal.expires_at or 0.0,
        token_id=principal.token_id)


def _presented_token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return request.headers.get("x-service-token")


def _identify_caller(request: Request) -> None:
    """Evaluate a presented credential EVEN WHEN enforcement is off.

    Otherwise a real session is invisible while the door is unlocked:
    `/auth/session` would report "not authenticated" to someone holding a valid
    token, and the dashboard would be told a lie about its own state. Requiring a
    session and *recognising* one are different questions, and only the first is
    conditional.
    """
    supplied = _presented_token(request)
    if not supplied:
        boot_token = request.headers.get("x-mt5-boot-token")
        if boot_token:
            if (auth.check_mt5_boot_token(boot_token)
                    and auth.mt5_boot_token_allowed(
                        request.method, request.url.path)):
                request.state.auth_kind = "mt5_boot"
            else:
                request.state.auth_kind = "invalid"
        return
    if auth.check_service_token(supplied):
        request.state.auth_kind = "service"
        return
    if looks_like_api_token(supplied):
        try:
            principal = api_tokens.verify(supplied)
            _owner = identity.get_user(principal.user_id)
            if _owner is None:
                raise AuthError("this token's owner no longer exists")
            if getattr(_owner, "banned", False):
                raise AuthError("account_banned", status_code=403)
        except AuthError:
            request.state.auth_kind = "invalid"
            return
        request.state.session = _session_for_token(principal)
        request.state.auth_kind = "api_token"
        request.state.api_scopes = principal.scopes
        api_tokens.record_use(principal.token_id)
        return
    try:
        request.state.session = _verify_presented_session(supplied)
        request.state.auth_kind = "session"
    except AuthError:
        # Not fatal here: the caller is simply unidentified. If the route needs
        # a session, `_reject_without_session` has already refused the request.
        request.state.auth_kind = "invalid"


def _reject_without_session(request: Request):
    """Refuse a request that presents no credential the policy accepts.

    Reached for reads as well as writes once enforcement is on, so the branches
    below must stay correct for a GET: a service token is always enough to read,
    and a read-only developer token is enough to read. Both were previously
    written for mutations only.

    Returns None when the caller IS authenticated (the middleware then proceeds),
    or a JSONResponse to send instead. Split out from the middleware so the
    "must I have a session?" and "who is this?" decisions stay separable.
    """
    supplied = _presented_token(request)
    try:
        boot_token = request.headers.get("x-mt5-boot-token")
        if (not supplied and boot_token
                and auth.check_mt5_boot_token(boot_token)
                and auth.mt5_boot_token_allowed(
                    request.method, request.url.path)):
            request.state.auth_kind = "mt5_boot"
        elif (supplied and auth.check_service_token(supplied)
                and auth.service_token_allowed(request.method,
                                               request.url.path)):
            request.state.auth_kind = "service"
        elif supplied and looks_like_api_token(supplied):
            # A developer token authenticates a MUTATING request only if it is
            # NOT read-only: a `read`-scope token is a ceiling that forbids
            # writes outright, and a write scope is still gated by the owner's
            # entitlement in `_guard` below.
            #
            # On a read the ceiling is the whole point of the token rather than
            # a reason to refuse it — gating reads while rejecting every
            # read-only credential would make that scope useless, so `can_write`
            # is checked only for methods that write.
            principal = api_tokens.verify(supplied)
            _owner = identity.get_user(principal.user_id)
            if _owner is None:
                raise AuthError("this token's owner no longer exists")
            if getattr(_owner, "banned", False):
                raise AuthError("account_banned", status_code=403)
            writes = request.method.upper() not in ("GET", "HEAD", "OPTIONS")
            if writes and not principal.can_write:
                raise AuthError("this developer token is read-only",
                                status_code=403)
            request.state.session = _session_for_token(principal)
            request.state.auth_kind = "api_token"
            request.state.api_scopes = principal.scopes
            api_tokens.record_use(principal.token_id)
        else:
            # A valid service token OUTSIDE its scope is not a session: it is
            # refused here (401) exactly like no credential, so the machine
            # credential cannot reach human routes. `_identify_caller` still
            # recognises it for `/auth/session` and the `/auth/password`
            # recovery path, which are open and never reach this branch.
            request.state.session = _verify_presented_session(supplied)
            request.state.auth_kind = "session"
    except AuthError as exc:
        identity.record_audit(
            "api", "auth.denied", "Request", request.url.path,
            {"method": request.method, "reason": exc.detail})
        return JSONResponse(status_code=exc.status_code,
                            content={"detail": exc.detail,
                                     "enforcement": "TRADERAIG_AUTH=1"})
    return None


# ---------------------------------------------------------------------------
# Phase-1 operator panels (2026-12-26): counts/status only, operator claim
# ---------------------------------------------------------------------------
#
# Seven GET-only panels behind a Cognito `operator` claim verified
# server-side on EVERY request (signature, audience, issuer, expiry, claim
# -- governance.cognito_auth). Everyone else receives 404, never 403/401:
# public, registered, account owner, admin without the claim, a local
# session alone, the machine service token, and anyone flipping the
# client-side localStorage operator-mode toggle, which opens nothing here.
# Non-GET methods are 404 too, not 405. Payloads are closed-schema
# counts/status from operations.operator_panels (snapshot-count pattern;
# no trading-device connection), served no-store. There is deliberately
# no order/clearance/consent/parameter route in this prefix at all.

_OPERATOR_PANEL_ACCESS = {"served": 0, "refused_404": 0}
# Coded refusal reasons for server-side diagnosis only (2026-12-26): the
# response stays an indistinguishable 404, and neither the token nor any
# identity (sub/email/groups) is ever logged -- only the code and counts.
_OPERATOR_PANEL_REFUSAL_REASONS = frozenset(
    {"no_token", "verify_failed", "no_claim", "not_found"})


def _operator_panel_denied(reason: str = "not_found") -> JSONResponse:
    if reason not in _OPERATOR_PANEL_REFUSAL_REASONS:
        reason = "not_found"
    _OPERATOR_PANEL_ACCESS["refused_404"] += 1
    _OPERATOR_PANEL_ACCESS[reason] = _OPERATOR_PANEL_ACCESS.get(reason, 0) + 1
    log.info("operator panel refused 404 reason=%s (total %d, reason_total %d)",
             reason, _OPERATOR_PANEL_ACCESS["refused_404"],
             _OPERATOR_PANEL_ACCESS[reason])
    return JSONResponse(status_code=404, content={"detail": "not_found"},
                        headers={"Cache-Control": "no-store"})


@app.get("/operator/panels/{panel}")
def operator_panel(panel: str, request: Request):
    token = request.headers.get("x-cognito-id-token", "").strip()
    if not token:
        return _operator_panel_denied("no_token")
    try:
        identity_claim = cognito_auth.verify_id_token(token)
    except cognito_auth.CognitoAuthError:
        return _operator_panel_denied("verify_failed")
    if not identity_claim.operator_claim:
        return _operator_panel_denied("no_claim")
    payload = operator_panels.panel_payload(panel)
    if payload is None:
        return _operator_panel_denied()
    bad_key = operator_panels.validate_payload(panel, payload)
    if bad_key:
        # Structural last gate: a payload carrying a forbidden key is a
        # producer bug; fail the panel closed by name, never serve it.
        payload = {
            "panel": panel, "as_of": payload.get("as_of"),
            "source": payload.get("source"),
            "freshness": "unavailable",
            "stale_after_seconds": payload.get("stale_after_seconds"),
            "data": None,
            "unavailable_reason": f"payload_forbidden_key:{bad_key}",
        }
    _OPERATOR_PANEL_ACCESS["served"] += 1
    log.info("operator panel served panel=%s", panel)
    return JSONResponse(content=payload,
                        headers={"Cache-Control": "no-store"})


@app.post("/operator/panels/{panel}")
@app.put("/operator/panels/{panel}")
@app.patch("/operator/panels/{panel}")
@app.delete("/operator/panels/{panel}")
def operator_panel_non_get(panel: str):
    # Read-only structurally: a write method is indistinguishable from a
    # nonexistent path.
    return _operator_panel_denied()


# ---------------------------------------------------------------------------
# Site phase 2 «حساباتي والمراقبة» (2027-01-01): owner-only monitoring
# ---------------------------------------------------------------------------
#
# Owner-scoped monitoring accounts behind a Cognito ID token verified
# server-side on EVERY request (governance.cognito_auth); the owner is
# the token subject. Everyone else -- no token, bad token, non-owner,
# machine service token -- receives an indistinguishable 404, never
# 401/403. Registration is monitoring only: clearance [] and live
# consent not_granted are constants, the login is stored masked with a
# duplicate fingerprint only, and any secret is dropped unstored. There
# is deliberately no order/clearance/consent/Algo route in this prefix,
# and no browser-to-device/MT5 connection. Served no-store.

_SITE_PHASE2_STORE = None


def _site_phase2_store():
    global _SITE_PHASE2_STORE
    if _SITE_PHASE2_STORE is None:
        _SITE_PHASE2_STORE = site_phase2.DbPhase2Store()
    return _SITE_PHASE2_STORE


def _my_accounts_identity(request: Request):
    token = request.headers.get("x-cognito-id-token", "").strip()
    if not token:
        return None
    try:
        return cognito_auth.verify_id_token(token)
    except cognito_auth.CognitoAuthError:
        return None


def _my_accounts_response(status: int, payload: Dict) -> JSONResponse:
    return JSONResponse(status_code=status, content=payload,
                        headers={"Cache-Control": "no-store"})


@app.get("/my/accounts")
def my_accounts_list(request: Request):
    identity_claim = _my_accounts_identity(request)
    if identity_claim is None:
        return _my_accounts_response(404, {"detail": "not_found"})
    status, payload = _site_phase2_store().list_mine(identity_claim.sub)
    return _my_accounts_response(status, payload)


@app.post("/my/accounts")
def my_accounts_register(payload: Dict, request: Request):
    identity_claim = _my_accounts_identity(request)
    if identity_claim is None:
        return _my_accounts_response(404, {"detail": "not_found"})
    status, body = _site_phase2_store().register(
        identity_claim.sub,
        alias=str(payload.get("alias", "")),
        platform=str(payload.get("platform", "")),
        server=str(payload.get("server", "")),
        login=str(payload.get("login", "")),
        secret=payload.get("secret"))
    return _my_accounts_response(status, body)


@app.get("/my/accounts/operator-counts")
def my_accounts_operator_counts(request: Request):
    identity_claim = _my_accounts_identity(request)
    if identity_claim is None or not identity_claim.operator_claim:
        return _my_accounts_response(404, {"detail": "not_found"})
    status, payload = _site_phase2_store().operator_counts(is_operator=True)
    return _my_accounts_response(status, payload)


@app.get("/my/accounts/{account_ref}")
def my_accounts_get(account_ref: str, request: Request):
    identity_claim = _my_accounts_identity(request)
    if identity_claim is None:
        return _my_accounts_response(404, {"detail": "not_found"})
    status, payload = _site_phase2_store().get_mine(
        identity_claim.sub, account_ref)
    return _my_accounts_response(status, payload)


@app.delete("/my/accounts/{account_ref}")
def my_accounts_delete(account_ref: str, request: Request):
    identity_claim = _my_accounts_identity(request)
    if identity_claim is None:
        return _my_accounts_response(404, {"detail": "not_found"})
    status, payload = _site_phase2_store().delete_mine(
        identity_claim.sub, account_ref)
    return _my_accounts_response(status, payload)


# ---------------------------------------------------------------------------
# Site phases 3-5 (2027-01-01): reports / chart honesty / launch status
# ---------------------------------------------------------------------------
#
# GET-only, closed-schema, no-store. Phase 3 audience is resolved
# server-side from the Cognito token: no/invalid token = public layer
# only, valid token = registered, operator claim = operator. Operator
# items never leak downward. Phase 4/5 are public honesty surfaces
# with no account, price, order, clearance or consent data at all.
# Non-GET methods are an indistinguishable 404. No publish, prices,
# trading, clearance or consent is granted by any route here.

_SITE_REPORT_REGISTRY = site_phases345.ReportRegistry()


def _site_audience(request: Request) -> str:
    identity_claim = _my_accounts_identity(request)
    if identity_claim is None:
        return "public"
    return "operator" if identity_claim.operator_claim else "registered"


@app.get("/site/reports")
def site_reports(request: Request):
    status, payload = _SITE_REPORT_REGISTRY.list_for(_site_audience(request))
    return _my_accounts_response(status, payload)


@app.get("/site/chart-honesty")
def site_chart_honesty():
    return _my_accounts_response(
        200, site_phases345.chart_honesty_payload())


@app.get("/site/launch-status")
def site_launch_status():
    return _my_accounts_response(
        200, site_phases345.launch_status_payload())


@app.post("/site/reports")
@app.put("/site/reports")
@app.patch("/site/reports")
@app.delete("/site/reports")
@app.post("/site/chart-honesty")
@app.put("/site/chart-honesty")
@app.patch("/site/chart-honesty")
@app.delete("/site/chart-honesty")
@app.post("/site/launch-status")
@app.put("/site/launch-status")
@app.patch("/site/launch-status")
@app.delete("/site/launch-status")
def site_phases345_non_get():
    return _my_accounts_response(404, {"detail": "not_found"})


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@app.get("/health")
def health() -> Dict:
    return {
        "status": "ok",
        "version": APP_VERSION,
        "account": _caller_state().account.as_dict(),
    }


def _health_full_for(request: Request) -> bool:
    """Whether this caller may see the full /system/health report.

    Full report iff the caller presented a credential the middleware
    recognised (a session, the service token, a developer token, the MT5 boot
    token) or the request arrived on loopback (local ops scripts and the
    deploy-time curl). The peer address is the TCP peer (`request.client`),
    never X-Forwarded-For: a caller-controlled header must not be able to
    claim loopback. An anonymous caller from anywhere else gets liveness
    only (see system_health).
    """
    if getattr(request.state, "session", None) is not None:
        return True
    if getattr(request.state, "auth_kind", None) in (
            "service", "api_token", "mt5_boot"):
        return True
    client = getattr(request, "client", None)
    host = (getattr(client, "host", "") if client else "") or ""
    return host in ("127.0.0.1", "::1")

# Display names for the persistence backends /system/health can report.
# The key is SQLAlchemy's backend name, from the bound engine's URL --
# "postgresql" on the device, "sqlite" on the cloud -- never a
# deployment name, so no deployment has to be named here to be right.
_PERSISTENCE_LABELS = {"postgresql": "PostgreSQL", "sqlite": "SQLite"}


@app.get("/system/health")
def system_health(request: Request) -> Dict:
    """Aggregate system health across the UPDATE.md IIOS layers.

    Read-only; never imports dspy in-process and never raises. Each component
    is ``{status, ok, detail, mode}`` with status in
    Healthy/Degraded/Disconnected/Error, so the dashboard can render the
    §50 "System Health" screen. ``mode`` is "active" for a live component
    and "by-design-off" for a component that is absent BY DESIGN on this
    deployment (execution/ai/dspy on the cloud); the overall rollup counts
    only active-mode components, so a by-design absence never drags the
    badge to Degraded (cloud mirror, design §3.3).
    """
    import datetime as _dt
    from core.config import settings

    components: Dict[str, Dict] = {}

    def _comp(label: str, ok: bool, detail: str,
              status: Optional[str] = None,
              mode: str = "active") -> None:
        if status is None:
            status = ("Healthy" if ok else "Disconnected")
        components[label] = {"status": status, "ok": bool(ok),
                             "detail": detail, "mode": mode}

    _comp("api", True, f"{settings.api.host}:{settings.api.port} (v1.0.0)")

    try:
        from persistence.db import (
            persistence_backend_name, persistence_enabled)
        pers = persistence_enabled()
        backend = persistence_backend_name()
    except Exception:
        pers = False
        backend = "sqlite"
    # The label names the store that is actually live on THIS deployment:
    # PostgreSQL on the device, SQLite on the cloud. The signal is the
    # bound engine's URL backend, not a hardcoded string (the old label
    # said SQLite everywhere, which was false on the device after the
    # 2026-12-01 PostgreSQL cutover).
    _comp("database", pers,
          f"{_PERSISTENCE_LABELS.get(backend, backend)} persistence active"
          if pers else "memory-only (persistence layer off)")

    # Market data reports the *real* feed state read from the canonical plane:
    # which sources are registered, which windows/quotes are fresh, and how old
    # they are. It used to report "N observations in the strategy-labs corpus",
    # which was a research artifact presented as a live feed.
    try:
        from core.market_plane import market_plane
        _snap = market_plane.snapshot(include_account_scopes=True)
        _summary = _snap["summary"]
        # `_snap["sources"]` = the sources that actually published these
        # values. `_snap["feeds"]` is the pull registry and can contain an
        # engine that never published, so naming it here would attribute a
        # price to a source it did not come from.
        _published = ", ".join(_snap["sources"]) or "an unattributed publisher"
        if _summary["live"]:
            _md_ok, _md_status = True, "Healthy"
            _md_detail = (f"{_summary['quotes_fresh']} fresh quote(s), "
                          f"{_summary['windows_fresh']} fresh window(s) "
                          f"from {_published}")
        elif _summary["quotes_total"] or _summary["windows_total"]:
            _md_ok, _md_status = False, "Degraded"
            _md_detail = ("feeds registered but nothing fresh: "
                          f"{_summary['quotes_total']} quote(s), "
                          f"{_summary['windows_total']} window(s), "
                          f"published_by={_published}")
        else:
            _md_ok, _md_status = False, "Disconnected"
            _md_detail = "no market feed has published to the canonical plane"
    except Exception as _exc:  # noqa: BLE001
        _md_ok, _md_status = False, "Error"
        _md_detail = f"market plane unreadable: {_exc}"
    _comp("market_data", _md_ok, _md_detail, _md_status)

    try:
        from ai.dspy.runtime import disabled_reason, dspy_version
        reason = disabled_reason()
        enabled = not reason
        _comp("ai", enabled,
              (f"dspy {dspy_version()} (enabled)" if enabled
               else f"by design: dspy gated off ({reason})"),
              "Healthy" if enabled else "Degraded",
              mode="active" if enabled else "by-design-off")
    except Exception as exc:
        _comp("ai", False, f"probe failed: {exc}")

    try:
        from ai.dspy.registry.programs import ProgramRegistry
        reg = ProgramRegistry().as_dict()
        count = int(reg.get("count", 0))
        _comp("dspy", count > 0,
              (f"registry candidates: {count}" if count
               else "by design: no DSPy programs on the cloud "
                    "(registry candidates: 0)"),
              "Healthy" if count else "Degraded",
              mode="active" if count else "by-design-off")
    except Exception as exc:
        _comp("dspy", False, f"registry probe failed: {exc}")

    _comp("governance", True, "single Governance OS authority (in-process)")
    _comp("risk", True, "Risk governor armed")

    live = False
    try:
        from execution.mt5_adapter import mt5_adapter
        live = bool(getattr(mt5_adapter, "available", False))
        _comp("execution", live,
              (f"MT5 venue available={live} (paper/backtest otherwise)"
               if live else
               "by design: execution lives on the device "
               "(MT5 venue available=False; paper/backtest otherwise)"),
              "Healthy" if live else "Disconnected",
              mode="active" if live else "by-design-off")
    except Exception as exc:
        _comp("execution", False, f"probe failed: {exc}")

    # Reconciliation reports the *real* ledger the engine recorded when a loop
    # verified canonical positions against the venue. It no longer hands back a
    # fixed "Healthy" with a detail that contradicts the venue state: with no
    # live venue there is nothing to reconcile (Healthy), but a venue attached
    # with no pass recorded, or a recorded divergence, is genuinely Degraded.
    try:
        from core.pipeline import recon_engine
        _recon = recon_engine.summary(recent=1)
        if not live:
            _comp("reconciliation", True,
                  "idle: no live venue attached, nothing to reconcile",
                  "Healthy")
        elif _recon["attempted"] == 0:
            _comp("reconciliation", False,
                  "venue attached but no reconciliation pass recorded yet",
                  "Degraded")
        elif _recon["last_ok"]:
            _comp("reconciliation", True,
                  f"last pass matched ({_recon['attempted']} pass(es))",
                  "Healthy")
        else:
            _comp("reconciliation", False,
                  f"{_recon['mismatch_count']} divergence(s) recorded over "
                  f"{_recon['attempted']} pass(es)",
                  "Degraded")
    except Exception as exc:
        _comp("reconciliation", False, f"probe failed: {exc}")

    try:
        from learning.experience import ledger
        n = len(ledger.all())
        _comp("learning", True, f"experience ledger ready ({n} experiences)")
    except Exception as exc:
        _comp("learning", False, f"probe failed: {exc}")

    _comp("storage", True, "registry JSON + strategy-lab data on local disk")

    # The rollup counts only active-mode components: a by-design-off
    # component is a fact about the deployment shape, not a failure, and
    # must not drag the overall badge to Degraded. Its mode is reported
    # so the site can render "by design" instead of a red badge.
    statuses = [c["status"] for c in components.values()
                if c.get("mode", "active") == "active"]
    overall = ("Healthy" if all(s == "Healthy" for s in statuses)
               else "Degraded" if any(s in ("Degraded",) for s in statuses)
               else "Degraded" if any(s in ("Disconnected", "Error")
                                      for s in statuses) else "Healthy")
    full = {
        "ok": overall == "Healthy",
        "overall": overall,
        "generated_at": _dt.datetime.now(
            _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "components": components,
        "governance": "single authority; research -> candidate -> validation "
                      "-> governance -> promotion (never learning -> production)",
        "tenancy": _tenancy_report(),
        "auth": auth.status(),
        "mirror": _mirror_health_line(),
        "mt5_history_sync": _mt5_history_sync_status(),
    }
    if _health_full_for(request):
        return full
    # Anonymous caller (no valid credential, not loopback): liveness
    # plus one boolean. The full report names the auth/tenancy model,
    # the service-token rails and LIVE venue state (MT5 availability,
    # reconciliation passes, history sync, experience counts), and the
    # unauthenticated callers of this box only need to know it is up
    # and whether the session gate is on -- so they get {ok, overall,
    # generated_at} plus auth: {enforcement_enabled} and nothing else.
    # Authenticated callers (session, service token, developer token)
    # and loopback keep the full report; the gate is the credential,
    # not the path. One boolean names no principal, no tenancy model,
    # no venue state and no token rails, so it cannot leak who or what
    # is behind the gate -- it only lets the login page say whether
    # the gate is on before anyone has a session.
    return {"ok": full["ok"], "overall": full["overall"],
            "generated_at": full["generated_at"],
            "auth": {"enforcement_enabled": full["auth"]["enforcement_enabled"]}}


def _mt5_history_sync_status() -> Dict[str, Any]:
    try:
        from operations.mt5_history_sync import mt5_history_sync

        return mt5_history_sync.status()
    except Exception as exc:  # noqa: BLE001
        return {"enabled": False, "state": "error", "last_error": type(exc).__name__}


def _mirror_health_line() -> Dict[str, Any]:
    """Newest device snapshot the cloud has received (cloud mirror §3.3).

    Never raises: a missing table, an empty store or a read error all
    degrade to "missing" with null timestamps. The mirror line reads
    the live-state snapshots table -- the newest device push of any
    stream -- because the mirror is the device's publication channel.
    """
    line = {"last_device_snapshot_at": None, "age_seconds": None,
            "state": "missing"}
    try:
        from operations.live_state import SNAPSHOT_MAX_AGE_SECONDS
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import LiveStateRepository
        if not persistence_enabled():
            return line
        session = make_live_session()
        try:
            latest = LiveStateRepository(session).latest_received_at()
        finally:
            session.close()
        if latest is None:
            return line
        age = max(0.0, time.time() - float(latest))
        line = {"last_device_snapshot_at": float(latest),
                "age_seconds": round(age, 1),
                "state": ("fresh" if age <= SNAPSHOT_MAX_AGE_SECONDS
                          else "stale")}
    except Exception:  # noqa: BLE001
        pass
    return line


@app.get("/system/routes")
def system_routes() -> Dict:
    """Route catalogue and contract docs, generated from the registered app.

    The Developer Hub documents what the server actually mounts, never what a
    hand-written list claims: every entry is derived from ``app.openapi()``,
    which FastAPI builds from the route registrations themselves, so the
    catalogue cannot drift from the API it describes (Unified Interface
    System, section 8; PROJECT_MAP M11.3). Read-only, like ``/system/health``.
    """
    import datetime as _dt

    spec = app.openapi()
    method_names = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")

    def _type_of(schema: Any) -> Optional[str]:
        """Compact contract name: a $ref collapses to its bare schema name."""
        if not isinstance(schema, dict):
            return None
        ref = schema.get("$ref")
        if isinstance(ref, str) and "/" in ref:
            return ref.rsplit("/", 1)[-1]
        if schema.get("type") == "array":
            inner = _type_of(schema.get("items", {}))
            return f"{inner}[]" if inner else "array"
        return schema.get("type")

    routes: List[Dict] = []
    by_method: Dict[str, int] = {}
    tags_seen: List[str] = []

    for path, item in spec.get("paths", {}).items():
        shared = list(item.get("parameters") or [])
        for method, op in item.items():
            if method.upper() not in method_names or not isinstance(op, dict):
                continue
            parameters = []
            for p in shared + list(op.get("parameters") or []):
                if not isinstance(p, dict) or not p.get("name"):
                    continue
                parameters.append({
                    "name": p.get("name", ""),
                    "location": p.get("in", ""),
                    "required": bool(p.get("required", False)),
                    "type": _type_of(p.get("schema")),
                })
            request_body = None
            rb = op.get("requestBody")
            if isinstance(rb, dict):
                content = rb.get("content") or {}
                ctype = next(iter(content), None)
                if ctype:
                    request_body = {
                        "content_type": ctype,
                        "required": bool(rb.get("required", False)),
                        "type": _type_of((content.get(ctype) or {}).get("schema")),
                    }
            responses: Dict[str, Dict] = {}
            for code, resp in (op.get("responses") or {}).items():
                if not isinstance(resp, dict):
                    continue
                content = resp.get("content") or {}
                ctype = next(iter(content), None)
                responses[str(code)] = {
                    "description": resp.get("description", ""),
                    "type": _type_of((content.get(ctype) or {}).get("schema"))
                    if ctype else None,
                }
            op_tags = [str(x) for x in (op.get("tags") or [])]
            for tag in op_tags:
                if tag not in tags_seen:
                    tags_seen.append(tag)
            by_method[method.upper()] = by_method.get(method.upper(), 0) + 1
            routes.append({
                "path": path,
                "method": method.upper(),
                "operation_id": op.get("operationId"),
                "summary": op.get("summary"),
                "description": op.get("description"),
                "tags": op_tags,
                "parameters": parameters,
                "request_body": request_body,
                "responses": responses,
            })

    info = spec.get("info") or {}
    return {
        "ok": True,
        "generated_at": _dt.datetime.now(
            _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "title": info.get("title", ""),
        "api_version": info.get("version", ""),
        "counts": {
            "operations": len(routes),
            "paths": len(spec.get("paths") or {}),
            "methods": by_method,
        },
        "tags": tags_seen,
        "routes": routes,
    }


def _tenancy_report() -> Dict:
    """State the deployment's tenancy boundary out loud (28.4 Dashboard Honesty).

    A control plane that serves a single operator's account, positions, ledger
    and audit trail has no business implying it is multi-user. Reporting the
    model explicitly means an operator (or a reviewer) can tell which
    guarantees are actually in force, instead of inferring them from a plan
    document.

    `authenticated` used to be a hardcoded `False`, which was honest at the time
    and would have become a lie the moment a session layer landed. It then read
    `enforcement`, which put a different lie in its place: this endpoint is an
    OPEN path, so it is exactly the response an anonymous caller receives — and
    telling that caller "authenticated: true" because the gate is switched on is
    the fabricated door this project removed once already. Whether the gate is on
    and whether THIS caller proved who they are are two different questions.

    It now reports the live truth: `enforcement_enabled` says whether the gate is
    on, `authenticated` says whether the caller presenting this request actually
    presented a credential, and `acting_principal` says who the server would fall
    back to. Being able to see "on, and this caller is not authenticated" in one
    place is the whole point.
    """
    principal = identity.principal_user_id()
    enforcement = auth.enforcement_enabled()
    # Slice I4: the model is no longer a constant. Once a second user exists,
    # enforcement turns itself on (auth.enforcement_enabled() consults the
    # provider wired below), so `reads_gated` flips with it and `model` must
    # stop claiming single-tenant in the same response.
    multi_tenant = len(identity.list_users()) > 1
    return {
        "model": "multi-tenant" if multi_tenant else "single-tenant",
        "multi_tenant": multi_tenant,
        "authenticated": bool(current_caller()),
        "auth_enforcement": (
            ("read gating is ON because more than one tenant exists, even "
             "though TRADERAIG_AUTH is not set") if multi_tenant else
            ("enforcement is ON (the default; TRADERAIG_AUTH is unset or "
             "truthy) — every request (reads included) requires a session")
            if enforcement else
            "TRADERAIG_AUTH=0 — NOT enforced; any caller that can reach this "
            "port acts as the acting principal"),
        # Reported honestly in both directions: reads require a credential, and
        # canonical state is owner-keyed by slice I2 -- but the ledger (and the
        # portfolio/history views derived from it) is still ONE store until
        # slice I3 partitions persistence, so this stays false rather than
        # describing half a guarantee as a whole one.
        "reads_gated": enforcement,
        "data_isolated_per_user": False,
        "acting_principal": principal,
        "principal_source": ("IDENTITY_PRIMARY_EMAIL" if os.environ.get(
            "IDENTITY_PRIMARY_EMAIL", "").strip() else "first-created user"),
        "canonical_state": (
            "owner-keyed via core.state.state_for(owner_id): the default tenant "
            "(and bootstrap) resolves to the process singleton every engine "
            "writes to, any other tenant gets its own instance, and every route "
            "that answers from canonical state answers from the caller it "
            "resolved. Slice I3 also partitioned the experience ledger and the "
            "account registry and the `risk_vetoes` table by owner_user_id, so "
            "those reads return only the caller's rows; the engine surfaces "
            "are still process-wide, which is why "
            "data_isolated_per_user stays False"),
        "ownership_enforced_on": [
            "GET /users/{user_id}",
            "POST /users/{user_id}/subscription/activate",
            "GET /users/{user_id}/can/{entitlement}",
            "GET|PUT /users/{user_id}/risk-policy",
            "GET /payments/wallet/{user_id}",
            "POST /payments/charge (user_id in body)",
            "POST /payments/refund (owner resolved from charge_id)",
            "GET /accounts (filtered to the acting principal's own rows)",
            "GET /accounts/{account_id} (403 unless the acting principal owns it)",
            "GET /accounts/{account_id}/bindings (403 unless the acting "
            "principal owns it)",
            "PUT|DELETE /accounts/{account_id}/bindings/{strategy_id} (403 "
            "unless the acting principal owns it)",
            "GET|POST /accounts/{account_id}/decision-desk[/start|stop] and "
            "GET /accounts/{account_id}/positions|opportunities (403 unless "
            "the acting principal owns it)",
            "POST /accounts/{account_id}/opportunities/{opportunity_id}/"
            "approve|reject (403 unless the acting principal owns it)",
            "POST /accounts (CEX only; MT5 refused 410 — the unified entry "
            "POST /accounts/mt5/register is the sole MT5 path; owner resolved "
            "from the acting tenant, never the request body)",
            "POST /accounts/onboarding/approve (CEX only; MT5 refused 410 — "
            "onboarding approval creates no MT5 account)",
            "GET|PUT /accounts/{account_id}/credentials (403 unless the acting "
            "principal owns it)",
            "DELETE /accounts/{account_id} (403 unless the acting principal "
            "owns it)",
            "GET|POST /accounts/{account_id}/runtime[/start|stop] (403 unless "
            "the acting principal owns it)",
            "GET /referrals/{referral_id} (sponsor of the code, or the owner "
            "of its attributed account)",
            "GET /users/{user_id}/referrals (403 unless it is the acting "
            "principal's own code list)",
            "POST /referrals/{referral_id}/attribute (own_record_access on the "
            "account being attributed)",
            "POST /referrals/{referral_id}/verify|decline (the code's sponsor)",
            "POST /referral-events + POST /referral-events/{id}/attribute "
            "(own_record_access on the account being attributed)",
            "GET /referral-events/{id} (the code's sponsor, or the referred "
            "user)",
            "POST /evidence/intake + POST /evidence/{id}/classify + "
            "POST /evidence/{id}/trust + GET /evidence + GET /evidence/{id} + "
            "GET /research/trust (every evidence route needs an acting "
            "principal)",
            "POST /research/market-data/intake + "
            "POST /research/market-data/capture (registered FX/Crypto market "
            "evidence writes also require an acting principal)",
            "POST /research/equities/okx/daily-capture (active registered "
            "tokenized-equity source and an acting principal required)",
            "POST /webhooks/macro + POST /webhooks/sentiment (delivery seams "
            "for external feeds; they need an acting principal too, row 747) "
            "+ POST /webhooks/ssrn + POST /webhooks/news (the SSRN/News "
            "seams, row 750)",
            "POST /research/packages + GET /research/packages + "
            "GET /research/packages/{id} + GET /research/knowledge + "
            "GET /research/growth (the Research Knowledge Factory needs an "
            "acting principal too, row 748)",
            "POST /research/sources + GET /research/sources + "
            "GET /research/sources/{id} + POST /research/sources/{id}/sync + "
            "POST /research/queue + "
            "POST /research/queue/from-market-evidence/{evidence_id} + "
            "POST /research/queue/from-rea-observation/{job_id}/"
            "{observation_id} + "
            "GET /research/queue + "
            "GET /research/queue/{id} + its start/complete/supersede "
            "transitions + GET /research/queue/summary (the RMI source ledger "
            "and the scored research queue need an acting principal too, "
            "row 749)",
            "POST /research/missions + GET /research/missions + "
            "GET /research/missions/{id} + its start/deliver/fail "
            "transitions + GET /research/missions/summary + "
            "GET /research/intelligence (the Paperclip/CrewAI mission loop "
            "and the Ollama router report need an acting principal too, "
            "row 752)",
            "GET + POST /localization/users/{user_id}/locale (403 unless it is "
            "the acting principal's own interface-locale preference; a locale "
            "is a preference, never a permission)",
            "GET /audit (the deployment principal sees the full trail; any "
            "other tenant sees only rows it acted on or rows about its own "
            "accounts)",
            "GET /challenge/status, GET /challenge/headroom, "
            "GET /challenge/programs, GET /challenge/window (403 unless the "
            "caller owns the connected account; an unconnected read carries "
            "no tenant data)",
            "GET /challenge/accounts/{account_id}/baseline and POST "
            "/challenge/accounts/{account_id}/baseline, "
            "POST /challenge/accounts/{account_id}/baseline/withdraw, "
            "POST /challenge/accounts/{account_id}/state, "
            "POST /challenge/accounts/{account_id}/recover, "
            "POST /accounts/{account_id}/challenge-baseline (403 unless the "
            "acting principal owns the account)",
            "POST /challenge/programs/bind (closed 410; binding is written "
            "by the unified entry or governed in Competition Management)",
            "GET /risk/vetoes (reads the caller's own state; the table is "
            "partitioned by owner_user_id)",
        ],
        # Tripwire, kept even though it is empty: any future
        # account-scoped surface that cannot resolve an owner must be named
        # here, not left undocumented. (Phase 4: the challenge
        # status/headroom/programs/window routes, the baseline/state/recover
        # routes and program bind all resolve an owner now; see
        # ownership_enforced_on.)
        "account_scoped_surfaces_not_owner_checked": [],
        "guard_account_called_by_any_route": False,
        "still_open_by_design": [
            "POST /payments/webhook — provider-signed; a public endpoint by "
            "design, and the only one that must stay reachable without a session",
        ],
        "account_onboarding": (
            "POST /accounts/onboarding/discover + POST /accounts/onboarding/scan "
            "(MT5: device-operator discovery only, closed where the identity "
            "probe is off; CEX: read-only verification and classification) + "
            "POST /accounts/onboarding/approve (creates a CEX account row; "
            "MT5 refused 410 — the unified entry is the sole MT5 path) + "
            "GET /accounts/onboarding/policy + GET /accounts/onboarding/servers "
            "(non-secret provider/server memory) + GET /accounts/onboarding/scans. "
            "Adding an account is not arming it: approval writes no vault "
            "secret, starts no engine, and every payload carries "
            "is_authorisation: False with the Risk Governor named as the only "
            "trade authority"
        ),
        "external_provider_registry": (
            "GET /providers + GET /providers/{provider_id} — read-only catalog "
            "of external providers (ForTraders et al.); NOT ownership-scoped: a "
            "provider is not a user record, so the whole catalog is a public "
            "read, and every entry carries is_authorisation: False (row 742)"
        ),
        "referral_attribution": (
            "POST /referrals (issue a code against a REGISTERED provider "
            "programme; the sponsor is the acting principal) + "
            "GET /referrals/{id} + GET /users/{uid}/referrals (ownership-scoped "
            "reads) + POST /referrals/{id}/attribute (only the recorded owner "
            "of the account) + POST /referrals/{id}/verify|decline (only the "
            "code's sponsor). Attribution answers WHERE an account came from — "
            "it never grants or reads a trade permission: every referral payload "
            "carries is_authorisation: False (row 744)"
        ),
        "referral_rewards": (
            "POST /referral-events (intake an external registration under an "
            "issued, PENDING code; (provider_id, external_registration_id) is "
            "unique so a re-sent registration cannot double-reward) + "
            "POST /referral-events/{id}/attribute (binds the event to the "
            "account whose recorded owner used the code; own_record_access) + "
            "GET /referral-events/{id} (scoped to the code's sponsor or the "
            "referred user) + POST /referrals/{id}/verify grants the reward "
            "product (snapshotted at intake) through products.grant with "
            "actor=referral_rewards and price_usd=0.0 -- the promotion path, "
            "distinct from payments.charge_product. An event and a reward are "
            "commercial facts: none of them grants or reads a trade permission, "
             "and every payload carries is_authorisation: False (row 745)"
        ),
        "partner_webhooks": (
            "POST /webhooks/{provider_id}/referral (the signed intake seam of "
            "the T2 loop: a partner proves itself with an HMAC over the raw body "
            "+ a timestamp against the secret at "
            "webhook.<provider_id>.signing_secret in the vault -- no session, "
            "open path; a bad/stale signature or an unconfigured provider is "
            "401, an unknown code is 400, a re-sent registration is a truthful "
            "200 duplicate). Every delivery -- accepted, duplicate or refused -- "
            "is recorded in provider_webhook_deliveries; GET /webhooks is the "
            "read-only policy and GET /webhooks/deliveries (gated) is the "
            "operator's log. Intake only: it never verifies a purchase and never "
            "grants an entitlement; every payload carries is_authorisation: "
            "False (rows 741/742/745)"
        ),
        "localization": (
            "GET /localization/locales + GET /localization/regions + "
            "GET /localization/policy + GET /localization/coverage (S12 "
            "globalization: the declared locale catalog -- English source, "
            "Arabic required RTL mirror -- and the declared region catalog "
            "reconciled against the real venue registry by coverage(), "
            "surfacing drift instead of assuming the catalog is fine) + "
            "GET /localization/preferences (the durable per-user interface "
            "preferences) + GET + POST /localization/users/{user_id}/locale "
            "(ownership-scoped: 403 unless it is the acting principal's own "
            "preference). A resolved locale is a preference, never a "
            "permission; every payload carries is_authorisation: False "
            "(row 639 declarations)"
        ),
        "evidence_plane": (
            "POST /evidence/intake (normalized external text/events; n8n and "
            "other channels POST here and NEVER write the "
            "database; source_kind is validated, and the same inbound matter "
            "with the same digest returns the stored row with is_new=False) + "
            "POST /evidence/{id}/classify (structured reading; absent fields "
            "are left absent, never zeroed) + POST /evidence/{id}/trust "
            "(0..9 ladder, monotonic UP only) + GET /evidence (filters) + "
            "GET /evidence/{id} + GET /research/trust (per-source and "
            "per-level surface). Evidence is institutional knowledge: nothing "
            "on this surface grants or reads a trade permission, every payload "
            "carries is_authorisation: False, and the working authority of the "
            "ladder by itself is none -- research -> candidate -> validation -> "
            "governance -> production still governs any use (row 746); "
            "POST /webhooks/macro + POST /webhooks/sentiment + "
            "POST /webhooks/ssrn + POST /webhooks/news (raw-shaped "
            "delivery seams, rows 747+750: the URL fixes the source family, "
            "so a sentiment snapshot cannot be mislabelled as a macro print, "
            "and a news story cannot be delivered as an SSRN paper; every "
            "delivery returns a receipt of accepted/duplicates/rejected with "
            "is_authorisation: False) + "
            "POST /research/market-data/intake + "
            "POST /research/market-data/capture (registered FX/Crypto bars; "
            "active source and declared symbol coverage; capture reads only "
            "the MarketPlane cache with allow_pull=False and stores "
            "source/version/freshness alongside bounded OHLC in this same "
            "Evidence Plane; no MarketPlane write or trade authority) + "
            "POST /research/equities/okx/daily-capture (active registered "
            "tokenized-equity source, confirmed UTC-D1 bars and structural "
            "fingerprint stored in the same Evidence Plane; no M1, MarketPlane, "
            "or execution path)"
        ),
        "research_knowledge_factory": (
            "POST /research/packages (a Research Package that Paperclip/"
            "CrewAI delivers back into the canonical core (MASTER_ARCHITECTURE "
            "s9); lineage is fail-closed -- every cited evidence_id must "
            "already exist in the plane, else 400 invalid_package, so no "
            "knowledge entry is fabricated from thin air) + GET "
            "/research/packages (status/evidence filters) + "
            "GET /research/packages/{id} (distinct 404) + "
            "GET /research/knowledge (per-status + citation coverage) + "
            "GET /research/growth (the Evidence-Backed Growth compliance "
            "surface: per source, evidence_count + package_count + "
            "content_ready, and NO papering over a family that has no "
            "evidence or no package). Nothing on this surface grants or reads "
            "a trade permission: every payload carries is_authorisation: "
            "False, and a package never promotes -- the Strategy Lab promotion "
"ladder (s27.3) is the only road to production (row 748)"
        ),
        "research_sources": (
            "POST /research/sources (a registered RMI source enters a "
            "durable ledger with a canonical slug, a supported source "
            "category (including FX/Crypto) and a plane family; unknown "
            "type/kind/status/cost, "
            "malformed slug and duplicate id are 400, so no agent invents a "
            "source on the fly) + GET /research/sources (filters) + "
            "GET /research/sources/{id} (distinct 404) + "
            "POST /research/sources/{id}/sync (an ingestion run reported "
            "in). The ledger is reference data -- nothing here grants or "
            "reads a trade permission: every payload carries "
            "is_authorisation: False (row 749)"
        ),
        "research_queue": (
            "POST /research/queue (a list enqueues a burst with per-candidate "
            "receipts -- one bad candidate is refused with its reason and "
            "never kills the rest; a dict enqueues one scored problem; "
            "POST /research/queue/from-market-evidence/{evidence_id} creates "
            "one operator-scored item from stored market bars, deriving "
            "market type, symbol and timeframe from the evidence; "
            "POST /research/queue/from-rea-observation/{job_id}/"
            "{observation_id} admits a completed, trust-0 REA finding only "
            "after the latest human review requests external research, with "
            "an operator-authored question and six explicit score dimensions; "
            "dimensions are validated 0..1, cited evidence must exist, and "
            "priority_score + priority_label come from "
            "research.queue.priority.ResearchPriorityScorer so the lab works "
            "the ledger top-down instead of picking at random) + "
            "GET /research/queue (scored desc) + GET /research/queue/{id} + "
            "GET /research/queue/summary (per-status counts, average queued "
            "priority, next-up) + POST /research/queue/{id}/"
            "start|complete|supersede (the queued->active->completed / "
            "queued->superseded lifecycle, terminal rows stay as "
            "provenance). Nothing here grants or reads a trade permission: "
            "every payload carries is_authorisation: False (row 749)"
        ),
        "research_missions": (
            "POST /research/missions (Paperclip issues a Research Mission "
            "against a queue problem the ledger already holds, with the "
            "canonical four-role CrewAI crew -- researcher / quant / data "
            "analyst / reviewer -- composed deterministically; an unknown "
            "queue item is 404, an empty brief, a terminal problem or an "
            "already-open mission on the item is 400) + "
            "GET /research/missions?status + GET /research/missions/{id} "
            "(distinct 404) + GET /research/missions/summary + "
            "POST /research/missions/{id}/start|deliver|fail (the "
            "assigned -> running -> delivered | failed lifecycle; deliver "
            "records the Research Package FIRST through the fail-closed "
            "knowledge factory and only then stamps the mission delivered "
            "and completes the queue item) + GET /research/intelligence "
            "(the Ollama intelligence router report: which tier would run "
            "each task class from the configured model and the local "
            "catalogue, probed best-effort -- never a model call, never an "
            "invented model name). Nothing here grants or reads a trade "
            "permission: every payload carries is_authorisation: False "
            "(row 752)"
        ),
        "note": ("Multi-tenancy is built in slices. Canonical state is "
                 "owner-keyed (I2), the experience ledger and the account "
                 "registry are partitioned by owner_user_id (I3), and the "
                 "enforcement policy turns itself on once a second user exists "
                 "(I4): a tenant-scoped route then requires a session even if "
                 "TRADERAIG_AUTH was never set, while global reference reads "
                 "(/providers, /market) stay open. The source-fact honesty "
                 "guards over the whole thing (I5) are in place: a route that "
                 "reads a caller-supplied owner without the seam, or a report "
                 "that overclaims isolation, fails the suite. What is still "
                 "open is named rather than hidden: `data_isolated_per_user` "
                 "stays False because the engine surfaces are process-wide -- the "
                 "`risk_vetoes` table is owner-partitioned now, but the live engine "
                 "and its terminal surfaces answer for the whole process -- and "
                 "`still_open_by_design` "
                 "names the one endpoint that must stay reachable without a "
                 "session. With a single user this remains a single-operator "
                 "box — do not expose :8000 beyond localhost."),
    }


# ---------------------------------------------------------------------------
# Developer verification
# ---------------------------------------------------------------------------


@app.get("/system/verification")
def system_verification() -> Dict:
    """The last *measured* gate run, for the Developer Hub (spec section 8).

    Developer Home shows Build PASS + the measured test count **from the live
    run, never a hard-coded number**. That run happens in
    ``scripts/verify_all.ps1``; this route only reads the artifact it wrote
    (``operations.verification.latest``). No run recorded => ``present: False``
    and the surface shows an absent state, because a green the server never
    measured is the exact lie section 8 forbids. Read-only, like
    ``/system/health`` and ``/system/routes``.
    """
    from operations.verification import latest

    return latest()


@app.get("/system/launch-readiness")
def system_launch_readiness() -> Dict:
    """The evidence-only go-live gate (S12 capstone, controlled launch).

    Read-only, exactly like ``/system/health``: it reports whether the *real*
    configuration meets the hard preconditions for accepting live orders --
    auth enforced, a live venue rail armed, no half-armed live gate -- and it
    never enables anything (flipping a live gate stays an operator decision).
    ``ready`` is True only when every hard check passes; otherwise ``blocking``
    names the exact unmet preconditions. Secrets are never returned, only
    their presence.
    """
    from core.config import settings
    from governance.auth import auth
    from operations.launch import (
        assess, collect_mt5_runtime_checks, mt5_live_enabled,
    )

    registered = None
    try:
        from persistence.repositories_accounts import AccountRegistryRepository
        registered = len(AccountRegistryRepository().list_all())
    except Exception:  # noqa: BLE001
        registered = None

    mt5_live_allowed = mt5_live_enabled()
    runtime_checks = (collect_mt5_runtime_checks()
                      if mt5_live_allowed else None)
    result = assess(
        settings,
        enforcement=auth.enforcement_enabled(),
        registered_accounts=registered,
        mt5_live_allowed=mt5_live_allowed,
        mt5_runtime_checks=runtime_checks,
    )
    return {"present": True, **result}


# ---------------------------------------------------------------------------
# Public product surface (ENGINEERING MAST 28.1-28.4)
# ---------------------------------------------------------------------------


@app.get("/site")
def public_site() -> Dict:
    """The public product surface (28.2.A) -- the data contract of the website.

    Read-only and explicitly non-private: it carries product identity, how the
    system works, the AI/research description, the supported markets, aggregate
    strategy counts, the security posture, the declared pricing catalog, the FAQ
    and the real system status. It never returns account data, credentials,
    execution state or governance internals, and where a value cannot be sourced
    it reports an explicit empty state rather than a number (28.3/28.4). Places
    no order and grants no authority.
    """
    from operations.product_layer import product_surface

    return product_surface.public_site()


# ---------------------------------------------------------------------------
# Roadmap (live from PROJECT_MAP.md)
# ---------------------------------------------------------------------------


@app.get("/roadmap/status")
def roadmap_status() -> Dict:
    """The live roadmap, read from ``PROJECT_MAP.md`` (spec section 8 / UX-12).

    The Roadmap Explorer is "live from PROJECT_MAP": this route parses the map
    at request time into the milestone phases, the recent DECISION_LOG rows and
    the open work list (``operations.roadmap.build``). Every count is a sum over
    the rows the file actually carries -- nothing is hard-coded, so the surface
    can never drift from the map. A missing file returns ``present: False`` and
    the surface shows an absent state. Read-only.
    """
    from operations.roadmap import build

    return build()


# ---------------------------------------------------------------------------
# Account
# ---------------------------------------------------------------------------


@app.get("/account")
def get_account() -> Dict:
    return _caller_state().account.as_dict()


@app.get("/account/positions")
def get_positions() -> List[Dict]:
    return [p.as_dict() for p in _caller_state().open_positions()]


@app.get("/account/orders")
def get_orders() -> List[Dict]:
    return [o.as_dict() for o in _caller_state().orders.values()]


# ---------------------------------------------------------------------------
# Account registry (P1): WHO OWNS WHICH ACCOUNT
# ---------------------------------------------------------------------------
#
# These are the first routes in the file to consult account ownership. Every
# other `/account*` route above reads the canonical state of whoever
# `owner_scope()` resolved (slice I2); these read the registry, whose rows have
# `owner_user_id`, so returning one without checking would be handing a record to
# whoever asked.
#
# What they check is `own_record_access()` -- the acting principal must be the
# recorded owner -- and what they explicitly do NOT check is whether the caller
# is authenticated, because on this deployment (`TRADERAIG_AUTH` off) that is not
# knowable. Every response below therefore carries `caller_authenticated` and the
# unscoped list is filtered rather than returned: an endpoint that filtered
# nothing would be the one that publishes the whole registry.


@app.get("/accounts/isolation")
def accounts_isolation() -> Dict:
    """What isolation is actually in force here, as opposed to planned.

    Read before `/accounts` because the answer changes what the list means: with
    `auth_enforced: false` the list below is "the accounts this caller is acting
    as", not "the accounts this caller has proved it may see".
    """
    from accounts import isolation

    return {"ok": True, **isolation.isolation_report()}


@app.get("/accounts")
def list_accounts() -> Dict:
    """The accounts the acting principal owns.

    Filtered by `visible_accounts()` before serialisation. Returning the full
    registry and letting the caller filter would make this the one route where
    every other user's account is visible, which is the failure the whole
    registry exists to prevent.
    """
    from accounts import isolation
    from persistence.repositories_accounts import AccountRegistryRepository

    principal = _tenant_filter() or identity.principal_user_id()
    registry = AccountRegistryRepository()
    # Operator list visibility (TRADERAIG_OPERATOR_EMAILS, default empty):
    # an allowlisted operator with a proven session also sees other owners'
    # rows, annotated operator_read_only. This is list visibility only --
    # own_record_access and every single-account route stay owner-only, so
    # consent, worker, credential and trading authority do not move.
    owned, operator_view = isolation.list_visible_accounts(
        current_caller(), principal, registry.list_all(),
        identity_service=identity)
    # Step 5: the newest cloud->device link-sync row per account, so
    # a stored-unverified badge can say whether device verification
    # is pending, refused (named reason), or done. Best-effort: a
    # deployment without persistence simply carries no sync state.
    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import Mt5LinkSyncRequestRepository

        if persistence_enabled():
            session = make_live_session()
            try:
                sync_rows = Mt5LinkSyncRequestRepository(
                    session).latest_for_accounts(
                        [str(a.get("account_id") or "") for a in owned])
            finally:
                session.close()
            for account in owned:
                row = sync_rows.get(str(account.get("account_id") or ""))
                if row is not None:
                    account["link_sync"] = {
                        "status": row["status"],
                        "reason": row["reason"],
                        "attempts": row["attempts"],
                        "credential_erased": row["credential_erased"],
                        "requested_at": row["requested_at"],
                        "resolved_at": row["resolved_at"],
                    }
    except Exception:  # noqa: BLE001 - sync state never breaks the list
        pass
    return {"ok": True, "accounts": owned,
            "operator_view": operator_view,
            "owner_user_id": principal,
            "principal_resolved": bool(principal),
            "no_principal_note": (
                "" if principal else
                "no acting principal could be resolved, so this list is empty "
                "because nobody could be shown to own anything -- not because "
                "the registry is empty. Identity rehydrates at API startup, "
                "so an empty user map means no persisted user was restored."),
            "isolation": {"caller_authenticated": isolation.enforced(),
                          "checked": "account is owned by the acting principal",
                          "not_checked": "who the caller is"}}


@app.get("/accounts/{account_id}")
def get_account_record(account_id: str) -> Dict:
    """One account, if the acting principal owns it.

    403 rather than a lying 404 when the account exists but belongs to somebody
    else: on this deployment the caller is already acting with the operator's
    authority, so "this is not yours" is the useful answer and inventing a
    non-existent account to hide the difference would only mislead the operator
    into hunting an id that was never wrong.
    """
    from accounts import isolation

    # Slice I3: the owner is `owner_scope()` for this request, not the
    # server-selected principal -- a session for a second tenant must not read
    # the principal's account. Session-less it is still the principal.
    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        return JSONResponse(status_code=404,
                            content={"ok": False, "account_id": account_id,
                                     "reason": "unknown_account",
                                     "detail": "no such account in the registry"})
    if not access["allowed"]:
        return JSONResponse(status_code=403,
                            content={"ok": False, "account_id": account_id,
                                     "reason": access["reason"],
                                     "detail": access["detail"],
                                     "caller_authenticated":
                                         access["caller_authenticated"]})

    from persistence.repositories_accounts import AccountRegistryRepository

    account = AccountRegistryRepository().get(account_id)
    return {"ok": True, "account": account,
            "isolation": {"caller_authenticated": access["caller_authenticated"],
                          "ownership_verified": access["ownership_verified"]}}


@app.get("/accounts/{account_id}/bindings")
def get_account_bindings(account_id: str) -> Dict:
    """One account's strategy bindings, if the acting principal owns it.

    The same ownership gate as `GET /accounts/{account_id}`: a bindings row names
    the account's running risk context, so handing it to a caller who does not
    own the account would leak another user's strategies and overrides. The guard
    is `own_record_access()` and not `guard_account()`, for the same reason that
    route uses it — `TRADERAIG_AUTH` is off, so an authentication-denial would
    403 every live challenge route (decision D5 in the impact report), and the
    honest narrower claim is "the row is the acting principal's own".

    The body is `AccountStrategyBindings.summary()`: the bindings plus a live
    registry stage per strategy (so a quarantine shows up without a backfill) and
    an explicit `is_authorisation: False` that names the Risk Governor as the
    only trade authority.
    """
    from accounts import isolation
    from accounts.strategy_bindings import AccountStrategyBindings

    # Slice I3: registry rows carry `owner_user_id`, so the owner is whoever
    # `owner_scope()` resolved for THIS request (a session wins over the
    # server-selected principal). With no session resolving to a second tenant
    # this is the principal, exactly as before.
    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        return JSONResponse(status_code=404,
                            content={"ok": False, "account_id": account_id,
                                     "reason": "unknown_account",
                                     "detail": "no such account in the registry"})
    if not access["allowed"]:
        return JSONResponse(status_code=403,
                            content={"ok": False, "account_id": account_id,
                                     "reason": access["reason"],
                                     "detail": access["detail"],
                                     "caller_authenticated":
                                         access["caller_authenticated"]})

    summary = AccountStrategyBindings.summary(account_id)
    return {"ok": True, **summary,
            "isolation": {"caller_authenticated": access["caller_authenticated"],
                          "ownership_verified": access["ownership_verified"]}}


@app.put("/accounts/{account_id}/bindings/{strategy_id}")
def bind_account_strategy(account_id: str, strategy_id: str,
                          payload: Dict = Body(default={})) -> Dict:
    """Enable one registry-known strategy version for its account.

    The binding only narrows which strategy may be considered. Promotion stage,
    current account policy and all live checks still run through the Risk
    Governor for each candidate and again before confirmed execution.
    """
    from accounts.strategy_bindings import (
        BINDING_ENABLED,
        AccountStrategyBindings,
        StrategyBindingError,
    )

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.MULTI_ACCOUNT, owner_user_id=principal)
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
    payload = payload or {}
    unknown = set(payload) - {"variant_hash"}
    if unknown:
        raise HTTPException(status_code=400, detail={
            "code": "unknown_binding_fields",
            "fields": sorted(unknown),
        })
    try:
        binding = AccountStrategyBindings().bind(
            account_id=account_id,
            strategy_id=strategy_id,
            variant_hash=str(payload.get("variant_hash") or "").strip(),
            status=BINDING_ENABLED,
            bound_by_user_id=principal,
        )
    except StrategyBindingError as exc:
        raise HTTPException(status_code=409, detail={
            "code": "strategy_binding_refused", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={
            "code": "invalid_strategy_binding", "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.strategy_binding.enable", "Account", account_id,
        {"strategy_id": strategy_id,
         "variant_hash": binding.get("variant_hash"),
         "status": binding.get("status")},
        account_id=account_id)
    summary = AccountStrategyBindings.summary(account_id)
    return {"ok": True, **summary,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.delete("/accounts/{account_id}/bindings/{strategy_id}")
def unbind_account_strategy(account_id: str, strategy_id: str,
                            variant_hash: str = Query("")) -> Dict:
    """Remove an account's strategy binding; future checks refuse that strategy."""
    from accounts.strategy_bindings import AccountStrategyBindings

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.MULTI_ACCOUNT, owner_user_id=principal)
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
    bindings = AccountStrategyBindings()
    row = bindings.get(account_id, strategy_id, variant_hash)
    if row is None:
        raise HTTPException(status_code=404, detail={
            "code": "binding_not_found", "message": "no such account strategy binding"})
    removed = bindings.unbind(
        account_id, strategy_id,
        str(variant_hash or row.get("variant_hash") or ""))
    if not removed:
        raise HTTPException(status_code=409, detail={
            "code": "binding_removal_failed",
            "message": "the account strategy binding was not removed"})
    identity.record_audit(
        principal, "account.strategy_binding.remove", "Account", account_id,
        {"strategy_id": strategy_id,
         "variant_hash": str(variant_hash or row.get("variant_hash") or "")},
        account_id=account_id)
    summary = AccountStrategyBindings.summary(account_id)
    return {"ok": True, **summary,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


def _account_risk_policy_access(account_id: str) -> tuple[str, Dict]:
    from accounts import isolation

    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        raise HTTPException(status_code=404, detail="unknown account")
    if not access["allowed"]:
        raise HTTPException(status_code=403, detail={
            "reason": access["reason"],
            "detail": access["detail"],
            "caller_authenticated": access["caller_authenticated"],
        })
    return principal, access


def _managed_owner_access(account_id: str, managed: Dict) -> tuple[str, Dict]:
    """The principal and isolation access for a managed account's owner.

    The same admission as _managed_start_principal, but returning the
    isolation access dict as well: the live-authorization routes report
    it in their `isolation` block, and it must be populated honestly
    for the managed path too. The access dict is the isolation check
    run for the row's recorded owner -- the same check the gate runs
    for the acting principal -- so `caller_authenticated` and
    `ownership_verified` describe the recorded owner's verified
    ownership (with `caller_authenticated` mirroring the enforcement
    policy, as own_record_access documents), not the HTTP caller's
    session.
    """
    from accounts import isolation

    owner = str(managed.get("owner_user_id") or "").strip()
    if not owner:
        raise HTTPException(status_code=403, detail={
            "reason": "unowned_account",
            "detail": "this managed account has no recorded owner",
            "caller_authenticated": False})
    access = isolation.own_record_access(owner, account_id)
    if access["reason"] == "unknown_account":
        raise HTTPException(status_code=404, detail="unknown account")
    if not access["allowed"]:
        raise HTTPException(status_code=403, detail={
            "reason": access["reason"],
            "detail": access["detail"],
            "caller_authenticated": access["caller_authenticated"],
        })
    return owner, access


def _managed_start_principal(account_id: str, managed: Dict) -> str:
    """The principal a managed-account engine start runs as: the account's
    recorded owner.

    The Host supervises managed accounts for every owner, but the backend
    process runs as the primary owner, so the route's ownership gate would
    refuse any managed account that is not the primary owner's -- even
    though the grant downstream (require_for_start, by the account's own
    identity) is the check that decides whether this account may trade.
    For a managed account the principal is therefore the row's recorded
    owner, verified through the same isolation check the gate uses: an
    unowned row, an unknown account, or an unreadable registry is refused
    here, exactly as the gate refuses it. This admits the Host acting for
    the owner; it does not admit starting without a grant, which
    require_for_start still enforces downstream.
    """
    return _managed_owner_access(account_id, managed)[0]


def _live_authorization_access(account_id: str) -> tuple[str, Dict]:
    """The principal and isolation access for a live-authorization route.

    For a managed account the principal is the row's recorded owner,
    resolved BEFORE the ownership gate: the gate runs as the backend
    process's primary owner, so it would refuse any managed account
    that is not the primary owner's -- even though the grant, the
    revoke and the request are all recorded against the account's own
    owner downstream. For any other account the pre-existing gate runs
    unchanged, so a second owner's non-managed account is still
    refused 403 not_owner.
    """
    from operations.live_engine import managed_account_row

    managed = managed_account_row(account_id)
    if managed is not None:
        return _managed_owner_access(account_id, managed)
    return _account_risk_policy_access(account_id)


@app.get("/accounts/{account_id}/risk-policy")
def get_account_risk_policy(account_id: str) -> Dict:
    """Effective risk limits for an owned account; this is not trade approval."""
    from accounts.risk_profiles import AccountRiskProfileError
    from accounts.risk_profiles import AccountRiskProfileService

    principal, access = _account_risk_policy_access(account_id)
    del principal
    try:
        profile = AccountRiskProfileService().get(account_id)
    except AccountRiskProfileError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    return {**profile,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.put("/accounts/{account_id}/risk-policy")
def set_account_risk_policy(account_id: str, payload: Dict) -> Dict:
    """Set owner-scoped account limits; tighter than owner/institutional caps."""
    from accounts.risk_profiles import AccountRiskProfileError
    from accounts.risk_profiles import AccountRiskProfileService

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    try:
        profile = AccountRiskProfileService().update(account_id, payload)
    except AccountRiskProfileError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.risk_policy.update", "Account", account_id,
        {"override": profile["override"], "policy": profile["policy"]},
        account_id=account_id)
    return {**profile,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.delete("/accounts/{account_id}/risk-policy")
def reset_account_risk_policy(account_id: str,
                              confirm_drop_one_position_only: bool = False
                              ) -> Dict:
    """Remove account overrides and resume inheriting the owner's policy.

    The one-position guard survives the reset unless the caller
    confirms dropping it explicitly (decided 2026-12-03); a
    confirmed drop is audited naming the actor and the account.
    """
    from accounts.risk_profiles import AccountRiskProfileError
    from accounts.risk_profiles import AccountRiskProfileService

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    try:
        profile = AccountRiskProfileService().reset(
            account_id,
            confirm_drop_one_position_only=confirm_drop_one_position_only,
            actor=principal)
    except AccountRiskProfileError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.risk_policy.reset", "Account", account_id,
        {"policy": profile["policy"],
         "one_position_only_dropped": profile["one_position_only_dropped"],
         "one_position_only_preserved": profile["one_position_only_preserved"]},
        account_id=account_id)
    return {**profile,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.get("/accounts/{account_id}/trading-windows")
def get_account_trading_windows(account_id: str) -> Dict:
    """Per-account news/weekend toggles (shadow); not trade approval."""
    from accounts.trading_windows import (
        AccountTradingWindowsError, AccountTradingWindowsService)

    principal, access = _account_risk_policy_access(account_id)
    del principal
    try:
        view = AccountTradingWindowsService().get(account_id)
    except AccountTradingWindowsError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    return {**view,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.put("/accounts/{account_id}/trading-windows")
def set_account_trading_windows(account_id: str, payload: Dict) -> Dict:
    """Owner-scoped dynamic toggles; shadow mode cannot be widened."""
    from accounts.trading_windows import (
        AccountTradingWindowsError, AccountTradingWindowsService)

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    try:
        view = AccountTradingWindowsService().update(account_id, payload)
    except AccountTradingWindowsError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.trading_windows.update", "Account",
        account_id, {"trading_windows": view["trading_windows"]},
        account_id=account_id)
    return {**view,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.get("/accounts/{account_id}/evaluation-halts")
def list_account_evaluation_halts(account_id: str) -> Dict:
    """Halt/evaluation log for an owned account; newest first."""
    from accounts.evaluation import AccountEvaluationService

    principal, access = _account_risk_policy_access(account_id)
    del principal
    halts = AccountEvaluationService().list_halts(account_id)
    return {"account_id": account_id, "halts": halts,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.get("/accounts/{account_id}/evaluation-halts/{halt_id}")
def get_account_evaluation_halt(account_id: str, halt_id: str) -> Dict:
    """One halt with its facts brief, judgements, proposals, and decision."""
    from accounts.evaluation import AccountEvaluationService, EvaluationError

    principal, access = _account_risk_policy_access(account_id)
    del principal
    try:
        halt = AccountEvaluationService().get_halt(account_id, halt_id)
    except EvaluationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    return {**halt,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.post("/accounts/{account_id}/evaluation-halts/{halt_id}/facts-brief")
def generate_account_evaluation_facts_brief(account_id: str, halt_id: str) -> Dict:
    """Generate the system facts brief for an open halt, from evidence."""
    from accounts.evaluation import AccountEvaluationService, EvaluationError

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    try:
        brief = AccountEvaluationService().generate_facts_brief(
            account_id, halt_id, decided_by=principal)
    except EvaluationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.evaluation.facts_brief.generate", "Account",
        account_id, {"halt_id": halt_id}, account_id=account_id)
    return {"account_id": account_id, "halt_id": halt_id, "facts_brief": brief,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.post("/accounts/{account_id}/evaluation-halts/{halt_id}/judgements")
def record_account_evaluation_judgements(account_id: str, halt_id: str,
                                         payload: Dict) -> Dict:
    """Record the operator's judgements for an open halt (never auto-generated)."""
    from accounts.evaluation import AccountEvaluationService, EvaluationError

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    try:
        halt = AccountEvaluationService().record_judgements(
            account_id, halt_id, payload.get("judgements"),
            decided_by=principal)
    except EvaluationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.evaluation.judgements.record", "Account",
        account_id, {"halt_id": halt_id}, account_id=account_id)
    return {**halt,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.post("/accounts/{account_id}/evaluation-halts/{halt_id}/learning-proposals")
def generate_account_evaluation_learning_proposals(account_id: str,
                                                   halt_id: str) -> Dict:
    """Propose learning actions from the halt's facts brief (proposals only)."""
    from accounts.evaluation import AccountEvaluationService, EvaluationError

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    try:
        proposals = AccountEvaluationService().generate_learning_proposals(
            account_id, halt_id, decided_by=principal)
    except EvaluationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.evaluation.learning_proposals.generate", "Account",
        account_id, {"halt_id": halt_id}, account_id=account_id)
    return {"account_id": account_id, "halt_id": halt_id,
            "proposals": proposals,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.post("/accounts/{account_id}/evaluation-halts/{halt_id}/resume")
def resume_account_evaluation_halt(account_id: str, halt_id: str,
                                   payload: Dict) -> Dict:
    """Explicit operator resume of an open halt, with recorded conditions."""
    from accounts.evaluation import AccountEvaluationService, EvaluationError

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    try:
        halt = AccountEvaluationService().resume(
            account_id, halt_id, payload.get("conditions"),
            decided_by=principal)
    except EvaluationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.evaluation.resume", "Account",
        account_id, {"halt_id": halt_id,
                     "conditions": halt.get("resume_conditions")},
        account_id=account_id)
    return {**halt,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.post("/accounts/{account_id}/evaluation-halts/{halt_id}/refuse")
def refuse_account_evaluation_halt(account_id: str, halt_id: str,
                                   payload: Dict) -> Dict:
    """Record a governance refusal; the account stays halted."""
    from accounts.evaluation import AccountEvaluationService, EvaluationError

    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    try:
        halt = AccountEvaluationService().refuse(
            account_id, halt_id, payload.get("reason"),
            decided_by=principal)
    except EvaluationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.evaluation.refuse", "Account",
        account_id, {"halt_id": halt_id}, account_id=account_id)
    return {**halt,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


def _require_account_registration_access(principal: Optional[str],
                                        *, action: str) -> None:
    if not principal:
        raise HTTPException(
            status_code=409,
            detail="no acting principal could be resolved; sign in first")
    user = identity.get_user(principal)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    subscription = identity.get_subscription(principal)
    if (user.subscription_status.value != "active"
            or subscription is None or not subscription.is_active()):
        try:
            identity.record_audit(
                "api", "subscription.denied", "User", principal,
                {"action": action,
                 "status": user.subscription_status.value,
                 "plan": user.plan.value},
                success=False)
        except Exception:  # noqa: BLE001
            pass
        raise HTTPException(
            status_code=403,
            detail="an active subscription is required to register an account")
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)


def _mt5_side_path_closed(code: str, message: str) -> None:
    """Refuse a retired MT5 side path, naming the one entry that replaces it.

    MT5 entry unification step 4: one registry, one path, one entry.
    Every MT5 account enters through POST /accounts/mt5/register, which
    derives provider/program/policy server-side, enrols credentials
    through the identity probe, declares the verification state, and
    provisions the profile and empty clearance. The side paths that
    wrote an MT5 account, credential, or program binding outside those
    gates are closed with a named 410, never silently redirected.
    """
    raise HTTPException(status_code=410, detail={
        "code": code,
        "message": message,
        "unified_entry": "POST /accounts/mt5/register",
    })


def _require_mt5_onboarding_device_operator(source: str) -> None:
    """MT5 onboarding discovery is a device-operator tool, not a user path.

    The identity probe exists only where a terminal does (the device);
    its deployment switch is therefore the device signal. Where the
    probe is off (the cloud), MT5 discover/scan refuse outright. Where
    it is on, discovery stays available to the operator, but approval
    still creates nothing: an MT5 account is created only through the
    unified entry, so what discovery finds passes the same gates.
    """
    if str(source or "").strip().lower() != "mt5":
        return
    probe_on = str(os.getenv("TRADERAIG_MT5_PROBE", "0")).strip().lower() \
        in ("1", "true", "yes", "on")
    if not probe_on:
        raise HTTPException(status_code=403, detail={
            "code": "mt5_onboarding_device_operator_only",
            "message": "MT5 onboarding discovery is a device-operator "
                       "tool and is closed on this deployment; link the "
                       "account through the unified MT5 entry",
            "unified_entry": "POST /accounts/mt5/register",
        })


@app.post("/accounts")
def register_account(payload: Dict) -> Dict:
    """Directly register an asserted CEX account identity without probing it.

    MT5 is refused here (410 `mt5_direct_registration_closed`): the
    unified entry is the sole MT5 path. CEX venues keep this route
    because the unified entry registers MT5 only; closing it would
    leave CEX with no entry at all. The acting principal is always
    the owner; credentials, baselines, and trading authorization are
    separate and are not created by this route.
    """
    from accounts.onboarding import OnboardingError

    payload = payload or {}
    if str(payload.get("venue") or "").strip().lower() == "mt5":
        _mt5_side_path_closed(
            "mt5_direct_registration_closed",
            "direct MT5 registration is closed; link the account "
            "through the unified MT5 entry, which verifies the "
            "credentials and provisions the profile and clearance")
    principal = owner_scope() or identity.principal_user_id()
    _require_account_registration_access(principal, action="account.register")

    secret_fields = ("password", "api_key", "api_secret", "passphrase")
    if payload.get("credentials") or any(
            str(payload.get(field) or "").strip() for field in secret_fields):
        raise HTTPException(
            status_code=400,
            detail="credentials are not accepted during direct registration")

    venue = str(payload.get("venue") or "").strip().lower()
    venue_login = str(payload.get("venue_login") or payload.get("login") or "").strip()
    venue_server = str(payload.get("venue_server") or payload.get("server") or "").strip()
    try:
        result = _onboarding_service().register_unverified(
            owner_user_id=principal,
            source="mt5" if venue == "mt5" else "cex",
            venue=venue,
            venue_login=venue_login,
            venue_server=venue_server,
            account_kind=payload.get("account_kind") or "",
            provider=payload.get("provider") or "",
            provider_product_type=payload.get("provider_product_type") or "",
            tournament_template_id=payload.get("tournament_template_id") or "",
            display_name=payload.get("display_name") or "",
            venue_currency=payload.get("venue_currency") or "USD",
        )
    except OnboardingError as exc:
        return _onboarding_refusal(exc)
    result["credential_fields"] = _credential_required_fields(venue)

    account = result["account"]
    identity.record_audit(
        "api", "account.register", "Account", account["account_id"],
        {"venue": venue, "owner_user_id": principal,
         "account_kind": result["account_kind"],
         "provider_product_type": account.get("provider_product_type") or "",
         "verification": result["verification"]})
    return result


@app.get("/accounts/mt5/servers")
def mt5_known_servers() -> Dict:
    """The known MT5 servers the unified form offers for ordinary accounts.

    One server-side list (accounts/mt5_registration.py): the form
    offers these, or a free-text broker server that the registration
    route then verifies through the identity probe. Provider names
    here are derived server-side at registration, never typed by the
    browser.
    """
    from accounts.mt5_registration import ACCOUNT_TYPES, known_mt5_servers

    return {"ok": True, "account_types": list(ACCOUNT_TYPES),
            "servers": known_mt5_servers(),
            "free_text_server": "verified_server_side",
            "is_authorisation": False}


def _enqueue_link_sync(*, account_id: str, principal: str, login: str,
                       server: str, account_type: str, program: str = "",
                       provider: str = "", plan: str = "",
                       effective_from: Any = None,
                       effective_until: Any = None) -> Optional[Dict]:
    """Queue a stored-unverified cloud link for device verification.

    Step 5: a link that could not be probe-verified here (cloud
    posture, probe off) enters the explicit device queue instead of
    sitting unverified forever. Best-effort by design: the account
    and its declared state already exist, so a queue failure is
    reported in the response (``link_sync.state == "queue_failed"``)
    rather than failing a registration that already succeeded --
    and the re-verify route re-queues, so nothing is stranded.
    Carries no credential: the queue row never holds the password.
    """
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import Mt5LinkSyncRequestRepository

    if not persistence_enabled():
        return {"state": "queue_failed",
                "reason": "persistence is unavailable"}
    user = identity.get_user(principal)
    session = make_live_session()
    try:
        from accounts.link_sync import enqueue_link_sync

        queued = enqueue_link_sync(
            Mt5LinkSyncRequestRepository(session),
            account_id=account_id, owner_user_id=principal,
            owner_email=(user.email if user is not None else ""),
            venue_login=login, venue_server=server,
            account_type=account_type, program=program,
            provider=provider, plan=plan,
            effective_from=(str(effective_from)
                            if effective_from is not None else ""),
            effective_until=(str(effective_until)
                             if effective_until is not None else ""))
    except Exception as exc:  # noqa: BLE001 - reported, never silent
        return {"state": "queue_failed", "reason": str(exc)}
    finally:
        session.close()
    return {"state": "pending_device_verification",
            "request_id": queued["request_id"],
            "already_queued": bool(queued.get("already_queued")),
            "status": queued["status"]}


def _queue_link_sync_for_account(account_id: str,
                                 principal: str) -> Optional[Dict]:
    """Queue an existing stored-unverified account for device sync.

    The re-verify route's cloud path (step 5): type and competition
    window are derived from the account row and its program policy,
    never from the caller. Returns None -- leaving the caller to
    surface the original probe-disabled refusal -- when the account
    is unknown, not MT5, holds no complete credential to verify, or
    is a competition account whose window cannot be resolved: a
    queue row the device could only refuse is not queued.
    """
    from accounts.registry import CredentialService
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories_accounts import AccountRegistryRepository

    if not persistence_enabled():
        return None
    session = make_live_session()
    try:
        account = AccountRegistryRepository(session).get(account_id)
    finally:
        session.close()
    if account is None:
        return None
    if str(account.get("venue") or "").strip().lower() != "mt5":
        return None
    if not CredentialService().status("mt5", account_id)["complete"]:
        return None
    program = str(account.get("program") or "")
    provider = str(account.get("provider") or "")
    if not program:
        account_type = "ordinary"
        effective_from = effective_until = None
    else:
        account_type = ("wednesday" if program == "Wednesday Clash"
                        else "monthly")
        effective_from = effective_until = None
        try:
            from challenge.service import challenge_service

            policy = challenge_service.policy_for(provider, program)
        except Exception:  # noqa: BLE001 - unresolved window, no queue
            policy = None
        if policy is not None:
            effective_from = getattr(policy, "effective_from", None)
            effective_until = getattr(policy, "effective_until", None)
        if not effective_from or not effective_until:
            return None
    queued = _enqueue_link_sync(
        account_id=account_id, principal=principal,
        login=str(account.get("venue_login") or ""),
        server=str(account.get("venue_server") or ""),
        account_type=account_type, program=program, provider=provider,
        plan=(identity.get_user(principal).plan.value
              if identity.get_user(principal) is not None else ""),
        effective_from=effective_from, effective_until=effective_until)
    if queued is None or queued.get("state") == "queue_failed":
        return None
    return queued


@app.post("/accounts/mt5/register")
def register_mt5_account_route(payload: Dict) -> Dict:
    """Register an MT5 account in one orchestrated call.

    The website form's single entry point. The browser sends
    ``{login, password, account_type}`` plus, per type: the derived
    competition window for ``monthly`` / ``wednesday``, or the chosen
    ``server`` (known-servers list or free text) for ``ordinary`` --
    a general MT5 account at any broker. The server performs the
    whole registration: for a competition, policy from the
    server-side template, registry upsert, vault credential
    enrolment with the MT5 identity probe, program binding,
    challenge state ACTIVE, and the Host's managed list; for an
    ordinary account, registry upsert and probe-verified credential
    enrolment only -- no policy, binding, challenge state, or
    managed-list entry, so no worker starts for it.

    Gates are the union of the individual routes' gates, so this route
    cannot become a privilege-escalation bypass: the registration
    access check (active subscription + CAN_TRADE) and
    CAN_MANAGE_RISK apply to every type, and the
    `challenge_management` gate applies to the competition types.
    The owner is always the session principal. Provider, program,
    policy version and size are derived server-side for every type,
    and a caller that supplies them is refused 400 rather than
    silently ignored; the server is derived for competitions (a
    supplied one is refused) and browser-chosen only for ordinary
    accounts, where it is verified server-side through the identity
    probe -- an unknown server is probe-verified or stored under the
    explicit stored-unverified state, never silently accepted.

    The password is never logged, audited, or returned. The response
    carries field names and verification flags only. This route never
    grants live consent, binds or promotes a strategy, or starts an
    engine, a runtime, or a worker: a registered account stays
    monitoring-only until those separate, governed steps happen.
    """
    from accounts.live_authorization import LiveAuthorizationError
    from accounts.mt5_registration import (
        ORDINARY_ACCOUNT_TYPE,
        register_mt5_account as _register_mt5_account,
    )
    from accounts.risk_profiles import AccountRiskProfileError

    payload = payload or {}
    principal = owner_scope() or identity.principal_user_id()
    _require_account_registration_access(
        principal, action="account.mt5.register")
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)

    account_type = str(payload.get("account_type") or "").strip().lower()
    competition_type = str(
        payload.get("competition_type") or "").strip().lower()
    if account_type and competition_type \
            and account_type != competition_type:
        raise HTTPException(status_code=400, detail={
            "code": "mt5_registration_type_conflict",
            "message": "account_type and competition_type disagree; "
                       "send one account type"})
    effective_type = account_type or competition_type or "monthly"
    ordinary = effective_type == ORDINARY_ACCOUNT_TYPE

    # Provider, program, policy and size are never browser-supplied.
    # The server is browser-chosen only for an ordinary account; for
    # a competition it is derived, so a supplied one is an override.
    forbidden = {"provider", "program", "policy_version",
                 "account_size", "policy"}
    if not ordinary:
        forbidden |= {"server", "venue_server"}
    supplied = sorted(forbidden & set(payload))
    if supplied:
        raise HTTPException(status_code=400, detail={
            "code": "mt5_registration_overrides_rejected",
            "fields": supplied,
            "message": "provider, program, policy and size are "
                       "derived server-side and are not accepted from "
                       "the browser"
                       + ("" if ordinary else
                          "; the competition server is derived too")})
    if not ordinary:
        _guard_challenge()

    login = str(payload.get("login") or payload.get("venue_login")
                or "").strip()
    password = payload.get("password") or ""
    server = str(payload.get("server")
                 or payload.get("venue_server") or "").strip()
    effective_from = payload.get("effective_from")
    effective_until = payload.get("effective_until")
    if not login or not str(password or ""):
        raise HTTPException(
            status_code=400, detail="login and password are required")
    try:
        result = _register_mt5_account(
            login=login, password=str(password),
            account_type=effective_type,
            server=server or None,
            effective_from=(str(effective_from)
                            if effective_from is not None else None),
            effective_until=(str(effective_until)
                             if effective_until is not None else None),
            owner_user_id=principal,
            plan=(identity.get_user(principal).plan.value
                  if identity.get_user(principal) is not None else ""))
    except LiveAuthorizationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    except AccountRiskProfileError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    identity.record_audit(
        principal, "account.mt5.register", "Account",
        result.get("account_id") or "",
        {"login": login, "account_type": effective_type,
         "competition_type": effective_type,
         "program": result.get("program"),
         "verification": result.get("verification"),
         "server_status": (result.get("server") or {}).get("status")},
        account_id=result.get("account_id") or "")
    # Step 5: a link stored unverified here (cloud posture, probe
    # off) enters the device sync queue; the device probe-verifies
    # it through the same unified entry and the cloud credential is
    # erased on its confirmation. A verified link queues nothing.
    if result.get("verification") == "stored_unverified_probe_disabled":
        account_row = result.get("account") or {}
        result["link_sync"] = _enqueue_link_sync(
            account_id=str(result.get("account_id") or ""),
            principal=principal, login=login,
            server=str(account_row.get("venue_server")
                       or (result.get("server") or {}).get("server")
                       or server or ""),
            account_type=effective_type,
            program=str(result.get("program") or ""),
            provider=str(result.get("provider") or ""),
            plan=(identity.get_user(principal).plan.value
                  if identity.get_user(principal) is not None else ""),
            effective_from=effective_from,
            effective_until=effective_until)
    return result


def _credential_required_fields(venue: str) -> list:
    from accounts.registry import CredentialService

    return CredentialService().required_fields(venue)


# -- Smart Account Onboarding (Phase F, unified discovery/scan/approve) ------
#
# Discovery asks only for what memory and the provider/policy catalogs
# cannot answer; scan verifies with a read-only probe. Step 4: for MT5
# this is a device-operator discovery tool only (closed where the probe
# is off) and approval creates nothing -- the unified entry is the sole
# MT5 path, including credential enrolment; `PUT /accounts/{id}/credentials`
# only rotates an existing MT5 credential set after re-verification.
# CEX keeps discover/scan/approve. None of these routes arm trading, and
# every payload carries `is_authorisation: False`.


def _onboarding_service():
    from accounts.onboarding import SmartAccountOnboarding

    return SmartAccountOnboarding()


def _onboarding_credentials(payload: Dict) -> Dict:
    """Collect credentials from a nested object or the top level.

    Kept together so no route body ever logs the dict it forwards. A caller may
    send ``{"credentials": {...}}`` (preferred) or the fields at the top level.
    """
    credentials = dict((payload or {}).get("credentials") or {})
    for field in ("login", "password", "server", "api_key", "api_secret",
                  "passphrase"):
        value = (payload or {}).get(field)
        if value not in (None, "") and field not in credentials:
            credentials[field] = value
    return credentials


def _onboarding_refusal(exc) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.as_dict())


@app.post("/accounts/onboarding/discover")
def onboarding_discover(payload: Dict) -> Any:
    """Discover provider/server candidates without asking a redundant question.

    Discovery is read-only and needs no credential. It answers with the
    candidates the platform can justify (verified memory first, then policy
    catalog, then registered providers) and the exact fields still needed.
    """
    from accounts.onboarding import OnboardingError

    payload = payload or {}
    _require_mt5_onboarding_device_operator(payload.get("source") or "")
    principal = owner_scope() or identity.principal_user_id() or ""
    try:
        result = _onboarding_service().discover(
            owner_user_id=principal,
            source=payload.get("source") or "",
            requested_kind=(payload.get("account_kind")
                            or payload.get("kind") or "real"),
            hint=(payload.get("hint") or payload.get("provider") or ""),
            venue=payload.get("venue") or "",
        )
    except OnboardingError as exc:
        return _onboarding_refusal(exc)
    identity.record_audit(
        "api", "account.onboarding.discover", "OnboardingDiscovery", "",
        {"source": result.get("source"),
         "requested_kind": result.get("requested_kind"),
         "candidates": len(result.get("candidates") or [])})
    return result


@app.post("/accounts/onboarding/scan")
def onboarding_scan(payload: Dict) -> Any:
    """Verify and classify one candidate account with a read-only probe.

    The request carries credentials because the probe needs them. They are
    consumed by the connector and are never written to the scan row; the
    persisted report contains booleans, masked facts and uncertainty codes.
    """
    from accounts.onboarding import OnboardingError

    payload = payload or {}
    _require_mt5_onboarding_device_operator(payload.get("source") or "")
    principal = owner_scope() or identity.principal_user_id() or ""
    credentials = _onboarding_credentials(payload)
    try:
        result = _onboarding_service().scan(
            owner_user_id=principal,
            source=payload.get("source") or "",
            requested_kind=(payload.get("account_kind")
                            or payload.get("kind") or "real"),
            venue=payload.get("venue") or "",
            credentials=credentials,
            provider=payload.get("provider") or "",
            provider_product_type=payload.get("provider_product_type") or "",
            tournament_template_id=payload.get("tournament_template_id") or "",
            server=payload.get("server") or payload.get("venue_server") or "",
            login=payload.get("login") or payload.get("venue_login") or "",
            display_name=payload.get("display_name") or "",
        )
    except OnboardingError as exc:
        return _onboarding_refusal(exc)
    report = result.get("report") or {}
    identity.record_audit(
        "api", "account.onboarding.scan", "OnboardingScan",
        result.get("scan_id") or "",
        {"source": report.get("source"),
         "venue": (report.get("identity") or {}).get("venue"),
         "account_kind": report.get("account_kind"),
         "provider_product_type": (
             (report.get("identity") or {}).get("provider_product_type") or ""),
         "verification": (report.get("verification") or {}).get("status")})
    return result


@app.post("/accounts/onboarding/approve")
def onboarding_approve(payload: Dict) -> Any:
    """Approve a scan: create the account row, and only that.

    `acknowledge_unverified` is required when the probe did not verify the
    credentials or the kind. The account is added with its provenance recorded;
    live trading is untouched.
    """
    from accounts.onboarding import OnboardingError

    payload = payload or {}
    principal = owner_scope() or identity.principal_user_id() or ""
    _require_account_registration_access(
        principal, action="account.onboarding.approve")
    try:
        result = _onboarding_service().approve(
            owner_user_id=principal,
            scan_id=payload.get("scan_id") or "",
            acknowledge_unverified=bool(payload.get("acknowledge_unverified")),
            display_name=payload.get("display_name") or "",
        )
    except OnboardingError as exc:
        return _onboarding_refusal(exc)
    account = result.get("account") or {}
    identity.record_audit(
        "api", "account.onboarding.approve", "Account",
        account.get("account_id") or "",
        {"scan_id": result.get("scan_id"),
         "account_kind": result.get("account_kind"),
         "verification": result.get("verification"),
         "idempotent": result.get("idempotent")})
    return result


@app.get("/accounts/onboarding/policy")
def onboarding_policy() -> Dict:
    """What onboarding guarantees, which connectors exist, and what it never does."""
    return _onboarding_service().policy()


@app.get("/accounts/onboarding/servers")
def onboarding_servers(source: str = "", hint: str = "",
                       limit: int = 100) -> Dict:
    """Durable provider/server memory: non-secret discovery, never credentials."""
    return _onboarding_service().servers(
        source=source, hint=hint, limit=max(1, min(int(limit or 100), 500)))


@app.get("/accounts/onboarding/scans")
def onboarding_scans(limit: int = 25) -> Dict:
    """The acting principal's recent scans, so a wizard can resume."""
    principal = owner_scope() or identity.principal_user_id() or ""
    if not principal:
        return {"ok": True, "scans": [], "count": 0}
    from persistence.repositories_onboarding import OnboardingRepository

    rows = OnboardingRepository().list_scans_for_owner(
        principal, limit=max(1, min(int(limit or 25), 100)))
    return {"ok": True, "scans": rows, "count": len(rows),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.put("/accounts/{account_id}/credentials")
def set_account_credentials(account_id: str, payload: Dict) -> Dict:
    """Store one account's credentials in the vault, encrypted at rest.

    Body: `{"login","password","server"}` for MT5, or
    `{"api_key","api_secret"[,"passphrase"]}` for CEX. The account id comes from
    the path, so credentials cannot be written to an account the caller does not
    name; ownership is proven against it first. Values are never echoed, and a
    partial submission is refused whole (see `CredentialService.set_credentials`).

    `_guard(API_ACCESS)` matches `/secrets/{slot}`: enrolling trading
    credentials is the same class of decision as enrolling a venue key.

    For MT5 this route is credential ROTATION only (step 4): the
    account must already hold a complete credential set, enrolled
    through the unified entry, and the replacement must pass the
    identity probe before anything is stored. First enrolment here
    is refused (`mt5_credentials_rotation_only`), and a disabled
    probe refuses the rotation (503) instead of storing unverified:
    rotation never downgrades a verified account to
    ``stored_unverified``. CEX enrolment is unchanged.
    """
    from accounts import isolation
    from accounts.registry import CredentialService

    _guard(Entitlement.API_ACCESS)

    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        return JSONResponse(status_code=404,
                            content={"ok": False, "account_id": account_id,
                                     "reason": "unknown_account",
                                     "detail": "no such account in the registry"})
    if not access["allowed"]:
        return JSONResponse(status_code=403,
                            content={"ok": False, "account_id": account_id,
                                     "reason": access["reason"],
                                     "detail": access["detail"],
                                     "caller_authenticated":
                                         access["caller_authenticated"]})

    from persistence.repositories_accounts import AccountRegistryRepository

    account = AccountRegistryRepository().get(account_id) or {}
    venue = str(account.get("venue") or "").strip().lower()
    service = CredentialService()
    credential_values = payload or {}
    verified = None
    if venue == "mt5":
        required = service.required_fields(venue)
        missing = [field for field in required
                   if not str(credential_values.get(field) or "").strip()]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"credentials are incomplete: missing {', '.join(missing)}")
        from accounts.live_authorization import (
            LiveAuthorizationError,
            verify_mt5_credentials,
        )

        if not service.status(venue, account_id)["complete"]:
            raise HTTPException(status_code=409, detail={
                "code": "mt5_credentials_rotation_only",
                "message": "MT5 credentials are enrolled through the "
                           "unified entry; this route only rotates an "
                           "existing complete credential set",
                "unified_entry": "POST /accounts/mt5/register"})
        verified = True
        identity_verified: Dict = {}
        try:
            identity_verified = verify_mt5_credentials(
                account, credential_values)
        except LiveAuthorizationError as exc:
            # Rotation re-verifies or it does not happen: a disabled
            # or failing probe and an identity mismatch all refuse
            # the store, leaving the existing credential untouched.
            raise HTTPException(status_code=exc.status_code, detail={
                "code": exc.code, "message": str(exc)}) from exc
    try:
        result = service.set_credentials(venue, account_id, credential_values)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    verification_record = None
    if venue == "mt5":
        from accounts import verification as verification_state

        verification_record = verification_state.verified_record(
            terminal_identity=str(
                identity_verified.get("terminal_identity") or ""),
            environment=identity_verified.get("account_environment"))
        verification_state.persist(
            AccountRegistryRepository(), account_id, verification_record)
        verification_state.update_managed_entry(
            account_id, verification_record["status"])

    identity.record_audit(principal or "api", "account.credentials.set",
                          "Account", account_id,
                          {"venue": venue, "fields": result["fields"],
                           "verified": verified})
    response = {"ok": True, "account_id": account_id, "venue": venue,
                "set": True, "fields": result["fields"],
                "status": service.status(venue, account_id),
                "verified": verified,
                "verification_state": verification_record,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py"}
    return response


@app.get("/accounts/{account_id}/credentials")
def get_account_credential_status(account_id: str) -> Dict:
    """Set-flags for one account's credentials. Never a value.

    Ownership-gated like the other `/accounts/{id}` reads, so a caller can see
    which of its own credentials are configured (and the dashboard can show a
    "credentials complete" tick) without the vault ever returning material.
    """
    from accounts import isolation
    from accounts.registry import CredentialService
    from persistence.repositories_accounts import AccountRegistryRepository

    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        return JSONResponse(status_code=404,
                            content={"ok": False, "account_id": account_id,
                                     "reason": "unknown_account",
                                     "detail": "no such account in the registry"})
    if not access["allowed"]:
        return JSONResponse(status_code=403,
                            content={"ok": False, "account_id": account_id,
                                     "reason": access["reason"],
                                     "detail": access["detail"],
                                     "caller_authenticated":
                                         access["caller_authenticated"]})

    account = AccountRegistryRepository().get(account_id) or {}
    venue = str(account.get("venue") or "").strip().lower()
    return {"ok": True, "account_id": account_id,
            "credentials": CredentialService().status(venue, account_id)}


@app.post("/accounts/{account_id}/verify-identity")
def verify_account_identity(account_id: str) -> Dict:
    """Re-verify stored MT5 credentials through the identity probe.

    The exit path from the declared ``stored_unverified`` state: the
    device resolves the vault credentials and probe-verifies the
    exact login/server. Success flips the persisted state to
    ``verified`` and releases the Host managed-list hold; a mismatch
    (409) leaves the state untouched. Where the probe is disabled
    (the cloud posture) the account instead enters the step-5 device
    sync queue and the response says so -- the device verifies on
    its next poll and the cloud credential is erased on its
    confirmation. Grants no live consent and starts no worker.
    """
    from accounts.live_authorization import (
        AccountLiveAuthorizationService,
        LiveAuthorizationError,
    )

    principal, access = _live_authorization_access(account_id)
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
    try:
        result = AccountLiveAuthorizationService().reverify(
            account_id, owner_user_id=principal)
    except LiveAuthorizationError as exc:
        if exc.code != "mt5_identity_probe_disabled":
            raise HTTPException(status_code=exc.status_code, detail={
                "code": exc.code, "message": str(exc)}) from exc
        queued = _queue_link_sync_for_account(account_id, principal)
        if queued is None:
            # No complete cloud credential to hand the device (erased
            # after a refused verification, by design): queueing would
            # strand, and the raw probe-disabled 503 reads as a server
            # fault on every account. Name the real exit instead --
            # re-link through the unified entry, which stores the
            # credential and queues device verification in one call.
            raise HTTPException(status_code=409, detail={
                "code": "mt5_credential_reentry_required",
                "message": "no stored credential is available for "
                           "device verification on this deployment; "
                           "re-link the account through the unified "
                           "MT5 entry to store the credential and "
                           "queue device verification",
                "unified_entry": "POST /accounts/mt5/register"}) from exc
        identity.record_audit(
            principal, "account.link_sync.queued", "Account", account_id,
            {"request_id": queued.get("request_id"),
             "already_queued": queued.get("already_queued")},
            account_id=account_id)
        return {
            "ok": True,
            "account_id": account_id,
            "verification": {"status": "stored_unverified"},
            "link_sync": queued,
            "is_authorisation": False,
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            },
        }
    identity.record_audit(
        principal, "account.verification.reverify", "Account", account_id,
        {"verification_status": "verified",
         "account_environment": result.get("account_environment")},
        account_id=account_id)
    result["isolation"] = {
        "caller_authenticated": access["caller_authenticated"],
        "ownership_verified": access["ownership_verified"],
    }
    return result


@app.get("/accounts/{account_id}/live-authorization")
def get_account_live_authorization(account_id: str) -> Dict:
    from accounts.live_authorization import (
        AccountLiveAuthorizationService,
        LiveAuthorizationError,
    )

    principal, access = _live_authorization_access(account_id)
    try:
        result = AccountLiveAuthorizationService().status(
            account_id, owner_user_id=principal)
    except LiveAuthorizationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    result["isolation"] = {
        "caller_authenticated": access["caller_authenticated"],
        "ownership_verified": access["ownership_verified"],
    }
    return result


@app.put("/accounts/{account_id}/live-authorization")
def grant_account_live_authorization(account_id: str, payload: Dict) -> Dict:
    from accounts.live_authorization import (
        AccountLiveAuthorizationService,
        LiveAuthorizationError,
    )

    principal, access = _live_authorization_access(account_id)
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
    if (payload or {}).get("consent") is not True:
        raise HTTPException(
            status_code=400,
            detail="explicit consent=true is required to authorize live trading")
    try:
        result = AccountLiveAuthorizationService().grant(
            account_id, owner_user_id=principal)
    except LiveAuthorizationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.live_authorization.grant",
        "Account", account_id,
        {"account_environment": result.get("account_environment"),
         "consented_at": result.get("consented_at")},
        account_id=account_id)
    result["isolation"] = {
        "caller_authenticated": access["caller_authenticated"],
        "ownership_verified": access["ownership_verified"],
    }
    return result


@app.delete("/accounts/{account_id}/live-authorization")
def revoke_account_live_authorization(account_id: str) -> Dict:
    from accounts.live_authorization import (
        AccountLiveAuthorizationService,
        LiveAuthorizationError,
    )

    principal, access = _live_authorization_access(account_id)
    try:
        result = AccountLiveAuthorizationService().revoke(
            account_id, owner_user_id=principal)
    except LiveAuthorizationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    identity.record_audit(
        principal, "account.live_authorization.revoke",
        "Account", account_id,
        {"engine_stopped": bool(result.get("engine_stopped", False))},
        account_id=account_id)
    result["isolation"] = {
        "caller_authenticated": access["caller_authenticated"],
        "ownership_verified": access["ownership_verified"],
    }
    return result


@app.post("/accounts/{account_id}/live-authorization/requests")
def create_live_authorization_request(account_id: str, payload: Dict) -> Dict:
    """Record a deferred live-authorization request (bundle §5.3).

    The site records the request; the device polls for pending rows,
    verifies MT5 identity through its probe + grant path, and resolves
    the row. Nothing here grants or revokes anything. An open request
    of the same kind makes the call idempotent (the existing row is
    returned), so a double tap cannot queue two grants.

    The request row carries the account's venue identity (venue_login +
    venue_server) from the cloud accounts table: device and cloud use
    different account_id namespaces for the same account, so the device
    resolves its own account by this identity, never by the cloud id.
    """
    import uuid

    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import LiveGrantRequestRepository
    from persistence.repositories_accounts import AccountRegistryRepository

    principal, access = _live_authorization_access(account_id)
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
    kind = str((payload or {}).get("kind") or "grant").strip().lower()
    if kind not in ("grant", "revoke"):
        raise HTTPException(
            status_code=400, detail="kind must be grant or revoke")
    if (payload or {}).get("consent") is not True:
        raise HTTPException(
            status_code=400,
            detail="explicit consent=true is required")
    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    session = make_live_session()
    try:
        repo = LiveGrantRequestRepository(session)
        pending = repo.pending_for_account(account_id, kind=kind)
        if pending:
            result = pending[0]
        else:
            account = AccountRegistryRepository(session).get(account_id)
            if account is None:
                raise HTTPException(
                    status_code=404, detail="unknown account")
            result = repo.create_request(
                request_id=f"lgr_{uuid.uuid4().hex}",
                account_id=account_id, owner_user_id=principal, kind=kind,
                venue_login=str(account.get("venue_login") or ""),
                venue_server=str(account.get("venue_server") or ""),
                requested_at=time.time())
    finally:
        session.close()
    identity.record_audit(
        principal, "account.live_authorization.request",
        "Account", account_id,
        {"request_id": result["request_id"], "kind": kind},
        account_id=account_id)
    result["isolation"] = {
        "caller_authenticated": access["caller_authenticated"],
        "ownership_verified": access["ownership_verified"],
    }
    return result


@app.get("/accounts/{account_id}/live-authorization/requests")
def list_live_authorization_requests(account_id: str) -> Dict:
    """Deferred live-authorization requests for an owned account."""
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import LiveGrantRequestRepository

    principal, access = _live_authorization_access(account_id)
    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    session = make_live_session()
    try:
        requests = LiveGrantRequestRepository(session).list_for_account(
            account_id)
    finally:
        session.close()
    return {
        "account_id": account_id,
        "requests": requests,
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.delete("/accounts/{account_id}")
def delete_account(account_id: str) -> Dict:
    """Delete one account the caller owns, and its stored credentials.

    Credentials are cleared first: a registry row can be deleted by anyone with
    database access, and leaving a decryptable secret in the vault for an id no
    longer reachable is exactly the residue this project refuses to leave.
    Operational connections and current strategy bindings are removed with the
    registration; trade and challenge history is retained. A running desk or
    worker must be stopped and verified first.
    """
    from accounts import isolation
    from accounts.registry import CredentialService
    from persistence.repositories_accounts import AccountRegistryRepository

    _guard(Entitlement.API_ACCESS)

    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        return JSONResponse(status_code=404,
                            content={"ok": False, "account_id": account_id,
                                     "reason": "unknown_account",
                                     "detail": "no such account in the registry"})
    if not access["allowed"]:
        return JSONResponse(status_code=403,
                            content={"ok": False, "account_id": account_id,
                                     "reason": access["reason"],
                                     "detail": access["detail"],
                                     "caller_authenticated":
                                         access["caller_authenticated"]})

    try:
        supervisor = _account_supervisor()
        runtime = supervisor.runtime(account_id)
        if runtime.get("process_alive") is True:
            return JSONResponse(status_code=409, content={
                "ok": False, "account_id": account_id,
                "reason": "account_worker_running",
                "detail": "stop and verify the account worker before deleting it",
            })
        port = runtime.get("port")
        if port is not None:
            from accounts.supervisor import port_in_use

            if port_in_use(int(port)):
                return JSONResponse(status_code=409, content={
                    "ok": False, "account_id": account_id,
                    "reason": "account_worker_state_unknown",
                    "detail": "the recorded worker port is occupied; verify runtime before deleting it",
                })
    except Exception as exc:  # noqa: BLE001 - deletion fails closed
        return JSONResponse(status_code=503, content={
            "ok": False, "account_id": account_id,
            "reason": "account_worker_status_unavailable",
            "detail": "the account worker could not be verified",
            "error": str(exc),
        })
    try:
        desk = _account_decision_desk_manager().status(account_id)
    except Exception as exc:  # noqa: BLE001 - deletion fails closed
        return JSONResponse(status_code=503, content={
            "ok": False, "account_id": account_id,
            "reason": "account_desk_status_unavailable",
            "detail": "the account decision desk could not be verified",
            "error": str(exc),
        })
    if desk.get("running") is True:
        return JSONResponse(status_code=409, content={
            "ok": False, "account_id": account_id,
            "reason": "account_decision_desk_running",
            "detail": "stop the account decision desk before deleting it",
        })

    repo = AccountRegistryRepository()
    account = repo.get(account_id) or {}
    venue = str(account.get("venue") or "").strip().lower()
    cleared = CredentialService().clear(venue, account_id)
    repo.delete(account_id)
    identity.record_audit(principal or "api", "account.delete", "Account",
                          account_id,
                          {"venue": venue, "credentials_cleared": cleared})
    return {"ok": True, "account_id": account_id, "deleted": True,
            "credentials_cleared": cleared}


# ---------------------------------------------------------------------------
# Per-account engine runtime (Phase F, F5c): the durable view and its controls
# ---------------------------------------------------------------------------
#
# `accounts/supervisor.py` (F5a/F5b) plans, launches and records one engine
# process per account; these are the routes that expose that to a caller. They
# are the *machine rail*: a watchdog or the 24/7 supervisor starts and stops an
# account's engine by id, so they are service-token eligible
# (`governance/auth.py::SERVICE_TOKEN_SEGMENT_PATTERNS`, which names exactly
# `/accounts/{id}/runtime[/start|stop]` and nothing else under `/accounts` -- so
# the account's own writes stay user-scoped). The read is not entitlement-gated,
# for the same reason as `/mt5/engine`: an operator must be able to see that an
# account's engine is NOT running without holding a trade entitlement. None of
# these is a trade authority and none places an order; the Risk Governor remains
# the only one.


def _account_supervisor():
    from accounts.supervisor import AccountSupervisor
    return AccountSupervisor.with_launcher(
        worker_terminal_path=os.getenv("TRADERAIG_WORKER_MT5_TERMINAL_PATH", ""),
    )


@app.get("/accounts/{account_id}/runtime")
def account_runtime(account_id: str) -> Dict:
    """The recorded engine runtime for one account, honestly reported.

    `pid`/`port`/`instance`/`status` come from the durable row; `process_alive`
    is a best-effort liveness probe. A `null` pid is "no engine recorded", which
    is a different fact from "engine stopped" and is reported as such. An
    unknown account is a 404, never an empty box that reads as "stopped".
    """
    from accounts import isolation

    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        return JSONResponse(status_code=404,
                            content={"ok": False, "account_id": account_id,
                                     "reason": "unknown_account",
                                     "detail": "no such account in the registry"})
    if not access["allowed"]:
        return JSONResponse(status_code=403,
                            content={"ok": False, "account_id": account_id,
                                     "reason": access["reason"],
                                     "detail": access["detail"],
                                     "caller_authenticated":
                                         access["caller_authenticated"]})
    try:
        view = _account_supervisor().runtime(account_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the runtime could not be read", "error": str(exc)})
    return {"ok": True, **view}


@app.post("/accounts/{account_id}/runtime/start")
def account_runtime_start(account_id: str, payload: Dict | None = None) -> Dict:
    """Refuse: worker lifecycle is Host-only (review step 9, C8).

    Only the Host starts workers, from its own supervision of
    competitions.json and desired state. This route no longer launches
    anything: it refuses every start with 409 `host_only` after the
    usual ownership checks, records no audit for the refusal, and never
    calls the supervisor. An unknown account is a 404. Never a trade
    authority.
    """
    _guard(Entitlement.MULTI_ACCOUNT)
    from accounts import isolation

    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        return JSONResponse(status_code=404,
                            content={"ok": False, "account_id": account_id,
                                     "reason": "unknown_account",
                                     "detail": "no such account in the registry"})
    if not access["allowed"]:
        return JSONResponse(status_code=403,
                            content={"ok": False, "account_id": account_id,
                                     "reason": access["reason"],
                                     "detail": access["detail"],
                                     "caller_authenticated":
                                         access["caller_authenticated"]})
    return JSONResponse(status_code=409, content={
        "ok": False, "account_id": account_id,
        "reason": "host_only",
        "detail": "worker lifecycle is Host-only; only the Host starts "
                  "workers, from its own supervision",
    })


@app.post("/accounts/{account_id}/runtime/stop")
def account_runtime_stop(account_id: str, payload: Dict | None = None) -> Dict:
    """Refuse: worker lifecycle is Host-only (review step 9, C8).

    Only the Host stops workers, from its own supervision of
    competitions.json and desired state. This route no longer stops
    anything: it refuses every stop with 409 `host_only` after the
    usual ownership checks, records no audit for the refusal, and never
    calls the supervisor or the decision-desk manager. An unknown
    account is a 404. Never a trade authority.
    """
    _guard(Entitlement.MULTI_ACCOUNT)
    from accounts import isolation

    principal = owner_scope() or identity.principal_user_id()
    access = isolation.own_record_access(principal, account_id)
    if access["reason"] == "unknown_account":
        return JSONResponse(status_code=404,
                            content={"ok": False, "account_id": account_id,
                                     "reason": "unknown_account",
                                     "detail": "no such account in the registry"})
    if not access["allowed"]:
        return JSONResponse(status_code=403,
                            content={"ok": False, "account_id": account_id,
                                     "reason": access["reason"],
                                     "detail": access["detail"],
                                     "caller_authenticated":
                                         access["caller_authenticated"]})
    return JSONResponse(status_code=409, content={
        "ok": False, "account_id": account_id,
        "reason": "host_only",
        "detail": "worker lifecycle is Host-only; only the Host stops "
                  "workers, from its own supervision",
    })


def _account_decision_desk_manager():
    from accounts.desk import account_decision_desks

    return account_decision_desks


def _account_desk_error(exc: Exception) -> HTTPException:
    from accounts.desk import AccountDeskError

    if isinstance(exc, AccountDeskError):
        return HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)})
    raise exc


@app.get("/accounts/desk-auto/status")
def account_desk_auto_status() -> Dict:
    """Read opt-in account-desk recovery state; never starts an account."""
    try:
        from accounts.auto import account_desk_auto_recovery
        report = account_desk_auto_recovery.status()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": "store_unavailable",
            "detail": "account desk auto-recovery status could not be read",
            "error": str(exc),
        })
    return {"ok": True, "recovery": report, "read_only": True,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/accounts/desk-auto/cycle")
def account_desk_auto_cycle() -> Dict:
    """Run one opt-in readiness-and-recovery cycle."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    try:
        from accounts.auto import account_desk_auto_recovery
        report = account_desk_auto_recovery.cycle()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": "store_unavailable",
            "detail": "account desk auto-recovery cycle could not be recorded",
            "error": str(exc),
        })
    return {"ok": True, "recovery": report, "action": "desk_auto_cycle",
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/accounts/{account_id}/decision-desk")
def account_decision_desk_status(account_id: str) -> Dict:
    principal, access = _account_risk_policy_access(account_id)
    del principal
    try:
        body = _account_decision_desk_manager().status(account_id)
    except Exception as exc:
        raise _account_desk_error(exc)
    return {**body, "isolation": {
        "caller_authenticated": access["caller_authenticated"],
        "ownership_verified": access["ownership_verified"],
    }}


@app.post("/accounts/{account_id}/decision-desk/start")
def account_decision_desk_start(account_id: str,
                                payload: Dict = Body(default={})) -> Dict:
    """Start an owner-scoped in-process desk after all live launch checks pass."""
    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.MULTI_ACCOUNT, owner_user_id=principal)
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
    payload = payload or {}
    unknown = set(payload) - {"symbols", "timeframe", "interval", "paper"}
    if unknown:
        raise HTTPException(status_code=400, detail={
            "code": "unknown_decision_desk_fields",
            "fields": sorted(unknown),
        })
    try:
        result = _account_decision_desk_manager().start(
            account_id,
            symbols=payload.get("symbols"),
            timeframe=payload.get("timeframe", "M15"),
            interval=payload.get("interval", 30.0),
            paper=bool(payload.get("paper", False)),
        )
    except Exception as exc:
        raise _account_desk_error(exc)
    identity.record_audit(
        principal, "account.decision_desk.start", "Account", account_id,
        {"symbols": result.get("symbols", []),
         "timeframe": result.get("timeframe")},
        account_id=account_id)
    return {**result, "isolation": {
        "caller_authenticated": access["caller_authenticated"],
        "ownership_verified": access["ownership_verified"],
    }}


@app.post("/accounts/{account_id}/decision-desk/stop")
def account_decision_desk_stop(account_id: str) -> Dict:
    """Stop the account desk; stopping remains available without trade access."""
    principal, access = _account_risk_policy_access(account_id)
    try:
        result = _account_decision_desk_manager().stop(account_id)
    except Exception as exc:
        raise _account_desk_error(exc)
    identity.record_audit(
        principal, "account.decision_desk.stop", "Account", account_id,
        {"status": result.get("status")}, account_id=account_id)
    return {**result, "isolation": {
        "caller_authenticated": access["caller_authenticated"],
        "ownership_verified": access["ownership_verified"],
    }}


@app.get("/accounts/{account_id}/positions")
def account_decision_desk_positions(account_id: str) -> Dict:
    principal, access = _account_risk_policy_access(account_id)
    del principal
    try:
        positions = _account_decision_desk_manager().positions(account_id)
    except Exception as exc:
        raise _account_desk_error(exc)
    return {
        "ok": True, "account_id": account_id, "positions": positions,
        "is_authorisation": False, "trade_authority": "risk/governor.py",
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.get("/accounts/{account_id}/learning")
def account_learning(account_id: str, limit: int = Query(50, ge=1, le=500)) -> Dict:
    principal, access = _account_risk_policy_access(account_id)
    try:
        result = _account_decision_desk_manager().learning(
            account_id, owner_user_id=principal, limit=limit)
    except Exception as exc:
        raise _account_desk_error(exc)
    return {
        "ok": True, **result,
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.get("/accounts/{account_id}/opportunities")
def account_decision_desk_opportunities(
        account_id: str, status_filter: Optional[str] = Query(None, alias="status")
        ) -> Dict:
    principal, access = _account_risk_policy_access(account_id)
    del principal
    statuses = ([value.strip() for value in status_filter.split(",")
                 if value.strip()] if status_filter else None)
    allowed_statuses = {item.value for item in OpportunityStatus}
    if statuses and not set(statuses) <= allowed_statuses:
        raise HTTPException(status_code=400, detail={
            "code": "invalid_opportunity_status",
            "allowed": sorted(allowed_statuses),
        })
    try:
        opportunities = _account_decision_desk_manager().opportunities(
            account_id, statuses=statuses)
    except Exception as exc:
        raise _account_desk_error(exc)
    return {
        "ok": True, "account_id": account_id,
        "opportunities": opportunities, "is_authorisation": False,
        "trade_authority": "risk/governor.py",
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.post(
    "/accounts/{account_id}/opportunities/{opportunity_id}/approve")
def account_decision_desk_approve_opportunity(
        account_id: str, opportunity_id: str) -> Dict:
    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
    from decision.opportunity import opportunity_gate_mode

    board = _account_decision_desk_manager().opportunity_board(account_id)
    opportunity = board.get(opportunity_id)
    if opportunity is None:
        raise HTTPException(status_code=404, detail={
            "code": "opportunity_not_found", "account_id": account_id})
    if opportunity.status != OpportunityStatus.QUALIFIED:
        raise HTTPException(status_code=409, detail={
            "code": "opportunity_not_awaiting_approval",
            "status": opportunity.status.value,
        })
    opportunity.approve(note="operator approved via account decision desk")
    board.update(opportunity)
    identity.record_audit(
        principal, "account.opportunity.approve", "Opportunity",
        opportunity_id,
        {"account_id": account_id, "mode": opportunity_gate_mode(),
         "symbol": opportunity.symbol, "direction": opportunity.direction},
        account_id=account_id)
    return {**opportunity.as_dict(), "account_id": account_id,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.post(
    "/accounts/{account_id}/opportunities/{opportunity_id}/reject")
def account_decision_desk_reject_opportunity(
        account_id: str, opportunity_id: str,
        payload: Dict = Body(default={})) -> Dict:
    principal, access = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    board = _account_decision_desk_manager().opportunity_board(account_id)
    opportunity = board.get(opportunity_id)
    if opportunity is None:
        raise HTTPException(status_code=404, detail={
            "code": "opportunity_not_found", "account_id": account_id})
    if (opportunity.status in (OpportunityStatus.REJECTED,
                               OpportunityStatus.EXPIRED)
            or opportunity.executed_at is not None):
        raise HTTPException(status_code=409, detail={
            "code": "opportunity_already_closed",
            "status": opportunity.status.value,
        })
    payload = payload or {}
    unknown = set(payload) - {"reason"}
    if unknown:
        raise HTTPException(status_code=400, detail={
            "code": "unknown_rejection_fields", "fields": sorted(unknown)})
    reason = str(payload.get("reason") or
                 "operator rejected via account decision desk").strip()
    if not reason:
        raise HTTPException(status_code=400, detail={
            "code": "rejection_reason_required"})
    opportunity.reject(reason)
    board.update(opportunity)
    identity.record_audit(
        principal, "account.opportunity.reject", "Opportunity",
        opportunity_id, {"account_id": account_id, "reason": reason},
        account_id=account_id)
    return {**opportunity.as_dict(), "account_id": account_id,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
            "isolation": {
                "caller_authenticated": access["caller_authenticated"],
                "ownership_verified": access["ownership_verified"],
            }}


@app.get("/providers")
def list_external_providers() -> Dict:
    """The External Provider Registry: every provider the platform can adopt.

    Read of the `external_providers` catalog (row 742). Each entry carries the
    provider's contract (venues, account kinds, referral programme, tracking /
    verification methods, policy_adapter) as a **registry row** -- and an
    explicit `is_authorisation: False` so a catalog listing is never read as a
    trade permission list. The Risk Governor remains the only trade authority.
    """
    from persistence.repositories_accounts import ExternalProviderRepository

    try:
        rows = ExternalProviderRepository().list_all()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the provider registry could not be read",
            "error": str(exc)})
    return {"ok": True, "providers": rows,
            "count": len(rows),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
            "read_only": True}


@app.get("/challenge/providers/fortraders/public-reference")
def fortraders_public_tournament_reference() -> Dict:
    """Fetch generic public tournament guidance for operator review only."""
    from providers.fortraders_reference import (
        fetch_public_tournament_reference,
    )

    try:
        return fetch_public_tournament_reference()
    except (OSError, TimeoutError, ValueError) as exc:
        log.warning("ForTraders public tournament reference unavailable: %s",
                    exc)
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": "public_reference_unavailable",
            "detail": "the public tournament reference could not be read",
            "source_url": (
                "https://help.fortraders.com/en/articles/"
                "10066978-tournaments-for-traders"
            ),
            "is_authorisation": False,
            "policy_imported": False,
        })


@app.get("/r/fortraders", name="fortraders_affiliate_redirect")
def fortraders_affiliate_redirect():
    """Record a redirect request locally, then send the visitor to ForTraders."""
    from providers.fortraders_affiliate_tracking import (
        ForTradersAffiliateTrackingError,
        fortraders_affiliate_tracking,
    )

    try:
        destination = fortraders_affiliate_tracking.record_redirect()
    except ForTradersAffiliateTrackingError as exc:
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": str(exc),
            "detail": "the ForTraders affiliate destination is unavailable",
        })
    except Exception:  # noqa: BLE001
        log.exception("ForTraders affiliate redirect could not be recorded")
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": "tracking_unavailable",
            "detail": "the redirect could not be recorded",
        })
    return RedirectResponse(
        destination,
        status_code=302,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/fortraders/affiliate-tracking")
def get_fortraders_affiliate_tracking() -> Dict:
    """Read the operator's click-only aggregate; never infer signups or sales."""
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False,
            "reason": "no_principal",
            "detail": "an acting principal is required to read affiliate metrics",
        })
    if not identity.is_primary_owner(actor):
        raise HTTPException(status_code=403, detail="primary owner required")
    _guard(Entitlement.API_ACCESS, actor)
    from providers.fortraders_affiliate_tracking import (
        ForTradersAffiliateTrackingError,
        fortraders_affiliate_tracking,
    )

    try:
        return {"ok": True, **fortraders_affiliate_tracking.summary()}
    except ForTradersAffiliateTrackingError as exc:
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": str(exc),
            "detail": "ForTraders affiliate tracking is not configured",
        })
    except Exception:  # noqa: BLE001
        log.exception("ForTraders affiliate tracking summary unavailable")
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": "tracking_unavailable",
            "detail": "ForTraders affiliate tracking could not be read",
        })


@app.get("/challenge/providers/fortraders/account-catalog")
def fortraders_account_catalog() -> Dict:
    """Curated public account-type options; not a current pricing feed."""
    from providers.fortraders_catalog import public_catalog

    return public_catalog()


@app.get("/providers/{provider_id}")
def get_external_provider(provider_id: str) -> Dict:
    """One provider's registry entry, or 404.

    Honest 404: an unknown provider is a different operator problem from an
    unreachable store, so the two are not collapsed into one error body.
    """
    from persistence.repositories_accounts import ExternalProviderRepository

    try:
        row = ExternalProviderRepository().get(provider_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the provider registry could not be read",
            "error": str(exc)})
    if row is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "provider_id": provider_id,
            "reason": "unknown_provider",
            "detail": "no such provider in the external provider registry"})
    return {"ok": True, "provider": row,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
            "read_only": True}


# ---------------------------------------------------------------------------
# Partner Network (S11): WHICH EXTERNAL INTEGRATION DID AN OPERATOR ONBOARD
# ---------------------------------------------------------------------------
#
# The provider registry above (row 743) records what a partner *is*; the S9
# evidence partners record who supplies knowledge; the S5 venue scorecard
# records where the canonical orders executed. None of them records the one
# fact S11 adds: the operator's *adoption act* over a provider integration --
# who onboarded it, when and why. `PartnerNetworkService` joins those seams and
# adds that durable attestation. Nothing here places an order, changes a route
# or grants a permission; every payload carries `is_authorisation: False` and
# names the Risk Governor (rows 741/742/743). Data feeds are left to the S9
# evidence-partner registry rather than re-registered here.

def _partner_network_service():
    from providers.network import PartnerNetworkService
    return PartnerNetworkService()


@app.get("/partner-network")
def partner_network_status() -> Dict:
    """The live partner-network view: registered partners, their attestation,
    and the venues that actually executed -- derived from real evidence (the S5
    scorecard) joined to registered partners, never asserted. A venue that
    executed but has no registered, attested partner is surfaced, not hidden.
    """
    try:
        view = _partner_network_service().network()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the partner network could not be read",
            "error": str(exc)})
    return {"ok": True, **view}


@app.get("/partner-network/policy")
def partner_network_policy() -> Dict:
    """The onboarding contract: what an attestation is (and is not)."""
    try:
        view = _partner_network_service().policy()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the partner network policy could not be read",
            "error": str(exc)})
    return {"ok": True, **view}


@app.get("/partner-network/attestations")
def partner_network_attestations(status: str = "") -> Dict:
    """Every operator attestation, optionally filtered by lifecycle status."""
    try:
        rows = _partner_network_service().attestations(status=status)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_attestation_filter",
            "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "attestations could not be read",
            "error": str(exc)})
    return {"ok": True, "attestations": rows, "count": len(rows),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
            "read_only": True}


@app.get("/partner-network/attestations/{provider_id}")
def partner_network_get_attestation(provider_id: str) -> Dict:
    """One provider's attestation, or a honest 404 if none exists."""
    try:
        row = _partner_network_service().get_attestation(provider_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the attestation could not be read",
            "error": str(exc)})
    if row is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "provider_id": provider_id,
            "reason": "no_attestation",
            "detail": "no operator attestation exists for this provider"})
    return {"ok": True, **row}


@app.post("/partner-network/{provider_id}/attest")
def partner_network_attest(provider_id: str,
                           payload: Optional[Dict] = None) -> Dict:
    """Record the operator's onboarding attestation for a provider.

    Governed + audited: a missing principal is 409, an unentitled caller is 403,
    an unknown provider is 404 (a different problem from an unreachable store,
    503), a bad body is 400. Attesting changes the trust state of a provider in
    the global registry, so it carries the same `CAN_MANAGE_RISK` gate as the
    research/partner control surfaces. The act is written to the audit ledger as
    `partner_network.attest`.
    """
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to attest a partner"})
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    service = _partner_network_service()
    if service.provider(provider_id) is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "provider_id": provider_id,
            "reason": "unknown_provider",
            "detail": "no such provider in the external provider registry"})
    try:
        result = service.attest(provider_id, actor=actor,
                                note=str(payload.get("note", "") or ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "provider_id": provider_id,
            "reason": "invalid_attestation", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the attestation could not be recorded",
            "error": str(exc)})
    identity.record_audit(actor, "partner_network.attest", "ExternalProvider",
                          provider_id, {"note": str(payload.get("note", "") or "")})
    return {"ok": True, **result, "action": "attested"}


@app.post("/partner-network/{provider_id}/status")
def partner_network_set_status(provider_id: str,
                               payload: Optional[Dict] = None) -> Dict:
    """Move an attestation through its lifecycle (attested/suspended/retired).

    Governed + audited: an unentitled caller is 403, unknown status and a missing
    attestation are both refused (400) rather than silently accepted. Suspending
    or retiring a provider changes the trust state of the global registry, so it
    carries the same `CAN_MANAGE_RISK` gate as the research/partner control
    surfaces. The change is written to the audit ledger as `partner_network.status`.
    """
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to change a partner status"})
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    status = str(payload.get("status", "") or "")
    try:
        result = _partner_network_service().set_status(provider_id, status)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "provider_id": provider_id,
            "reason": "invalid_status", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the attestation status could not be changed",
            "error": str(exc)})
    identity.record_audit(actor, "partner_network.status", "ExternalProvider",
                          provider_id, {"status": status})
    return {"ok": True, **result, "action": "status_updated"}


# ---------------------------------------------------------------------------
# Localization (S12): EN/AR bilingual surfaces + declared multi-market reach
# ---------------------------------------------------------------------------
#
# Globalization as two declared catalogs and one preference: the locale catalog
# (English source, Arabic mirror -- a surface is localized only when both
# exist), the region catalog (locales spoken + venue rails reached, reconciled
# against the real venue registry by `coverage`), and a durable per-user locale
# preference. A resolved locale is a preference, never a permission; every
# payload carries `is_authorisation: False` and names the Risk Governor.

def _localization_service():
    from localization.registry import LocalizationService
    return LocalizationService()


@app.get("/localization/locales")
def localization_locales() -> Dict:
    """The declared locale catalog: code, direction (LTR/RTL) and source flag."""
    view = _localization_service()
    return {"ok": True, "locales": view.locales(),
            "count": len(view.locales()),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
            "read_only": True}


@app.get("/localization/regions")
def localization_regions() -> Dict:
    """The declared region catalog: locales spoken + venue rails reached."""
    view = _localization_service()
    return {"ok": True, "regions": view.regions(),
            "count": len(view.regions()),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
            "read_only": True}


@app.get("/localization/policy")
def localization_policy() -> Dict:
    """The globalization contract: source locale, mirror rule, preference rule."""
    return {"ok": True, **_localization_service().policy()}


@app.get("/localization/coverage")
def localization_coverage() -> Dict:
    """Reconcile the declared region catalog against the real venue registry.

    Declared reach is never assumed: a region naming an unknown venue/locale, a
    declared locale no region speaks, or a real venue no region reaches is
    surfaced as drift, not hidden.
    """
    return {"ok": True, **_localization_service().coverage()}


@app.get("/localization/preferences")
def localization_preferences() -> Dict:
    """Every stored per-user locale preference (read-only)."""
    try:
        rows = _localization_service().preferences()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "locale preferences could not be read",
            "error": str(exc)})
    return {"ok": True, "preferences": rows, "count": len(rows),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
            "read_only": True}


@app.get("/localization/users/{user_id}/locale")
def localization_user_locale(user_id: str) -> Dict:
    """A user's resolved locale (their stored preference or the source default)."""
    service = _localization_service()
    if not service.user_exists(user_id):
        return JSONResponse(status_code=404, content={
            "ok": False, "user_id": user_id, "reason": "unknown_user",
            "detail": "no such identity to resolve a locale for"})
    _own(user_id, action="read a locale for")
    try:
        resolved = service.resolve(user_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the locale preference could not be read",
            "error": str(exc)})
    return {"ok": True, **resolved}


@app.post("/localization/users/{user_id}/locale")
def localization_set_user_locale(user_id: str,
                                 payload: Optional[Dict] = None) -> Dict:
    """Set an operator's per-user interface locale (governed + audited).

    A missing principal is 409, an unknown identity is 404 (a different problem
    from an unreachable store, 503), an unsupported locale is 400. The change is
    written to the audit ledger as `localization.set_locale`; it is a
    preference, never a permission.
    """
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to set a locale"})
    payload = payload or {}
    service = _localization_service()
    if not service.user_exists(user_id):
        return JSONResponse(status_code=404, content={
            "ok": False, "user_id": user_id, "reason": "unknown_user",
            "detail": "no such identity to set a locale for"})
    _own(user_id, action="set a locale for")
    try:
        result = service.set_locale(user_id, payload.get("locale", ""),
                                    actor=actor)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "user_id": user_id,
            "reason": "invalid_locale", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the locale preference could not be recorded",
            "error": str(exc)})
    identity.record_audit(actor, "localization.set_locale", "User", user_id,
                          {"locale": str(payload.get("locale", "") or "")})
    return {"ok": True, **result, "action": "locale_set"}


# ---------------------------------------------------------------------------
# Referral attribution (P2): WHICH ACCOUNT CAME FROM WHICH CODE
# ---------------------------------------------------------------------------
#
# The first link of the row-742 chain `Referral -> Provider Registry -> Account
# Registry -> ... -> Entitlement`. A code may only be issued against a provider
# that has a *registered* referral programme (the registry is the single owner
# of that fact), an account may only be attributed by its OWN owner, a code may
# only be verified once it has an account, and nothing in this surface ever
# grants or reads a trade permission -- every payload carries
# `is_authorisation: False` and names the Risk Governor as the only trade
# authority.
#
# Ownership follows the account-family rule exactly: reads and writes are
# scoped to the acting principal, who on a single-operator deployment (`AUTH`
# off) is the only person who can sponsor codes and attribute their own
# accounts. A referral that claims attribution without that proof is refused.


@app.post("/referrals")
def issue_referral(payload: Dict) -> Dict:
    """Issue a referral code against an external provider's programme.

    The sponsor is the acting principal, taken from the server, never from the
    body: a caller cannot mint a code in somebody else's name.
    """
    from accounts.referral_attribution import ReferralAttribution

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to sponsor a referral code; "
                       "create a user first")})
    provider_id = str(payload.get("provider_id") or "").strip()
    code = str(payload.get("referral_code") or "").strip()
    note = str(payload.get("note") or "").strip()
    try:
        referral = ReferralAttribution().issue(
            provider_id=provider_id, referral_code=code,
            owner_user_id=actor, note=note)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_referral", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral registry could not be written",
            "error": str(exc)})
    return {"ok": True, "referral": referral, "action": "issued",
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# Referral tracking (referral-tracking bundle, §6 Phase 2): read-only funnel,
# per-code journey, and the operator alert check. No writes, no grants, no
# verification -- the funnel is a read over the attribution/event/checker
# stores. This block is registered BEFORE `GET /referrals/{referral_id}` so
# the literal "tracking" is not swallowed by the `{referral_id}` path
# parameter.
# ---------------------------------------------------------------------------


@app.get("/referrals/tracking")
def get_referral_tracking(provider_id: str = "", since: str = "",
                          until: str = "") -> Dict:
    """The operator funnel: issued/attributed/verified/rewarded/declined,
    orphaned events, and the click-only aggregate kept separate.

    Operator/primary-owner only: the funnel aggregates every sponsor's codes,
    so it is not a per-owner read. `since`/`until` are inclusive YYYY-MM-DD
    days on the creation date; `provider_id` narrows to one provider.
    """
    from accounts.referral_tracking import ReferralTracking

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "an acting principal is required to read referral "
                      "tracking"})
    if not identity.is_primary_owner(actor):
        raise HTTPException(status_code=403, detail="primary owner required")
    _guard(Entitlement.API_ACCESS, actor)
    try:
        funnel = ReferralTracking().funnel(provider_id=provider_id,
                                           since=since, until=until)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_tracking",
            "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral tracking could not be read",
            "error": str(exc)})
    return {"ok": True, "tracking": funnel, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/users/{user_id}/referrals/tracking")
def get_user_referral_tracking(user_id: str, provider_id: str = "",
                               since: str = "", until: str = "") -> Dict:
    """The acting principal's own funnel, or a 403.

    `_own(user_id)` is the accounts-family ownership rule; the funnel is
    scoped to that principal's codes (owner_user_id), so a sponsor sees only
    their own programme.
    """
    from accounts.referral_tracking import ReferralTracking

    _own(user_id, action="read the referral tracking of")
    try:
        funnel = ReferralTracking().funnel(owner_user_id=user_id,
                                           provider_id=provider_id,
                                           since=since, until=until)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_tracking",
            "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral tracking could not be read",
            "error": str(exc)})
    return {"ok": True, "user_id": user_id, "tracking": funnel,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/referrals/{referral_code}/journey")
def get_referral_journey(referral_code: str, provider_id: str) -> Dict:
    """One code's journey: clicks -> event -> referral -> reward, with gaps.

    `provider_id` is a required query parameter: a code is only unique
    within its provider's programme, so a bare code cannot identify a
    referral. The sponsor of the code, or the primary owner, may read it.
    """
    from accounts.referral_tracking import ReferralTracking

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "an acting principal is required to read a referral "
                      "journey"})
    try:
        journey = ReferralTracking().journey(provider_id=provider_id,
                                             referral_code=referral_code)
    except ValueError as exc:
        return JSONResponse(status_code=404, content={
            "ok": False, "referral_code": referral_code,
            "reason": "unknown_referral",
            "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral journey could not be read",
            "error": str(exc)})
    referral = journey.get("referral") or {}
    if (actor != referral.get("owner_user_id")
            and not identity.is_primary_owner(actor)):
        return JSONResponse(status_code=403, content={
            "ok": False, "reason": "not_owner",
            "detail": "this referral code belongs to another user's "
                      "programme"})
    return {"ok": True, "journey": journey, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/referrals/tracking/check-alerts")
def check_referral_tracking_alerts(payload: Optional[Dict] = None) -> Dict:
    """Evaluate the referral-tracking alert state and alert once per day.

    Operator/primary-owner only. A breach (5+ orphaned events in a day, or
    3+ webhook failures in 24h) sends one alert via the existing
    monitoring/alerts pattern and records the day in a watermark, so a
    persisting breach does not repeat the alert until the next day.
    """
    from accounts.referral_tracking import ReferralTracking

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "an acting principal is required to check referral "
                      "tracking alerts"})
    if not identity.is_primary_owner(actor):
        raise HTTPException(status_code=403, detail="primary owner required")
    _guard(Entitlement.API_ACCESS, actor)
    try:
        state = ReferralTracking().check_and_alert()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral tracking alerts could not be checked",
            "error": str(exc)})
    return {"ok": True, "alerts": state, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/referrals/{referral_id}")
def get_referral(referral_id: str) -> Dict:
    """One referral, scoped to its sponsor or its attributed account's owner.

    Attribution is user data, not the providers catalog: a row is only shown to
    the principal who sponsored it, or -- once attributed -- to the owner of
    the account it names. Handing a referral to whoever asks would publish who
    sponsors which code.
    """
    from accounts import isolation
    from accounts.referral_attribution import ReferralAttribution

    actor = _acting_actor()
    try:
        referral = ReferralAttribution().get(referral_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral registry could not be read",
            "error": str(exc)})
    if referral is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "referral_id": referral_id,
            "reason": "unknown_referral",
            "detail": "no such referral in the attribution registry"})
    if actor is not None and actor == referral["owner_user_id"]:
        return {"ok": True, "referral": referral, "read_only": True,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py"}
    account_id = referral.get("account_id")
    if actor is not None and account_id and isolation.owns_account(
            actor, account_id):
        return {"ok": True, "referral": referral, "read_only": True,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py"}
    return JSONResponse(status_code=403, content={
        "ok": False, "reason": "not_owner",
        "detail": "this referral belongs to another user's programme, or its "
                  "account is another user's"})


@app.get("/users/{user_id}/referrals")
def list_user_referrals(user_id: str) -> Dict:
    """The acting principal's own issued codes, or a 403.

    `_own(user_id)` is the accounts-family ownership rule: this deployment has
    one acting principal, so the list it returns is that principal's programme,
    not a way to read what codes somebody else sponsors.
    """
    from accounts.referral_attribution import ReferralAttribution

    _own(user_id, action="read the referral codes of")
    try:
        rows = ReferralAttribution().for_owner(user_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral registry could not be read",
            "error": str(exc)})
    return {"ok": True, "user_id": user_id, "referrals": rows,
            **ReferralAttribution.summary(rows), "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/referrals/{referral_id}/attribute")
def attribute_referral(referral_id: str, payload: Dict) -> Dict:
    """Link the acting principal's OWN account to a pending referral code.

    The gate is `own_record_access(actor, account_id)`, the same ownership
    question the account routes use: an anonymous caller aiming this at an
    account registered to somebody else gets a 403, and an account that does
    not exist gets a 404. The referred person is not taken from the body -- the
    account registry already records who owns the account, and that recorded
    owner IS the referred person, so a body cannot claim a referral on behalf
    of someone else's account.
    """
    from accounts import isolation
    from accounts.referral_attribution import ReferralAttribution

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to attribute an account; "
                       "create a user first")})
    account_id = str(payload.get("account_id") or "").strip()
    if not account_id:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_attribute",
            "detail": "an attribution needs the account being attributed"})
    access = isolation.own_record_access(actor, account_id)
    if not access["allowed"]:
        if access["reason"] == "unknown_account":
            return JSONResponse(status_code=404, content={
                "ok": False, "reason": "unknown_account",
                "detail": "no such account in the registry"})
        return JSONResponse(status_code=403, content={
            "ok": False, "reason": access["reason"],
            "detail": access.get("detail") or "this account is not yours to "
                      "attribute"})
    try:
        referral = ReferralAttribution().attribute(
            referral_id, account_id,
            note=str(payload.get("note") or "").strip())
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_attribute", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral registry could not be written",
            "error": str(exc)})
    return {"ok": True, "referral": referral, "action": "attributed",
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/referrals/{referral_id}/verify")
def verify_referral(referral_id: str, payload: Optional[Dict] = None) -> Dict:
    """Confirm a purchase for an attributed code: sponsor-only, once.

    The P2 hook for a provider confirmation: a code may only be verified once
    it has an attributed account (there is nothing to confirm a purchase for
    otherwise), and a verified attribution is final. Verification is the
    sponsor's act, not the account owner's -- the sponsor is who the programme
    reports against.
    """
    from accounts.referral_attribution import ReferralAttribution

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to verify a referral; "
                       "create a user first")})
    payload = payload or {}
    try:
        referral = ReferralAttribution().get(referral_id)
        if referral is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "referral_id": referral_id,
                "reason": "unknown_referral",
                "detail": "no such referral in the attribution registry"})
        if referral["owner_user_id"] != actor:
            return JSONResponse(status_code=403, content={
                "ok": False, "reason": "not_owner",
                "detail": "only the sponsor of a code may verify its "
                          "attribution"})
        referral = ReferralAttribution().verify(
            referral_id, note=str(payload.get("note") or "").strip())
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_verification", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral registry could not be written",
            "error": str(exc)})
    # The commercial consequence (T2, row 745): if an external registration
    # event was attributed to this code, the promised reward product is granted
    # through `products.grant` (promotion path, actor=referral_rewards). The
    # block is additive, so a programme without a reward contract still verifies
    # cleanly, and a grant failure is *reported*, never raised into the caller.
    from accounts.referral_rewards import RewardsService

    reward = None
    try:
        reward = RewardsService().issue_reward(referral_id)
    except Exception as exc:  # noqa: BLE001
        reward = {"referral_id": referral_id, "granted": False,
                  "reward_status": "failed", "reward_product": "",
                  "error_detail": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "referral": referral, "action": "verified",
            "reward": reward, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/referrals/{referral_id}/decline")
def decline_referral(referral_id: str, payload: Optional[Dict] = None) -> Dict:
    """Refuse or cancel a code -- the sanctioned removal for provenance rows.

    Attribution is a fact once written, so a confirmed (verified) referral is
    deliberately not reversible here; a code that the sponsor no longer wants
    is `declined`, which keeps the row (and the audit history) instead of
    pretending it never happened. Sponsor-only, like verify.
    """
    from accounts.referral_attribution import ReferralAttribution

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to decline a referral; "
                       "create a user first")})
    payload = payload or {}
    try:
        referral = ReferralAttribution().get(referral_id)
        if referral is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "referral_id": referral_id,
                "reason": "unknown_referral",
                "detail": "no such referral in the attribution registry"})
        if referral["owner_user_id"] != actor:
            return JSONResponse(status_code=403, content={
                "ok": False, "reason": "not_owner",
                "detail": "only the sponsor of a code may decline its "
                          "attribution"})
        referral = ReferralAttribution().decline(
            referral_id, note=str(payload.get("note") or "").strip())
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_decline", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral registry could not be written",
            "error": str(exc)})
    return {"ok": True, "referral": referral, "action": "declined",
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# Referral rewards (T2, row 745): the commercial loop ForTraders runs on.
# ---------------------------------------------------------------------------


@app.post("/referral-events")
def record_referral_event(payload: Optional[Dict] = None) -> Dict:
    """Record one external registration under a TrederAIG-issued code.

    The intake seam of the T2 loop: an external programme reports "a signup
    used code X". The event is stored once -- `(provider_id,
    external_registration_id)` is unique, so a channel that re-sends a
    registration cannot create a second reward chance. The code must be an
    issued, still-pending code for a registered provider. A registration event
    is a commercial fact; it never grants or reads a trade permission
    (`is_authorisation: False`).
    """
    from accounts.referral_rewards import RewardsService

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to record a registration "
                       "event; create a user first")})
    payload = payload or {}
    provider_id = str(payload.get("provider_id") or "").strip()
    referral_code = str(payload.get("referral_code") or "").strip()
    registration_id = str(payload.get("external_registration_id") or "").strip()
    if not provider_id or not referral_code or not registration_id:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_event",
            "detail": "an event needs provider_id, referral_code and "
                      "external_registration_id"})
    try:
        event = RewardsService().record_event(
            provider_id=provider_id, referral_code=referral_code,
            external_registration_id=registration_id,
            channel=str(payload.get("channel") or "external").strip(),
            note=str(payload.get("note") or "").strip())
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_event", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral event registry could not be written",
            "error": str(exc)})
    return {"ok": True, "event": event, "action": "received",
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/referral-events/{event_id}/attribute")
def attribute_referral_event(event_id: str,
                             payload: Optional[Dict] = None) -> Dict:
    """Bind a received event to the account whose owner used the code.

    Same ownership gate as referral attribution: `own_record_access` on the
    account being bound (only its recorded owner may attribute it), and the
    referred user IS that recorded owner -- a caller cannot invent one. The
    referral is attributed first so its own pending/origin gates apply, then
    the event records the same binding.
    """
    from accounts.referral_rewards import RewardsService
    from accounts import isolation

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to attribute an event; "
                       "create a user first")})
    payload = payload or {}
    account_id = str(payload.get("account_id") or "").strip()
    if not account_id:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_attribute",
            "detail": "an attribution needs the account being attributed"})
    access = isolation.own_record_access(actor, account_id)
    if not access["allowed"]:
        if access["reason"] == "unknown_account":
            return JSONResponse(status_code=404, content={
                "ok": False, "reason": "unknown_account",
                "detail": "no such account in the registry"})
        return JSONResponse(status_code=403, content={
            "ok": False, "reason": access["reason"],
            "detail": access.get("detail") or "this account is not yours to "
                      "attribute"})
    try:
        event = RewardsService().attribute_event(
            event_id=event_id, account_id=account_id,
            note=str(payload.get("note") or "").strip())
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_attribute", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral event registry could not be written",
            "error": str(exc)})
    return {"ok": True, "event": event, "action": "attributed",
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/referral-events/{event_id}")
def get_referral_event(event_id: str) -> Dict:
    """Read one registration event, scoped to the people it concerns.

    The sponsors the code (its owner) and the referred user both have a
    legitimate reason to see the event that binds them; everyone else gets
    403. An event that exists but has no readable owner is a 404, so "not
    yours" and "does not exist" stay distinct.
    """
    from accounts.referral_attribution import ReferralAttribution
    from accounts.referral_rewards import RewardsService

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to read an event; "
                       "create a user first")})
    try:
        event = RewardsService().get_event(event_id)
        if event is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "event_id": event_id, "reason": "unknown_event",
                "detail": "no such registration event"})
        allowed = {event.get("referred_user_id") or ""}
        referral = ReferralAttribution().get(event.get("referral_id") or "")
        if referral is not None:
            allowed.add(referral.get("owner_user_id") or "")
        if actor not in allowed:
            return JSONResponse(status_code=403, content={
                "ok": False, "reason": "not_owner",
                "detail": "this registration event is not yours to read"})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the referral event registry could not be read",
            "error": str(exc)})
    return {"ok": True, "event": event, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# Inbound partner webhooks (G4): the signed intake seam for the T2 loop.
# ---------------------------------------------------------------------------


@app.get("/webhooks")
def webhook_policy() -> Dict:
    """The onboarding contract for signed partner webhook seams.

    Read-only, carries no secret: a provider operator reads what header to sign,
    which slots their delivery will be authenticated against, and the difference
    between intake-only referral registrations and the separate, claimed
    commission delivery that can grant a catalogued non-trading service.
    """
    from core.secrets_vault import vault
    from providers.webhooks import OUTCOMES, WebhookService
    from providers.fortraders_affiliate_entitlements import EVENT_NAME

    evidence_slots = {kind: _evidence_webhook_slot(kind)
                      for kind in EVIDENCE_WEBHOOK_KINDS}
    return {
        "ok": True,
        "read_only": True,
        "provider_webhook_prefix": "/webhooks/{provider_id}/referral",
        "fortraders_affiliate_entitlement_endpoint": (
            "/webhooks/fortraders/affiliate-entitlement"),
        "fortraders_affiliate_event": EVENT_NAME,
        "fortraders_affiliate_idempotency_header": "Idempotency-Key",
        "fortraders_signature_header": "X-FT-Signature",
        "fortraders_timestamp_header": "X-FT-Timestamp",
        "fortraders_event_header": "X-FT-Event",
        "fortraders_signature_scheme": (
            "sha256=HMAC_SHA256(secret, unix_timestamp + '.' + raw_body)"),
        "fortraders_signing_secret_set": (
            WebhookService().has_signing_secret("fortraders")),
        "signature_header": "X-TAIG-Signature",
        "timestamp_header": "X-TAIG-Timestamp",
        "signature_scheme": "sha256=HMAC_SHA256(secret, timestamp + '.' + body)",
        "skew_seconds": 300,
        "evidence_webhook_paths": [f"/webhooks/{kind}"
                                   for kind in EVIDENCE_WEBHOOK_KINDS],
        "evidence_webhook_signature_header": EVIDENCE_WEBHOOK_SIGNATURE_HEADER,
        "evidence_webhook_timestamp_header": EVIDENCE_WEBHOOK_TIMESTAMP_HEADER,
        "evidence_webhook_event_header": EVIDENCE_WEBHOOK_EVENT_HEADER,
        "evidence_webhook_event_header_contract": (
            "optional X-TAIG-Event provider id on a signed delivery; when "
            "present it is claimed in a durable cross-worker replay store "
            "before the intake bus runs. Without it the bus's per-item "
            "content-hash dedupe still applies."),
        "evidence_webhook_replay_guard": "durable_db_claim_when_event_id_present",
        "evidence_webhook_signature_scheme": EVIDENCE_WEBHOOK_SIGNATURE_SCHEME,
        "evidence_webhook_slots": evidence_slots,
        "evidence_webhook_secrets_set": {
            kind: bool(vault.resolve(slot))
            for kind, slot in evidence_slots.items()},
        "outcomes": list(OUTCOMES),
        "meaning": (
            "the generic referral endpoint only records a registration; the "
            "ForTraders affiliate-entitlement endpoint accepts only a positive "
            "first-purchase commission and a collector-claimed Customer ID "
            "mapped to an existing TraderAIG user, then grants an existing "
            "non-trading product from the server catalog"),
        "not_an_authority": ("the Risk Governor remains the sole trade authority; "
                             "a webhook cannot move a trade permission"),
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.get("/webhooks/deliveries")
def list_webhook_deliveries(provider_id: str = "", outcome: str = "") -> Dict:
    """Recent partner deliveries, accepted and refused, for an operator.

    Deliberately a read behind the session gate (not under the open webhook
    prefix's matching logic -- this exact path is a normal gated read): an
    operator sees the partner's traffic; a partner does not enumerate its own
    rejections.
    """
    from providers.webhooks import WebhookService

    try:
        service = WebhookService()
        rows = service.deliveries(provider_id=provider_id, outcome=outcome)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the webhook delivery registry could not be read",
            "error": str(exc)})
    return {"ok": True, "read_only": True, "deliveries": rows,
            "summary": WebhookService.summary(rows),
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/webhooks/{provider_id}/referral")
async def provider_referral_webhook(provider_id: str, request: Request) -> Dict:
    """A signed partner delivery: authenticate the provider, intake the event.

    No session and no acting principal: the caller is a *provider*, proven by an
    HMAC signature over the raw body (`X-TAIG-Signature`) and a timestamp
    (`X-TAIG-Timestamp`) inside a small window, against the secret the operator
    enrolled in `webhook.<provider_id>.signing_secret`. An unconfigured provider
    or a bad/stale signature is refused (`401`), an unknown code is `400`, and a
    re-sent registration is a truthful `200` `duplicate` (providers retry). Only
    `accepted` records a `referral_event`; the delivery itself is recorded either
    way. Never grants, never verifies -- `is_authorisation: False`.
    """
    from providers.webhooks import WebhookService

    raw = await request.body()
    signature = request.headers.get("X-TAIG-Signature", "")
    ts_header = request.headers.get("X-TAIG-Timestamp", "")
    try:
        timestamp = int(ts_header) if str(ts_header).strip() else None
    except (TypeError, ValueError):
        timestamp = None

    try:
        result = WebhookService().deliver(
            provider_id, body=raw, signature=signature, timestamp=timestamp)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the webhook delivery registry could not be written",
            "error": str(exc)})

    reason = result.get("reason")
    if result.get("ok"):
        status_code = 200
    elif reason == "duplicate":
        status_code = 200
    elif reason in ("unknown_provider", "no_signing_secret", "bad_signature",
                    "missing_signature", "stale_timestamp"):
        status_code = 401
    elif reason == "store_unavailable":
        status_code = 503
    else:
        status_code = 400
    if status_code != 200:
        return JSONResponse(status_code=status_code, content=result)
    return result


@app.post("/webhooks/fortraders/affiliate-entitlement")
async def fortraders_affiliate_entitlement_webhook(
        request: Request) -> Dict[str, Any]:
    """Grant a catalogued service after a locally verified first commission.

    The collector proves its identity with the provider's vault-backed HMAC
    secret. A claimed customer mapping and a positive first-purchase commission
    are required; this route never grants trade permission.
    """
    from providers.fortraders_affiliate_entitlements import (
        ForTradersAffiliateEntitlementService,
    )

    raw_buffer = bytearray()
    async for chunk in request.stream():
        if len(raw_buffer) + len(chunk) > 65536:
            return JSONResponse(status_code=413, content={
                "ok": False, "status": "rejected",
                "reason": "body_too_large", "is_authorisation": False})
        raw_buffer.extend(chunk)
    raw = bytes(raw_buffer)
    timestamp_header = request.headers.get("X-FT-Timestamp", "")
    try:
        timestamp = int(timestamp_header) if timestamp_header.strip() else None
    except ValueError:
        timestamp = None
    try:
        status_code, result = ForTradersAffiliateEntitlementService().deliver(
            body=raw,
            signature=request.headers.get("X-FT-Signature", ""),
            timestamp=timestamp,
            event_name=request.headers.get("X-FT-Event", ""),
            idempotency_key=request.headers.get("Idempotency-Key", ""),
        )
    except Exception:
        log.exception("ForTraders affiliate entitlement delivery failed")
        return JSONResponse(status_code=503, content={
            "ok": False, "status": "rejected",
            "reason": "entitlement_service_unavailable",
            "is_authorisation": False})
    if status_code != 200:
        return JSONResponse(status_code=status_code, content=result)
    return result


# ---------------------------------------------------------------------------
# Evidence Plane (row 746, P1 slice)
# ---------------------------------------------------------------------------


@app.post("/evidence/intake")
def evidence_intake(payload: Optional[Dict] = None) -> Dict:
    """The normalized external-evidence intake seam (row 746).

    n8n -- or any channel -- is the delivery arm of the Research &
    Market Intelligence Factory; it NEVER writes the database, it POSTs here.
    This route accepts either an already-normalised evidence payload (with its
    `source_kind`), or a `{kind, raw}` bundle it normalises through
    `providers.sources`. Same inbound matter with the same digest returns the
    stored row with ``is_new=False`` (idempotent de-duplication). External
    kinds arrive at trust level 1 (external evidence); an `internal` idea at
    level 0. Evidence is institutional knowledge: it never grants or reads a
    trade permission (`is_authorisation: False`). Normalized FX/Crypto bars
    use the typed `/research/market-data/intake` seam, and existing cached
    MarketPlane bars use `/research/market-data/capture`; both apply source
    registry coverage checks before writing to this same plane.

    Intake writes the durable evidence plane and carries the same
    `CAN_MANAGE_RISK` gate as its `classify`/`trust` siblings and the typed
    market-data intake seam: an entitled channel may ingest, a FREE principal
    may not fill the institutional knowledge store.
    """
    from research.evidence_plane import EvidencePlaneService
    from providers.sources import normalize

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to intake evidence; "
                       "create a user first")})
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    if payload.get("source_kind"):
        normalized = payload
    else:
        kind = str(payload.get("kind") or "").strip()
        raw = payload.get("raw")
        if not kind or raw is None:
            return JSONResponse(status_code=400, content={
                "ok": False, "reason": "invalid_intake",
                "detail": ("intake needs either a normalised evidence payload "
                           "with source_kind, or {kind, raw} to normalise")})
        try:
            normalized = normalize(kind, raw)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={
                "ok": False, "reason": "invalid_intake", "detail": str(exc)})
    if (str(normalized.get("source_kind") or "").strip() == "market"
            and "market_data" in normalized):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_intake",
            "detail": ("market bar payloads must use "
                       "/research/market-data/intake so source coverage is "
                       "checked and bars are validated")})
    content_hash = str(normalized.get("payload_hash") or "").strip() or None
    if not content_hash:
        content_hash = str(payload.get("content_hash") or "").strip() or None
    if not content_hash:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_intake",
            "detail": ("intake needs a de-duplication key: the normalised "
                       "payload_hash, or an explicit content_hash")})
    try:
        evidence = EvidencePlaneService().ingest(
            source_kind=str(normalized.get("source_kind") or "").strip(),
            external_id=str(normalized.get("external_id") or "").strip(),
            source_uri=str(normalized.get("source_uri") or "").strip(),
            topic=str(normalized.get("topic") or "").strip(),
            headline=str(normalized.get("headline") or "").strip(),
            payload=normalized, content_hash=content_hash,
            relevance=normalized.get("relevance"),
            confidence=normalized.get("confidence"),
            source_quality=normalized.get("source_quality"),
            markets=normalized.get("markets"),
            timeframes=normalized.get("timeframes"),
            regimes=normalized.get("regimes"),
            hypothesis=str(normalized.get("hypothesis") or "").strip(),
            partner_id=str(normalized.get("partner_id")
                           or payload.get("partner_id") or "").strip(),
            note=str(normalized.get("note") or "").strip())
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_intake", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the evidence plane could not be written",
            "error": str(exc)})
    return {"ok": True, "evidence": evidence,
            "is_new": evidence.get("is_new", False),
            "action": "intaken", "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/evidence/{evidence_id}/classify")
def evidence_classify(evidence_id: str,
                      payload: Optional[Dict] = None) -> Dict:
    """Attach the structured reading of an evidence row.

    relevance/confidence/source_quality plus markets/timeframes/regimes/
    hypothesis. Omitted fields stay untouched; "no context reported" must be
    written explicitly as empty lists/string -- an absence is never a zero.
    Classification is institutional context, never trading authority.
    """
    from research.evidence_plane import EvidencePlaneService

    actor = _acting_actor()
    _guard(Entitlement.CAN_MANAGE_RISK)
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to classify evidence; "
                       "create a user first")})
    payload = payload or {}
    try:
        svc = EvidencePlaneService()
        if svc.get(evidence_id) is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "evidence_id": evidence_id,
                "reason": "unknown_evidence",
                "detail": "no such evidence row"})
        evidence = svc.classify(
            evidence_id,
            relevance=payload.get("relevance"),
            confidence=payload.get("confidence"),
            source_quality=payload.get("source_quality"),
            markets=payload.get("markets"),
            timeframes=payload.get("timeframes"),
            regimes=payload.get("regimes"),
            hypothesis=payload.get("hypothesis"))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_classify", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the evidence plane could not be classified",
            "error": str(exc)})
    return {"ok": True, "evidence": evidence, "action": "classified",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/evidence/{evidence_id}/trust")
def evidence_advance_trust(evidence_id: str,
                           payload: Optional[Dict] = None) -> Dict:
    """Move a claim UP the 0..9 trust ladder (monotonic, row 746).

    A backtested claim does not become an idea again: downward moves are
    refused (400). Each level labels *evidence about the evidence*; no level
    ever converts a row into trading authority.
    """
    from research.evidence_plane import EvidencePlaneService

    actor = _acting_actor()
    _guard(Entitlement.CAN_MANAGE_RISK)
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to advance trust; "
                       "create a user first")})
    payload = payload or {}
    level = payload.get("level")
    if not isinstance(level, int) or isinstance(level, bool):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_trust",
            "detail": "trust advance needs an integer level 0..9"})
    try:
        svc = EvidencePlaneService()
        if svc.get(evidence_id) is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "evidence_id": evidence_id,
                "reason": "unknown_evidence",
                "detail": "no such evidence row"})
        evidence = svc.advance_trust(evidence_id, level)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_trust", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the evidence plane could not be advanced",
            "error": str(exc)})
    return {"ok": True, "evidence": evidence, "action": "trust_moved",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/evidence")
def list_evidence(source_kind: str = "", topic: str = "",
                  market: str = "", regime: str = "",
                  partner_id: str = "",
                  min_trust: Optional[int] = None,
                  limit: int = 10_000) -> Dict:
    """List evidence rows, filtered. Institutional knowledge, never a signal
    of permission (`is_authorisation: False` ride on every row)."""
    from research.evidence_plane import EvidencePlaneService

    from persistence.repositories_accounts import KNOWN_SOURCE_KINDS

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to read evidence; "
                       "create a user first")})
    if source_kind and source_kind not in KNOWN_SOURCE_KINDS:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_filter",
            "detail": f"unknown source_kind {source_kind!r}"})
    if min_trust is not None and not (0 <= min_trust <= 9):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_filter",
            "detail": "min_trust must be in 0..9"})
    try:
        rows = EvidencePlaneService().list_all(
            source_kind=source_kind, topic=topic, market=market,
            regime=regime, partner_id=partner_id, min_trust=min_trust,
            limit=limit)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the evidence plane could not be read",
            "error": str(exc)})
    return {"ok": True, "evidence": rows, "count": len(rows),
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/evidence/{evidence_id}")
def get_evidence(evidence_id: str) -> Dict:
    """Read one evidence row, or a distinct 404."""
    from research.evidence_plane import EvidencePlaneService

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to read evidence; "
                       "create a user first")})
    try:
        row = EvidencePlaneService().get(evidence_id)
        if row is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "evidence_id": evidence_id,
                "reason": "unknown_evidence", "detail": "no such evidence row"})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the evidence plane could not be read",
            "error": str(exc)})
    return {"ok": True, "evidence": row, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/trust")
def research_trust_surface() -> Dict:
    """The ladder's live state: per-source and per-level buckets plus the
    labels. A research overview, never an authority."""
    from research.evidence_plane import EvidencePlaneService

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to read the trust surface; "
                       "create a user first")})
    try:
        summary = EvidencePlaneService().summary()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the trust surface could not be read",
            "error": str(exc)})
    return {"ok": True, "trust": summary, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# External delivery seams (row 747, P2; SSRN/News join in row 750): the
# webhook URLs fix the source family, so n8n hands over raw-shaped items and
# cannot mislabel one family as another. Every delivery returns a receipt, not
# a list of exceptions.
# ---------------------------------------------------------------------------


def _evidence_webhook_provider_id(kind: str) -> str:
    """Reserved provider id for one evidence seam's signing secret."""
    if str(kind or "").strip().lower() not in EVIDENCE_WEBHOOK_KINDS:
        raise ValueError(f"unknown evidence webhook kind: {kind!r}")
    return f"evidence-{kind}"


def _evidence_webhook_slot(kind: str) -> str:
    from core.secrets_vault import webhook_slot

    return webhook_slot(_evidence_webhook_provider_id(kind))


def _verify_evidence_webhook(request: Request, raw: bytes, kind: str):
    """Authenticate one external evidence delivery, or return a refusal.

    The signature covers the raw bytes and a fresh timestamp, using the same
    scheme as partner webhooks but a reserved per-seam signing slot. A missing
    secret is a setup failure (503), not permission to accept an unsigned body;
    a bad/stale signature is a 401. No evidence is written before this passes.
    """
    from core.secrets_vault import vault
    from providers.webhooks import verify_signature

    slot = _evidence_webhook_slot(kind)
    secret = vault.resolve(slot)
    if not secret:
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "webhook_secret_missing",
            "detail": (f"no signing secret is enrolled for {kind!r} evidence; "
                       f"enroll {slot} before delivering"),
            "slot": slot})
    signature = request.headers.get(EVIDENCE_WEBHOOK_SIGNATURE_HEADER, "")
    timestamp_raw = request.headers.get(EVIDENCE_WEBHOOK_TIMESTAMP_HEADER, "")
    if not signature or not timestamp_raw:
        missing = ("signature" if not signature else "timestamp")
        return JSONResponse(status_code=401, content={
            "ok": False, "reason": "missing_signature",
            "detail": (f"a {kind} evidence delivery needs "
                       f"{EVIDENCE_WEBHOOK_SIGNATURE_HEADER} and "
                       f"{EVIDENCE_WEBHOOK_TIMESTAMP_HEADER}; missing {missing}")})
    try:
        timestamp = int(timestamp_raw)
    except (TypeError, ValueError):
        return JSONResponse(status_code=401, content={
            "ok": False, "reason": "invalid_timestamp",
            "detail": "the webhook timestamp must be a unix timestamp in seconds"})
    reason = verify_signature(secret, timestamp=timestamp, body=raw,
                              signature=signature)
    if reason:
        return JSONResponse(status_code=401, content={
            "ok": False, "reason": reason,
            "detail": f"the {kind} evidence delivery failed signature verification"})
    return None


def _parse_evidence_webhook_body(raw: bytes, kind: str, label: str):
    """Decode an already-authenticated body with the same shape contract as before."""
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_delivery",
            "detail": f"the {label} webhook body is not valid JSON"})


def _deliver_webhook(payload: Any, *, kind: str, label: str,
                     request: Optional[Request] = None):
    """Run one webhook body through the EvidenceIntakeBus and return its receipt.

    A dict is one raw item; a list is a burst. The response is the delivery
    receipt (accepted / duplicates / rejected per item) with
    `is_authorisation: False`, and bad shapes are refused before the bus runs
    (400), a missing acting principal is 409, and an unreachable store is 503.

    A delivery that carries `X-TAIG-Event` also claims that id in a durable,
    cross-worker store before the bus runs: a redelivery is refused as one
    delivery-level duplicate even if a benign body change would have produced a
    fresh content hash. The id arrives on an already-signed body, so it is not
    independently trusted. Without the header the existing per-item content-hash
    dedupe is unchanged, and the receipt shape is identical in both cases.
    """
    from operations.bus import EvidenceIntakeBus

    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to receive {label} "
                       "deliveries; create a user first").format(label=label)})
    if payload is None:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_delivery",
            "detail": f"a {label} delivery carries a payload"})
    if isinstance(payload, dict):
        batch = [payload]
    elif isinstance(payload, list) and payload and all(
            isinstance(item, dict) for item in payload):
        batch = payload
    else:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_delivery",
            "detail": (f"the {label} webhook body is a raw {label} event or a "
                       "list of them; an empty delivery stores nothing")})

    event_id = ""
    if request is not None:
        event_id = str(
            request.headers.get(EVIDENCE_WEBHOOK_EVENT_HEADER, "") or "").strip()
    if event_id:
        try:
            from persistence.repositories_accounts import (
                EvidenceWebhookEventRepository,
            )
            claimed = EvidenceWebhookEventRepository().claim(
                f"evidence:{kind}:{event_id[:96]}", kind)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={
                "ok": False, "reason": "invalid_event_id", "detail": str(exc)})
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(status_code=503, content={
                "ok": False, "reason": "replay_store_unavailable",
                "detail": ("the evidence webhook replay guard could not be "
                           "reached; no evidence was written"),
                "error": str(exc)})
        if not claimed:
            return {
                "ok": True, "duplicate": True, "event_id": event_id,
                "reason": "duplicate event (already processed)",
                "kind": kind, "delivered_by": actor,
                "accepted": 0, "duplicates": len(batch),
                "rejected": 0, "store_unavailable": 0,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py",
            }
    try:
        receipt = EvidenceIntakeBus().deliver(batch, kind=kind,
                                              delivered_by=actor)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_delivery", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the evidence plane could not receive the delivery",
            "error": str(exc)})
    return {"ok": True, **receipt}


@app.post("/webhooks/macro")
async def webhook_macro(request: Request) -> Dict:
    """Signed raw-shaped macro-calendar seam (row 747).

    The URL pins the source kind and the signature authenticates the sender; an
    item posted here is a macro print (code, region, currency,
    actual/forecast/previous, period, datetime) and is normalised *as* a macro
    event. A payload that claims a different `source_kind` is refused
    (kind_mismatch), never silently re-read. Evidence never grants permission.
    """
    raw = await request.body()
    refusal = _verify_evidence_webhook(request, raw, "macro")
    if refusal is not None:
        return refusal
    payload = _parse_evidence_webhook_body(raw, "macro", "macro")
    if isinstance(payload, JSONResponse):
        return payload
    return _deliver_webhook(payload, kind="macro", label="macro",
                            request=request)


@app.post("/webhooks/sentiment")
async def webhook_sentiment(request: Request) -> Dict:
    """Signed raw-shaped sentiment seam (row 747).

    An item posted here is a sentiment snapshot (market, datetime, optional
    numeric components and an optional composite). A missing composite is kept
    missing -- fusing components is a research decision, not a webhook's job.
    Evidence never grants a trade permission.
    """
    raw = await request.body()
    refusal = _verify_evidence_webhook(request, raw, "sentiment")
    if refusal is not None:
        return refusal
    payload = _parse_evidence_webhook_body(raw, "sentiment", "sentiment")
    if isinstance(payload, JSONResponse):
        return payload
    return _deliver_webhook(payload, kind="sentiment", label="sentiment",
                            request=request)


@app.post("/webhooks/ssrn")
async def webhook_ssrn(request: Request) -> Dict:
    """Signed raw-shaped SSRN seam (row 750).

    An item posted here is an SSRN paper and is normalised *as* an SSRN paper;
    a payload claiming another `source_kind` is refused (kind_mismatch).
    Evidence enters the plane, never a Strategy or a trade permission.
    """
    raw = await request.body()
    refusal = _verify_evidence_webhook(request, raw, "ssrn")
    if refusal is not None:
        return refusal
    payload = _parse_evidence_webhook_body(raw, "ssrn", "ssrn")
    if isinstance(payload, JSONResponse):
        return payload
    return _deliver_webhook(payload, kind="ssrn", label="ssrn",
                            request=request)


@app.post("/webhooks/news")
async def webhook_news(request: Request) -> Dict:
    """Signed raw-shaped news seam (row 750).

    An item posted here is a news article and is normalised *as* news; a story
    is not a hypothesis, and only the publisher's own summary becomes one.
    Evidence never grants a trade permission.
    """
    raw = await request.body()
    refusal = _verify_evidence_webhook(request, raw, "news")
    if refusal is not None:
        return refusal
    payload = _parse_evidence_webhook_body(raw, "news", "news")
    if isinstance(payload, JSONResponse):
        return payload
    return _deliver_webhook(payload, kind="news", label="news",
                            request=request)


# ---------------------------------------------------------------------------
# Research Knowledge Factory (row 748, P3): the package objects a research
# mission returns into the canonical core. A package may only cite existing
# evidence, and nothing here grants or reads a trade permission.
# ---------------------------------------------------------------------------


def _research_factory():
    from research.knowledge import ResearchKnowledgeFactory
    return ResearchKnowledgeFactory()


def _guard_factory(actor: Optional[str]):
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": ("no acting principal exists to use the research "
                       "factory; create a user first")})
    return None


@app.post("/research/packages")
def research_record_package(payload: Optional[Dict] = None) -> Dict:
    """Record a Research Knowledge Factory package (row 748).

    The lineage rule is load-bearing: every cited `evidence_ids` entry must
    name an evidence row that already exists, or the package is refused
    (fail-closed -- a knowledge entry is never fabricated from thin air). The
    response carries the resolved evidence lineage and `backed_trust` (the
    highest ladder among the cited evidence); evidence maturity lives on the
    evidence, never on the package.
    """
    factory = _research_factory()
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    try:
        package = factory.record_package(
            title=payload.get("title", ""),
            evidence_ids=payload.get("evidence_ids") or [],
            hypothesis=payload.get("hypothesis", ""),
            method=payload.get("method", ""),
            limits=payload.get("limits", ""),
            note=payload.get("note", ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_package", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research factory could not be written",
            "error": str(exc)})
    return {"ok": True, "package": package, "action": "recorded",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/packages")
def research_list_packages(status: str = "", evidence_id: str = "") -> Dict:
    """List recorded research packages; filter by status or citing evidence."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        rows = _research_factory().list_all(status=status,
                                            evidence_id=evidence_id)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_filter", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research factory could not be read",
            "error": str(exc)})
    return {"ok": True, "count": len(rows), "packages": rows,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/research/packages/{package_id}")
def research_get_package(package_id: str) -> Dict:
    """Read one research package, or a distinct 404."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        package = _research_factory().get(package_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research factory could not be read",
            "error": str(exc)})
    if package is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "package_id": package_id,
            "reason": "unknown_package", "detail": "no such research package"})
    return {"ok": True, "package": package, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/knowledge")
def research_knowledge_surface() -> Dict:
    """The factory's summary: per-status buckets and citation coverage."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        summary = _research_factory().summary()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research factory could not be read",
            "error": str(exc)})
    return {"ok": True, "knowledge": summary, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/growth")
def research_growth_surface() -> Dict:
    """Evidence-Backed Growth compliance surface (row 748).

    Reports ONLY what exists: per source family, how many evidence rows and
    how many packages reference it, and whether it is content-ready (at least
    one evidence row AND one package citing that family). No evidence, no
    package -- never papered over with an invented demand number.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        growth = _research_factory().growth()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the growth surface could not be read",
            "error": str(exc)})
    return {"ok": True, "growth": growth, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# RMI Factory -- formal source registry + scored research queue (row 749,
# RMI-01). The AI does NOT pick at random what to research: sources are
# registered and the lab works the queue top-down. Neither surface grants or
# reads a trade permission.
# ---------------------------------------------------------------------------


def _research_sources_service():
    from research.sources.registry import SourceRegistryService
    return SourceRegistryService()


def _research_partners_service():
    from research.sources.partners import PartnerService
    return PartnerService()


def _research_queue_service():
    from research.queue.research_queue import ResearchQueueService
    return ResearchQueueService()


def _okx_equity_market_data():
    from research.equities.okx import OKXPublicMarketData
    return OKXPublicMarketData()


@app.get("/research/equities/okx/instruments")
def research_okx_equity_instruments() -> Dict:
    """List live OKX X-stock spot instruments for research-only inspection."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    from research.equities.okx import OkxMarketDataError
    try:
        instruments = _okx_equity_market_data().list_instruments()
    except OkxMarketDataError:
        log.exception("OKX public equity instrument list failed")
        return JSONResponse(status_code=502, content={
            "ok": False, "reason": "provider_unavailable",
            "detail": "OKX public instrument data is unavailable"})
    return {
        "ok": True,
        "count": len(instruments),
        "instruments": instruments,
        "provider": "OKX public market API",
        "read_only": True,
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.get("/research/equities/okx/candles")
def research_okx_equity_candles(
    inst_id: str,
    timeframe: str = "D1",
    limit: int = 100,
) -> Dict:
    """Read confirmed OKX candles without publishing them to the live plane."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    from research.equities.okx import OkxMarketDataError
    try:
        window = _okx_equity_market_data().fetch_window(
            inst_id, timeframe=timeframe.upper(), limit=limit)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_market_request",
            "detail": str(exc)})
    except OkxMarketDataError:
        log.exception("OKX public equity candles failed")
        return JSONResponse(status_code=502, content={
            "ok": False, "reason": "provider_unavailable",
            "detail": "OKX public candle data is unavailable"})
    return {
        "ok": True,
        "market_id": inst_id.strip().upper(),
        "window": window.as_dict(),
        "read_only": True,
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.get("/research/equities/okx/daily-validation")
def research_okx_equity_daily_validation(
    inst_id: str,
    limit: int = 60,
) -> Dict:
    """Return a reproducible UTC-D1 integrity report for research only."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    from research.equities.daily_validation import validate_okx_daily_window
    from research.equities.okx import OkxMarketDataError
    try:
        window = _okx_equity_market_data().fetch_window(
            inst_id, timeframe="D1", limit=limit)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_market_request",
            "detail": str(exc)})
    except OkxMarketDataError:
        log.exception("OKX public equity daily-validation data failed")
        return JSONResponse(status_code=502, content={
            "ok": False, "reason": "provider_unavailable",
            "detail": "OKX public daily market data is unavailable"})
    try:
        validation = validate_okx_daily_window(inst_id, window)
    except (ValueError, OverflowError, OSError):
        log.exception("OKX public equity daily data failed integrity checks")
        return JSONResponse(status_code=502, content={
            "ok": False, "reason": "provider_data_invalid",
            "detail": "OKX public daily market data failed integrity checks"})
    return {
        "ok": True,
        "market_id": inst_id.strip().upper(),
        "window": window.as_dict(),
        "validation": validation,
        "read_only": True,
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.post("/research/equities/okx/daily-capture")
def research_okx_equity_daily_capture(
    inst_id: str,
    limit: int = 60,
) -> Dict:
    """Fetch and persist a validated OKX D1 window as research evidence only."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)

    clean_market_id = str(inst_id or "").strip().upper()
    source_id = "okx-xstocks-public"
    try:
        source = _research_sources_service().get(source_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the source registry could not be read",
            "error": str(exc)})
    if source is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "reason": "unknown_source",
            "detail": "daily capture requires a registered OKX source"})
    if source.get("status") != "active":
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "source_inactive",
            "detail": "daily capture requires an active registered source"})
    if (source.get("kind") != "market"
            or source.get("source_type") != "tokenized_equity"):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_market_source",
            "detail": "source must be a tokenized-equity market source"})
    registered_markets = {
        str(value).strip().upper() for value in (source.get("markets") or [])
    }
    if clean_market_id not in registered_markets:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "unregistered_market",
            "detail": "market ID is not covered by the registered source"})

    from research.equities.daily_validation import (
        OKX_DAILY_EVIDENCE_TOPIC,
        validate_okx_daily_window,
    )
    from research.equities.okx import OkxMarketDataError
    try:
        window = _okx_equity_market_data().fetch_window(
            clean_market_id, timeframe="D1", limit=limit)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_market_request",
            "detail": str(exc)})
    except OkxMarketDataError:
        log.exception("OKX public equity daily-capture data failed")
        return JSONResponse(status_code=502, content={
            "ok": False, "reason": "provider_unavailable",
            "detail": "OKX public daily market data is unavailable"})

    try:
        validation = validate_okx_daily_window(clean_market_id, window)
    except (ValueError, OverflowError, OSError):
        log.exception("OKX public equity daily-capture data failed integrity checks")
        return JSONResponse(status_code=502, content={
            "ok": False, "reason": "provider_data_invalid",
            "detail": "OKX public daily market data failed integrity checks"})

    market_data = {
        "market_id": clean_market_id,
        "validation": validation,
        "window": window.as_dict(),
    }
    try:
        from research.evidence_plane import EvidencePlaneService
        evidence = EvidencePlaneService().ingest(
            source_kind="market",
            external_id=(f"{source_id}:{clean_market_id}:D1:"
                         f"{window.data_as_of:.0f}"),
            source_uri=window.source_uri,
            topic=OKX_DAILY_EVIDENCE_TOPIC,
            headline=f"{clean_market_id} D1 research window",
            payload=market_data,
            content_hash=validation["content_hash"],
            markets=[clean_market_id],
            timeframes=["D1"],
            partner_id=source.get("partner_id", ""),
            note=(f"registered_source_id={source_id}; "
                  "instrument_type=tokenized_equity; "
                  "strategy_performance_validated=false"),
            market_data=market_data,
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_market_evidence",
            "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        log.exception("OKX daily research evidence could not be stored")
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the Evidence Plane could not store daily market data",
            "error": str(exc)})

    return {
        "ok": True,
        "market_id": clean_market_id,
        "validation": validation,
        "evidence": evidence,
        "is_new": evidence.get("is_new", False),
        "action": "captured",
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.post("/research/sources")
def research_register_source(payload: Optional[Dict] = None) -> Dict:
    """Register one RMI source in the formal source ledger (row 749).

    A source enters the ledger with a canonical slug, a supported
    `source_type` (including `fx`, `crypto`, and `tokenized_equity`), the plane
    family it feeds (`kind`) and a provider; unknown type/kind/status/cost, a
    malformed slug and a duplicate source_id are refused (400). The registry
    is reference data -- never a permission.
    """
    service = _research_sources_service()
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    try:
        source = service.register(
            source_id=payload.get("source_id", ""),
            source_type=payload.get("source_type", ""),
            provider=payload.get("provider", ""),
            kind=payload.get("kind", ""),
            url_or_feed=payload.get("url_or_feed", ""),
            frequency=payload.get("frequency", ""),
            markets=payload.get("markets"),
            topics=payload.get("topics"),
            reliability=payload.get("reliability", 0.0),
            cost=payload.get("cost", "free"),
            license=payload.get("license", ""),
            status=payload.get("status", "active"),
            partner_id=payload.get("partner_id", ""),
            note=payload.get("note", ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_source", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the source registry could not be written",
            "error": str(exc)})
    return {"ok": True, "source": source, "action": "registered",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/sources")
def research_list_sources(source_type: str = "", kind: str = "",
                          status: str = "") -> Dict:
    """List the registered sources; filter by type, kind or status."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        rows = _research_sources_service().list_all(
            source_type=source_type, kind=kind, status=status)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_filter", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the source registry could not be read",
            "error": str(exc)})
    return {"ok": True, "count": len(rows), "sources": rows,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/research/sources/{source_id}")
def research_get_source(source_id: str) -> Dict:
    """Read one registered source, or a distinct 404."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        source = _research_sources_service().get(source_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the source registry could not be read",
            "error": str(exc)})
    if source is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "source_id": source_id,
            "reason": "unknown_source", "detail": "no such registered source"})
    return {"ok": True, "source": source, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


class _MarketEvidenceIntakeError(Exception):
    def __init__(self, status_code: int, reason: str, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.reason = reason
        self.detail = detail


def _registered_market_source(source_id: str, market_type: str,
                              symbol: str) -> Tuple[Dict[str, Any], str, str]:
    try:
        source = _research_sources_service().get(source_id)
    except Exception as exc:  # noqa: BLE001
        raise _MarketEvidenceIntakeError(
            503, "store_unavailable",
            "the source registry could not be read") from exc
    if source is None:
        raise _MarketEvidenceIntakeError(
            404, "unknown_source",
            "market data requires a registered source")
    if source.get("status") != "active":
        raise _MarketEvidenceIntakeError(
            409, "source_inactive",
            "market data requires an active registered source")
    registered_type = str(source.get("source_type") or "").strip().lower()
    if source.get("kind") != "market" or registered_type not in ("fx", "crypto"):
        raise _MarketEvidenceIntakeError(
            400, "invalid_market_source",
            "source must be an FX or Crypto source in the market family")
    if market_type and market_type.strip().lower() != registered_type:
        raise _MarketEvidenceIntakeError(
            400, "market_type_mismatch",
            "market_type must match the registered source")
    clean_symbol = str(symbol or "").strip().upper()
    symbol_key = clean_symbol.replace("/", "").replace("-", "")
    registered_symbols = {
        str(value).strip().upper().replace("/", "").replace("-", "")
        for value in (source.get("markets") or [])
    }
    if not symbol_key or symbol_key not in registered_symbols:
        raise _MarketEvidenceIntakeError(
            400, "unregistered_market",
            "symbol is not covered by the registered source")
    return source, registered_type, clean_symbol


def _persist_market_window(source: Dict[str, Any],
                           window: ResearchMarketWindow,
                           market_plane: Optional[Dict[str, Any]] = None
                           ) -> Dict[str, Any]:
    from research.evidence_plane import EvidencePlaneService
    from research.market_data import market_payload_hash

    evidence_payload = window.evidence_payload()
    if market_plane is not None:
        evidence_payload["market_plane"] = market_plane
    note = (f"registered_source_id={window.source_id}; "
            f"market_type={window.market_type}; bars={len(window.bars)}")
    if market_plane is not None:
        note += (f"; market_plane_source={market_plane['source']}; "
                 f"market_plane_version={market_plane['version']}")
    try:
        return EvidencePlaneService().ingest(
            source_kind="market",
            external_id=(f"{window.source_id}:{window.symbol}:"
                         f"{window.timeframe}:{window.data_as_of:.3f}"),
            source_uri=window.source_uri,
            topic="market_window",
            headline=(f"{window.symbol} {window.timeframe} market window"),
            payload=evidence_payload,
            content_hash=market_payload_hash(evidence_payload),
            markets=[window.symbol],
            timeframes=[window.timeframe],
            partner_id=source.get("partner_id", ""),
            note=note,
            market_data=evidence_payload,
        )
    except ValueError as exc:
        raise _MarketEvidenceIntakeError(
            400, "invalid_market_data", str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise _MarketEvidenceIntakeError(
            503, "store_unavailable",
            "the Evidence Plane could not store market data") from exc


@app.post("/research/market-data/intake")
def research_market_data_intake(payload: Optional[Dict] = None) -> Dict:
    """Persist a bounded FX/Crypto bar window from an active registered source.

    The caller supplies already-fetched normalized bars. This seam performs no
    network fetch and does not publish to MarketPlane or any execution path.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    source_id = str(payload.get("source_id") or "").strip()
    try:
        source, market_type, symbol = _registered_market_source(
            source_id, str(payload.get("market_type") or ""),
            str(payload.get("symbol") or ""))
        from research.market_data import normalize_market_bars
        window = normalize_market_bars(
            source_id=source_id,
            market_type=market_type,
            provider=source.get("provider", ""),
            source_uri=source.get("url_or_feed", ""),
            symbol=symbol,
            timeframe=payload.get("timeframe", ""),
            fetched_at=payload.get("fetched_at"),
            bars=payload.get("bars"),
        )
        evidence = _persist_market_window(source, window)
    except _MarketEvidenceIntakeError as exc:
        content = {"ok": False, "reason": exc.reason, "detail": exc.detail}
        if exc.status_code == 503 and exc.__cause__ is not None:
            content["error"] = str(exc.__cause__)
        return JSONResponse(status_code=exc.status_code, content=content)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_market_data", "detail": str(exc)})
    return {"ok": True, "evidence": evidence,
            "is_new": evidence.get("is_new", False),
            "action": "intaken", "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/research/market-data/capture")
def research_market_data_capture(payload: Optional[Dict] = None) -> Dict:
    """Capture existing MarketPlane bars without triggering a feed pull."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    source_id = str(payload.get("source_id") or "").strip()
    timeframe = str(payload.get("timeframe") or "").strip()
    try:
        source, market_type, symbol = _registered_market_source(
            source_id, "", str(payload.get("symbol") or ""))
        from core.market_plane import is_known_timeframe
        if not is_known_timeframe(timeframe):
            raise ValueError(f"unsupported timeframe {timeframe!r}")

        from core.market_plane import market_plane
        read = market_plane.read(
            symbol, timeframe, count=500, allow_pull=False)
        if not read.candles:
            raise _MarketEvidenceIntakeError(
                409, "market_data_unavailable",
                "MarketPlane has no cached bars for this symbol and timeframe")
        if not read.source:
            raise _MarketEvidenceIntakeError(
                409, "market_provenance_unavailable",
                "MarketPlane bars have no source provenance")

        from research.market_data import normalize_market_bars
        window = normalize_market_bars(
            source_id=source_id,
            market_type=market_type,
            provider=source.get("provider", ""),
            source_uri=source.get("url_or_feed", ""),
            symbol=symbol,
            timeframe=timeframe,
            fetched_at=read.read_at,
            bars=[{
                "time": bar.time,
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "volume": bar.volume,
                "tick_volume": bar.tick_volume,
            } for bar in read.candles],
        )
        evidence = _persist_market_window(
            source, window,
            market_plane={
                "source": read.source,
                "version": read.version,
                "read_at": read.read_at,
                "freshness": read.freshness,
            })
    except _MarketEvidenceIntakeError as exc:
        content = {"ok": False, "reason": exc.reason, "detail": exc.detail}
        if exc.status_code == 503 and exc.__cause__ is not None:
            content["error"] = str(exc.__cause__)
        return JSONResponse(status_code=exc.status_code, content=content)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_market_data", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "market_data_unavailable",
            "detail": "MarketPlane could not provide a canonical read",
            "error": str(exc)})
    return {"ok": True, "evidence": evidence,
            "is_new": evidence.get("is_new", False),
            "action": "captured", "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/research/market-data/{evidence_id}/analysis")
def research_market_evidence_analysis(evidence_id: str) -> Dict:
    """Return reproducible descriptives for stored market evidence, never bars."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        from research.evidence_plane import EvidencePlaneService
        evidence = EvidencePlaneService().get(evidence_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the Evidence Plane could not be read",
            "error": str(exc)})
    if evidence is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "evidence_id": evidence_id,
            "reason": "unknown_evidence",
            "detail": "no such evidence row"})
    market_data = evidence.get("market_data")
    if (evidence.get("source_kind") != "market"
            or not isinstance(market_data, dict)):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "market_context_unavailable",
            "detail": "the referenced evidence has no stored market bars"})
    is_daily_equity = (
        "market_id" in market_data or "window" in market_data)
    has_market_bars = (
        isinstance(market_data.get("bars"), list)
        and bool(market_data["bars"]))
    if not is_daily_equity and not has_market_bars:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "market_context_unavailable",
            "detail": "the referenced evidence has no stored market bars"})
    try:
        if is_daily_equity:
            from research.equities.daily_analysis import (
                summarize_okx_daily_evidence,
            )
            analysis = summarize_okx_daily_evidence(
                market_data, evidence.get("content_hash"))
        else:
            from research.market_data import (
                normalize_market_bars,
                summarize_market_window,
            )
            window = normalize_market_bars(
                source_id=market_data.get("source_id"),
                market_type=market_data.get("market_type"),
                provider=market_data.get("provider"),
                source_uri=market_data.get("source_uri"),
                symbol=market_data.get("symbol"),
                timeframe=market_data.get("timeframe"),
                fetched_at=market_data.get("fetched_at"),
                bars=market_data["bars"],
            )
            analysis = summarize_market_window(window)
    except (OSError, OverflowError, TypeError, ValueError):
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "market_data_invalid",
            "detail": "stored market data failed validation"})
    analysis["evidence_id"] = evidence_id
    analysis["evidence_content_hash"] = evidence.get("content_hash")
    return {
        "ok": True,
        "analysis": analysis,
        "read_only": True,
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.post("/research/sources/{source_id}/sync")
def research_mark_source_synced(source_id: str) -> Dict:
    """Mark a source as just synced (an ingestion run reported in)."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    try:
        source = _research_sources_service().mark_synced(source_id)
    except ValueError as exc:
        return JSONResponse(status_code=404, content={
            "ok": False, "source_id": source_id,
            "reason": "unknown_source", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the source registry could not be updated",
            "error": str(exc)})
    return {"ok": True, "source": source, "action": "synced",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/partners")
def research_register_partner(payload: Optional[Dict] = None) -> Dict:
    """Register one external evidence partner (S9 ecosystem).

    A partner is the accountable identity behind a stream of external matter:
    a canonical slug, a name, one of the `kind` families and a lifecycle
    `status`. Unknown kind/status, a malformed slug and a duplicate partner_id
    are refused (400). Governed onboarding -- the operator is authenticated.
    A partner is a knowledge provider, never a permission.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    try:
        partner = _research_partners_service().register(
            partner_id=payload.get("partner_id", ""),
            name=payload.get("name", ""),
            kind=payload.get("kind", ""),
            status=payload.get("status", "active"),
            contact=payload.get("contact", ""),
            homepage=payload.get("homepage", ""),
            note=payload.get("note", ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_partner", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the partner registry could not be written",
            "error": str(exc)})
    return {"ok": True, "partner": partner, "action": "registered",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/partners/summary")
def research_partners_summary() -> Dict:
    """The partner roster's live state: totals, per-kind/per-status buckets and
    real per-partner evidence/source counts (never fabricated)."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        summary = _research_partners_service().summary()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the partner registry could not be read",
            "error": str(exc)})
    return {"ok": True, **summary, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/partners")
def research_list_partners(kind: str = "", status: str = "") -> Dict:
    """List the registered evidence partners; filter by kind or status."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        rows = _research_partners_service().list_all(kind=kind, status=status)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_filter", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the partner registry could not be read",
            "error": str(exc)})
    return {"ok": True, "count": len(rows), "partners": rows,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/research/partners/{partner_id}")
def research_get_partner(partner_id: str) -> Dict:
    """Read one registered partner, or a distinct 404."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        partner = _research_partners_service().get(partner_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the partner registry could not be read",
            "error": str(exc)})
    if partner is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "partner_id": partner_id,
            "reason": "unknown_partner", "detail": "no such registered partner"})
    return {"ok": True, "partner": partner, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/partners/{partner_id}/status")
def research_set_partner_status(partner_id: str,
                                payload: Optional[Dict] = None) -> Dict:
    """Move a partner along its lifecycle (active / suspended / retired).

    A non-active partner cannot receive new evidence attribution (attribution
    is fail-closed at the Evidence Plane).
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    try:
        partner = _research_partners_service().set_status(
            partner_id, str(payload.get("status") or ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "partner_id": partner_id,
            "reason": "invalid_partner", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the partner registry could not be updated",
            "error": str(exc)})
    return {"ok": True, "partner": partner, "action": "status_updated",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/queue")
def research_enqueue(payload: Optional[Any] = Body(None)) -> Dict:
    """Enqueue one research problem (dict) or a burst (list) into the queue.

    A dict enqueues a single scored problem and returns the stored, enriched
    item; a list returns per-candidate receipts -- one bad candidate (a missing
    problem, an out-of-range dimension, a ghost evidence id) is refused with
    its reason and never kills the rest of the burst (bus contract, row 747).
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    service = _research_queue_service()
    if isinstance(payload, list):
        try:
            return {"ok": True, **service.enqueue_batch(payload)}
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(status_code=503, content={
                "ok": False, "reason": "store_unavailable",
                "detail": "the research queue could not be written",
                "error": str(exc)})
    payload = payload or {}
    try:
        item = service.enqueue(
            problem=payload.get("problem", ""),
            expected_value=payload.get("expected_value", 0.0),
            data_availability=payload.get("data_availability", 0.0),
            research_cost=payload.get("research_cost", 0.0),
            risk=payload.get("risk", 0.0),
            novelty=payload.get("novelty", 0.0),
            reproducibility=payload.get("reproducibility", 0.0),
            market_type=payload.get("market_type", ""),
            candidate_type=payload.get("candidate_type", ""),
            symbol=payload.get("symbol", ""),
            timeframe=payload.get("timeframe", ""),
            evidence_ids=payload.get("evidence_ids"),
            note=payload.get("note", ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research queue could not be written",
            "error": str(exc)})
    return {"ok": True, "item": item, "action": "enqueued",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/queue/from-market-evidence/{evidence_id}")
def research_enqueue_from_market_evidence(
        evidence_id: str, payload: Optional[Dict] = None) -> Dict:
    """Create one operator-scored queue item grounded in stored market bars.

    The question, candidate type and all six score dimensions are explicit
    inputs. Market type, symbol and supported queue timeframe are derived from
    the referenced Evidence Plane record and cannot be supplied by the caller.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    required = (
        "problem", "candidate_type", "expected_value",
        "data_availability", "research_cost", "risk", "novelty",
        "reproducibility")
    missing = [field for field in required if field not in payload]
    if missing:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": f"required fields are missing: {', '.join(missing)}"})
    derived_fields = {"evidence_ids", "market_type", "symbol", "timeframe"}
    supplied_derived = sorted(derived_fields.intersection(payload))
    if supplied_derived:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": "evidence_ids, market_type, symbol and timeframe are "
            "derived from the evidence and must not be supplied"})
    if not isinstance(payload["problem"], str) or not payload["problem"].strip():
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": "problem must be a non-empty string"})
    if not isinstance(payload["candidate_type"], str):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": "candidate_type must be a string"})
    dimensions = required[2:]
    for field in dimensions:
        value = payload[field]
        try:
            numeric_value = float(value)
        except (OverflowError, TypeError, ValueError):
            numeric_value = math.nan
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(numeric_value)
                or not 0.0 <= numeric_value <= 1.0):
            return JSONResponse(status_code=400, content={
                "ok": False, "reason": "invalid_problem",
                "detail": f"{field} must be a finite number in 0..1"})
    if "note" in payload and not isinstance(payload["note"], str):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": "note must be a string"})

    try:
        from research.evidence_plane import EvidencePlaneService
        evidence = EvidencePlaneService().get(evidence_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the Evidence Plane could not be read",
            "error": str(exc)})
    if evidence is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "reason": "unknown_evidence",
            "detail": "the referenced evidence does not exist"})
    market_data = evidence.get("market_data")
    if (evidence.get("source_kind") != "market"
            or not isinstance(market_data, dict)
            or not isinstance(market_data.get("bars"), list)
            or not market_data["bars"]):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "market_context_unavailable",
            "detail": "the referenced evidence has no stored market bars"})
    market_type = market_data.get("market_type")
    symbol = market_data.get("symbol")
    source_timeframe = market_data.get("timeframe")
    if (market_type not in ("fx", "crypto")
            or not isinstance(symbol, str) or not symbol
            or not isinstance(source_timeframe, str)):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "market_context_unavailable",
            "detail": "the market evidence has incomplete research context"})
    queue_timeframes = {
        "M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m",
        "H1": "1h", "H4": "4h", "D1": "1d", "W1": "1w",
    }
    timeframe = queue_timeframes.get(source_timeframe.upper())
    if timeframe is None:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "unsupported_queue_timeframe",
            "detail": "the evidence timeframe is not supported by the "
            "research queue"})

    try:
        item = _research_queue_service().enqueue(
            problem=payload["problem"],
            candidate_type=payload["candidate_type"],
            market_type=market_type,
            symbol=symbol,
            timeframe=timeframe,
            evidence_ids=[evidence_id],
            note=payload.get("note", ""),
            **{field: payload[field] for field in dimensions})
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research queue could not be written",
            "error": str(exc)})
    return {"ok": True, "item": item,
            "action": "enqueued_from_market_evidence",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/queue/from-rea-observation/{job_id}/{observation_id}")
def research_enqueue_from_rea_observation(
        job_id: str, observation_id: str,
        payload: Optional[Dict] = None) -> Dict:
    """Admit a human-reviewed REA finding as one scored research problem.

    The operator supplies the research question and all six score dimensions.
    The referenced completed REA observation must have a latest
    `needs_external_research` review and linked internal trust-0 evidence.
    Missions still start only from the resulting queue item.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    required = (
        "problem", "expected_value", "data_availability", "research_cost",
        "risk", "novelty", "reproducibility")
    missing = [field for field in required if field not in payload]
    if missing:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": f"required fields are missing: {', '.join(missing)}"})
    derived_fields = {
        "evidence_ids", "origin_ref", "market_type", "candidate_type",
        "symbol", "timeframe",
    }
    supplied_derived = sorted(derived_fields.intersection(payload))
    if supplied_derived:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": "evidence and origin fields are derived from the "
            "reviewed REA observation and must not be supplied"})
    if not isinstance(payload["problem"], str) or not payload["problem"].strip():
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": "problem must be a non-empty string"})
    dimensions = required[1:]
    for field in dimensions:
        value = payload[field]
        try:
            numeric_value = float(value)
        except (OverflowError, TypeError, ValueError):
            numeric_value = math.nan
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(numeric_value)
                or not 0.0 <= numeric_value <= 1.0):
            return JSONResponse(status_code=400, content={
                "ok": False, "reason": "invalid_problem",
                "detail": f"{field} must be a finite number in 0..1"})
    if "note" in payload and not isinstance(payload["note"], str):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem",
            "detail": "note must be a string"})

    try:
        rea = _rea_service()
        job = rea.get(job_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA investigation could not be read",
            "error": str(exc)})
    if job is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "job_id": job_id, "reason": "unknown_job",
            "detail": "no such REA investigation"})
    if job.get("status") != "completed" or job.get("outcome") != "completed":
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "rea_job_not_completed",
            "detail": "only a completed REA investigation can be admitted"})
    observations = (job.get("summary") or {}).get("observations")
    observation = next(
        (item for item in observations or []
         if isinstance(item, dict)
         and item.get("observation_id") == observation_id),
        None)
    if observation is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "job_id": job_id,
            "observation_id": observation_id,
            "reason": "unknown_observation",
            "detail": "no such observation on this REA investigation"})
    reviews = observation.get("review_history")
    latest_review = reviews[-1] if isinstance(reviews, list) and reviews else None
    if (not isinstance(latest_review, dict)
            or latest_review.get("disposition") != "needs_external_research"):
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "review_required",
            "detail": "the latest human review must request external research"})

    try:
        evidence_report = rea.job_evidence(job_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the linked REA evidence could not be read",
            "error": str(exc)})
    evidence = (evidence_report or {}).get("evidence")
    if not (evidence_report and evidence_report.get("linked")
            and isinstance(evidence, dict)):
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "evidence_not_linked",
            "detail": "this REA investigation has no resolvable Evidence Plane "
            "record; run it with feed_evidence enabled before admission"})
    if (evidence.get("source_kind") != "internal"
            or evidence.get("trust_ladder") != 0):
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "invalid_rea_evidence",
            "detail": "REA admission requires its internal trust-0 evidence"})

    origin_ref = f"rea-observation:{job_id}:{observation_id}"
    note_parts = [
        f"REA observation {job_id}/{observation_id}; "
        f"review={latest_review.get('review_id', '')}",
        str(payload.get("note", "")).strip(),
    ]
    try:
        item = _research_queue_service().enqueue(
            problem=payload["problem"],
            evidence_ids=[evidence["evidence_id"]],
            origin_ref=origin_ref,
            note="; ".join(part for part in note_parts if part),
            **{field: payload[field] for field in dimensions})
    except ValueError as exc:
        from persistence.repositories_accounts import (
            ResearchQueueOriginConflict,
        )
        if isinstance(exc, ResearchQueueOriginConflict):
            return JSONResponse(status_code=409, content={
                "ok": False, "reason": "already_enqueued",
                "detail": str(exc), "item_id": exc.item_id})
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_problem", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research queue could not be written",
            "error": str(exc)})
    return {
        "ok": True, "item": item, "action": "enqueued_from_rea_observation",
        "rea_origin": {
            "job_id": job_id, "observation_id": observation_id,
            "review_id": latest_review.get("review_id", ""),
        },
        "is_authorisation": False, "trade_authority": "risk/governor.py",
    }


@app.get("/research/queue")
def research_list_queue(status: str = "") -> Dict:
    """List the scored queue top-down (highest priority first)."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        rows = _research_queue_service().list_all(status=status)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_filter", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research queue could not be read",
            "error": str(exc)})
    return {"ok": True, "count": len(rows), "items": rows, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/queue/summary")
def research_queue_summary_surface() -> Dict:
    """Queue summary: per-status counts, average queued priority, next-up."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        summary = _research_queue_service().summary()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research queue could not be read",
            "error": str(exc)})
    return {"ok": True, "queue": summary, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/queue/{item_id}")
def research_get_queue_item(item_id: str) -> Dict:
    """Read one queue item, or a distinct 404."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        item = _research_queue_service().get(item_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research queue could not be read",
            "error": str(exc)})
    if item is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "item_id": item_id,
            "reason": "unknown_queue_item", "detail": "no such queue item"})
    return {"ok": True, "item": item, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


def _queue_transition_route(item_id: str, to: str) -> Dict:
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    service = _research_queue_service()
    try:
        if service.get(item_id) is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "item_id": item_id,
                "reason": "unknown_queue_item", "detail": "no such queue item"})
        item = getattr(service, to)(item_id)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "item_id": item_id,
            "reason": "invalid_transition", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research queue could not be updated",
            "error": str(exc)})
    return {"ok": True, "item": item, "action": to,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/queue/{item_id}/start")
def research_queue_start(item_id: str) -> Dict:
    """Move a queued problem into active (a mission picked it up)."""
    return _queue_transition_route(item_id, "start")


@app.post("/research/queue/{item_id}/complete")
def research_queue_complete(item_id: str) -> Dict:
    """Complete an active problem (a mission finished it)."""
    return _queue_transition_route(item_id, "complete")


@app.post("/research/queue/{item_id}/supersede")
def research_queue_supersede(item_id: str) -> Dict:
    """Retire a queued/active problem; the row stays as provenance."""
    return _queue_transition_route(item_id, "supersede")


# ---------------------------------------------------------------------------
# RMI-03 (row 752): the Paperclip -> Research Mission -> CrewAI -> Research
# Package loop (MASTER_ARCHITECTURE s8/s9) plus the Ollama intelligence
# router report (s6). A mission is a research assignment: it grants nothing,
# reads nothing about authority, and every payload names the Risk Governor.
# ---------------------------------------------------------------------------


def _research_mission_service():
    from research.missions.service import ResearchMissionService
    return ResearchMissionService()


def _rea_service():
    from research.rea.service import ReaService
    return ReaService()


@app.post("/research/missions")
def research_create_mission(payload: Optional[Dict] = None) -> Dict:
    """Paperclip issues a Research Mission against an existing queue problem.

    The queue decides what may be studied (row 749); the mission assigns it
    to the canonical four-role CrewAI crew. An unknown queue item is a
    distinct 404, a refused creation (empty brief, terminal problem, an
    already-open mission on the same item) is a 400 `invalid_mission`.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    queue_item_id = str(payload.get("queue_item_id", "")).strip()
    if _research_queue_service().get(queue_item_id) is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "item_id": queue_item_id,
            "reason": "unknown_queue_item", "detail": "no such queue item"})
    try:
        mission = _research_mission_service().create(
            queue_item_id=queue_item_id,
            brief=payload.get("brief", ""),
            model=payload.get("model", ""),
            note=payload.get("note", ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_mission", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission ledger could not be written",
            "error": str(exc)})
    return {"ok": True, "mission": mission, "action": "created",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/missions")
def research_list_missions(status: str = "") -> Dict:
    """List research missions, newest first; optional lifecycle filter."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        rows = _research_mission_service().list_all(status=status)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_filter", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission ledger could not be read",
            "error": str(exc)})
    try:
        from research.missions.runner import mission_runner

        runner = mission_runner.status()
    except Exception as exc:  # noqa: BLE001
        log.exception("research mission runner status could not be read")
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "runner_status_unavailable",
            "detail": "the research mission runner status could not be read",
            "error": str(exc)})
    return {"ok": True, "count": len(rows), "missions": rows,
            "runner": runner,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/research/missions/summary")
def research_missions_summary_surface() -> Dict:
    """Mission summary: per-status counts, open missions, known statuses."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        summary = _research_mission_service().summary()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission ledger could not be read",
            "error": str(exc)})
    return {"ok": True, "missions": summary, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/missions/{mission_id}")
def research_get_mission(mission_id: str) -> Dict:
    """Read one research mission (with its queue item and delivered package),
    or a distinct 404."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        mission = _research_mission_service().get(mission_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission ledger could not be read",
            "error": str(exc)})
    if mission is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "mission_id": mission_id,
            "reason": "unknown_mission", "detail": "no such research mission"})
    return {"ok": True, "mission": mission, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/missions/{mission_id}/run")
def research_mission_run_status(mission_id: str) -> Dict:
    """Read the durable run state and draft for one mission."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        mission = _research_mission_service().get(mission_id)
        if mission is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "mission_id": mission_id,
                "reason": "unknown_mission",
                "detail": "no such research mission"})
        from research.missions.runner import mission_runner

        run = mission_runner.get_for_mission(mission_id)
        runner = mission_runner.status()
        input_readiness = None
        if (run is None and runner["enabled_by_env"]
                and mission.get("status") in ("assigned", "running")):
            input_readiness = mission_runner.input_readiness(mission)
        return {
            "ok": True,
            "run": run,
            "runner": runner,
            "input_readiness": input_readiness,
            "read_only": True,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
        }
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission run could not be read",
            "error": str(exc)})


@app.post("/research/missions/{mission_id}/run")
def research_mission_run(mission_id: str,
                         payload: Optional[Dict] = Body(None)) -> Dict:
    """Queue one explicitly confirmed, research-only model execution."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    try:
        mission = _research_mission_service().get(mission_id)
        if mission is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "mission_id": mission_id,
                "reason": "unknown_mission",
                "detail": "no such research mission"})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission ledger could not be read",
            "error": str(exc)})
    if not isinstance(payload, dict) or payload.get(
            "confirm_model_processing") is not True:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "processing_not_confirmed",
            "detail": ("confirm that the linked source summaries may be sent "
                       "to the configured research model")})
    try:
        from research.missions.runner import (
            enabled_by_env as mission_runner_enabled_by_env,
            mission_runner,
        )
        if not mission_runner_enabled_by_env():
            return JSONResponse(status_code=503, content={
                "ok": False, "reason": "runner_disabled",
                "detail": "the operator has not enabled the mission runner"})
        if mission_runner.get_for_mission(mission_id) is None:
            readiness = mission_runner.input_readiness(mission)
            if not readiness["ready"]:
                return JSONResponse(status_code=409, content={
                    "ok": False,
                    "reason": readiness["reason"],
                    "detail": readiness["detail"],
                    "input_readiness": readiness,
                    "is_authorisation": False,
                    "trade_authority": "risk/governor.py",
                })
        result = mission_runner.enqueue(
            mission_id, requested_by=str(_acting_actor() or ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_mission_run",
            "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission run could not be queued",
            "error": str(exc)})
    return JSONResponse(status_code=202, content={
        "ok": True, **result,
        "action": "queued" if result.get("created") else "already_queued",
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    })


@app.post("/research/missions/{mission_id}/start")
def research_mission_start(mission_id: str) -> Dict:
    """assigned -> running; picks a still-queued queue item up (queued ->
    active) and reports which queue transition was performed."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    service = _research_mission_service()
    try:
        if service.get(mission_id) is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "mission_id": mission_id,
                "reason": "unknown_mission",
                "detail": "no such research mission"})
        mission = service.start(mission_id)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_transition", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission ledger could not be updated",
            "error": str(exc)})
    return {"ok": True, "mission": mission, "action": "started",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/missions/{mission_id}/deliver")
def research_mission_deliver(mission_id: str,
                             payload: Optional[Dict] = None) -> Dict:
    """running -> delivered: record the crew's Research Package first
    (fail-closed lineage -- a package citing nothing or citing a ghost is
    refused and the mission stays running), then stamp the mission and
    complete the queue item."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    service = _research_mission_service()
    payload = payload or {}
    try:
        if service.get(mission_id) is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "mission_id": mission_id,
                "reason": "unknown_mission",
                "detail": "no such research mission"})
        mission = service.deliver(
            mission_id=mission_id,
            title=payload.get("title", ""),
            evidence_ids=payload.get("evidence_ids") or [],
            hypothesis=payload.get("hypothesis", ""),
            method=payload.get("method", ""),
            limits=payload.get("limits", ""),
            note=payload.get("note", ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_delivery", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission ledger could not be updated",
            "error": str(exc)})
    return {"ok": True, "mission": mission, "action": "delivered",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/missions/{mission_id}/fail")
def research_mission_fail(mission_id: str,
                          payload: Optional[Dict] = None) -> Dict:
    """assigned|running -> failed, with the stated reason kept on the row; the
    queue item stays as provenance (the problem remains in the ledger)."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    service = _research_mission_service()
    payload = payload or {}
    try:
        if service.get(mission_id) is None:
            return JSONResponse(status_code=404, content={
                "ok": False, "mission_id": mission_id,
                "reason": "unknown_mission",
                "detail": "no such research mission"})
        mission = service.fail(mission_id, payload.get("note", ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_transition", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the mission ledger could not be updated",
            "error": str(exc)})
    return {"ok": True, "mission": mission, "action": "failed",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/research/intelligence")
def research_intelligence_router() -> Dict:
    """The Ollama intelligence router report (MASTER_ARCHITECTURE s6).

    Which tier (fast local / strong local) would run each task class and with
    which model, from what is actually known: the configured model (env) and
    the local Ollama catalogue, probed best-effort with a short timeout. No
    model is ever called from this route, and an offline server yields the
    honest `unavailable` source -- never an invented model name.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        from research.missions.intelligence import router_report
        report = router_report()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the intelligence router could not be read",
            "error": str(exc)})
    return {"ok": True, "router": report, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# Reverse Engineering Agent (research/rea): the REA investigation seat
#
# REA is an external engine (`rea-agents`) the core runs over a shipped artifact.
# Only `POST /rea/investigate` is fenced for the service token
# (`governance/auth.py::SERVICE_TOKEN_SEGMENT_PATTERNS` names that exact route),
# so an unattended runner may open an investigation. Observation reviews remain
# principal-only human decisions. Every payload proposes findings about an
# artifact and never grants authority.
# ---------------------------------------------------------------------------


@app.get("/rea/auto/status")
def rea_auto_status() -> Dict:
    """Read the automatic REA scanner state and last bounded cycle."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        from research.rea.auto import rea_auto_scanner
        report = rea_auto_scanner.status()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA automatic scanner status could not be read",
            "error": str(exc)})
    return {"ok": True, "rea": report, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/rea/auto/cycle")
def rea_auto_cycle() -> Dict:
    """Run exactly one automatic REA cycle now; it is analysis, not execution."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    try:
        from research.rea.auto import rea_auto_scanner
        report = rea_auto_scanner.cycle()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA automatic cycle could not be recorded",
            "error": str(exc)})
    return {"ok": True, "rea": report, "action": "automatic_cycle",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/rea/health")
def rea_health() -> Dict:
    """Whether the pinned REA engine is reachable, plus the routed capabilities.

    Reports paths and readiness only -- never a secret. An uninstalled engine is
    an honest `available: false`, not an error.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        report = _rea_service().health()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA engine readiness could not be read",
            "error": str(exc)})
    return {"ok": True, "rea": report, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/rea/investigate")
def rea_investigate(payload: Optional[Dict] = None) -> Dict:
    """Run one declared REA command over one local artifact and record the run.

    A refused request (unknown command, empty target) is a distinct 400
    `invalid_request`; a run the engine could not answer is a recorded job whose
    `outcome` names why (`unavailable`, `timeout`, `engine_failed`,
    `invalid_output`). The run's Evidence may OPTIONALLY be fed into the Evidence
    Plane at trust 0 (`feed_evidence: true`), which never grants any authority.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    try:
        job = _rea_service().investigate(
            command=payload.get("command", ""),
            target=payload.get("target", ""),
            requested_by=_acting_actor() or "",
            note=payload.get("note", ""),
            feed_evidence=bool(payload.get("feed_evidence")))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_request", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA job ledger could not be written",
            "error": str(exc)})
    status_code = 200 if job.get("ok") else 502
    body = {"ok": bool(job.get("ok")), "job": job,
            "action": "investigated",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}
    if not job.get("ok"):
        body["reason"] = job.get("outcome") or "engine_failed"
    return JSONResponse(status_code=status_code, content=body)


@app.get("/rea/capabilities")
def rea_capabilities() -> Dict:
    """The declared REA capability roster: one entry per routed command.

    Read-only and non-leaking. A capability is a DECLARED fact -- what this
    deployment will route -- never a permission, so the surface carries
    `is_authorisation: False` like every other REA payload.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        report = _rea_service().capabilities()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA capability roster could not be read",
            "error": str(exc)})
    return {"ok": True, "rea": report, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/rea/jobs")
def rea_list_jobs(status: str = "", command: str = "", outcome: str = "",
                  limit: int = 100, offset: int = 0) -> Dict:
    """List REA investigations, newest first, as a bounded page.

    Optional `status`/`command`/`outcome` filters narrow the page; `limit`
    (default 100) and `offset` walk it, and `count` reports the true total for
    the same filter so a caller never mistakes a page for the whole ledger. An
    unknown filter value is a `400 invalid_filter`, not an empty page.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    bounded = max(1, min(int(limit or 0), 1000))
    try:
        service = _rea_service()
        rows = service.list_all(status=status, command=command,
                                outcome=outcome, limit=bounded,
                                offset=max(0, int(offset or 0)))
        total = service.count(status=status, command=command, outcome=outcome)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_filter", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA job ledger could not be read",
            "error": str(exc)})
    return {"ok": True, "count": len(rows), "total": total,
            "limit": bounded, "offset": max(0, int(offset or 0)),
            "jobs": rows, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/rea/jobs/summary")
def rea_jobs_summary_surface() -> Dict:
    """REA job summary: per-status and per-outcome counts, open investigations."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        summary = _rea_service().summary()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA job ledger could not be read",
            "error": str(exc)})
    return {"ok": True, "rea": summary, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/rea/jobs/{job_id}")
def rea_get_job(job_id: str) -> Dict:
    """Read one REA investigation (with its bounded evidence summary), or 404."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        job = _rea_service().get(job_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA job ledger could not be read",
            "error": str(exc)})
    if job is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "job_id": job_id, "reason": "unknown_job",
            "detail": "no such REA investigation"})
    return {"ok": True, "job": job, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/rea/jobs/{job_id}/observations/{observation_id}/review")
def rea_review_observation(job_id: str, observation_id: str,
                           payload: Optional[Dict] = None) -> Dict:
    """Record an operator's auditable triage of one REA observation.

    This is deliberately not service-token enabled: review is a human decision.
    A disposition never upgrades evidence, creates an external source, or grants
    trading authority.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    try:
        result = _rea_service().review_observation(
            job_id=job_id,
            observation_id=observation_id,
            disposition=payload.get("disposition", ""),
            rationale=payload.get("rationale", ""),
            reviewed_by=_acting_actor() or "",
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_review", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA observation review could not be recorded",
            "error": str(exc)})
    if result is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "job_id": job_id, "reason": "unknown_job",
            "detail": "no such REA investigation"})
    return {"ok": True, **result, "action": "observation_reviewed",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/rea/jobs/{job_id}/evidence")
def rea_job_evidence(job_id: str) -> Dict:
    """Read the Evidence-Plane item one REA investigation was fed into.

    The full engine graph is never copied onto the job; a run is fed into the
    plane only when `feed_evidence` was set, at trust 0 (`internal`). This surface
    reads that linked item back. A job that was never fed -- or whose fed item is
    gone -- is an honest `linked: false` with a stated reason, never a fabricated
    item and never a 404, which is reserved for an unknown job.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    try:
        report = _rea_service().job_evidence(job_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the REA job evidence could not be read",
            "error": str(exc)})
    if report is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "job_id": job_id, "reason": "unknown_job",
            "detail": "no such REA investigation"})
    return {"ok": True, "rea": report, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# Governance
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Authentication (28.19): establish WHO is calling
# ---------------------------------------------------------------------------


def _current_session(request: Request):
    return getattr(request.state, "session", None)


def _auth_attempt_limiter():
    from governance.auth_rate_limit import auth_attempt_limiter
    return auth_attempt_limiter


def _auth_rate_ip(request: Request) -> str:
    """The source address as the proxy layer presented it.

    `X-Forwarded-For` is deliberately not read: it is caller-controlled unless a
    trusted proxy overwrites it, and a spoofable limiter key is no limiter. A
    deployment behind a proxy must set the client address at that boundary.
    """
    client = getattr(request, "client", None)
    host = (getattr(client, "host", "") if client else "") or "unknown"
    return str(host).strip()[:64]


def _auth_rate_keys(scope: str, request: Request, identifier: str = "",
                    *, global_scope: bool = False) -> tuple:
    """Build the independent budgets one auth attempt is checked against.

    The source-IP key is always present. The identifier key is added only when
    the caller supplied something to grind against (email for login); it is
    lowercased so `A@x.co` and `a@x.co` share one budget, matching login's
    case-insensitive resolution. `global_scope` adds one deployment-wide budget
    for a single-account seam such as owner password recovery.
    """
    keys = [f"auth:{scope}:ip:{_auth_rate_ip(request)}"]
    identifier = str(identifier or "").strip().lower()[:200]
    if identifier:
        keys.append(f"auth:{scope}:id:{identifier}")
    if global_scope:
        keys.append(f"auth:{scope}:all")
    return tuple(keys)


def _auth_rate_refuse(retry_seconds: float):
    """A truthful 429: why, and when a retry becomes meaningful. No token."""
    return JSONResponse(status_code=429, content={
        "ok": False, "reason": "too_many_attempts",
        "detail": "too many failed authentication attempts; retry later",
        "retry_after_seconds": int(math.ceil(retry_seconds)),
    })


@app.get("/auth/session")
def auth_session(request: Request) -> Dict:
    """Who am I, honestly, right now?

    Always answers, and never implies a session that does not exist. When
    enforcement is off this reports the principal the SERVER names and says the
    caller was not identified — which is the truth on this deployment, and the
    reason the dashboard's front door says NOT AUTHENTICATED.
    """
    session = _current_session(request)
    if session is not None:
        user = identity.get_user(session.user_id)
        return {"authenticated": True, "via": "session",
                "user_id": session.user_id, "email": user.email,
                "plan": user.plan.value,
                "session": session.as_dict()}
    # Health-gating (Phase 4): the fallback no longer names the principal.
    # An anonymous caller learns only {"authenticated": False}; the owner UUID
    # and the server-selected-principal behaviour are not theirs to read.
    # (Reachable only by a credentialed non-session caller now — /auth/session
    # is gated — but the fallback stays minimal regardless.)
    return {"authenticated": False,
            "via": "service-token" if getattr(request.state, "auth_kind", None)
            == "service" else None,
            "enforcement_enabled": auth.enforcement_enabled()}


@app.post("/auth/password")
def set_own_password(payload: Dict, request: Request) -> Dict:
    """Set or change the acting principal's credential.

    Changing an existing password requires the current one. That check is here
    rather than only in the enforcement middleware because it is a different
    question: the middleware answers "may this caller change state at all?",
    this answers "does this caller know the thing they are replacing?".

    Bootstrap is allowed, and deliberately so — an install that has never set a
    password must be able to secure itself. The window that opens is narrow and
    is stated rather than hidden: on a deployment with no password yet, the
    caller that can reach this port may set one. That is not a regression,
    because until a password exists the same caller can already do everything
    this API can do.
    """
    _own(identity.principal_user_id() or "", action="set a password for")
    user_id = identity.principal_user_id()
    if not user_id:
        raise HTTPException(status_code=409,
                            detail="no acting principal; cannot set a credential")
    password = payload.get("password")
    if not isinstance(password, str) or len(password) < 12:
        raise HTTPException(
            status_code=400,
            detail="password required, minimum 12 characters; a short credential "
                   "on an account that also holds trading authority is not a "
                   "control")
    if identity.has_password(user_id):
        current = payload.get("current_password")
        if not identity.verify_password(
                identity.get_user(user_id).email, current or ""):
            raise HTTPException(
                status_code=403,
                detail="current_password is required to replace an existing "
                       "credential")
    else:
        session = _current_session(request)
        if auth.enforcement_enabled() and session is None and \
                getattr(request.state, "auth_kind", None) != "service":
            raise HTTPException(
                status_code=401,
                detail="enforcement is on: an unauthenticated caller may not "
                       "claim the credential-less principal")
    identity.set_password(user_id, password)
    return {"password_set": True, "user_id": user_id,
            "replaced_existing": False if payload.get("current_password") is None
            else True}


@app.post("/auth/login")
def login(payload: Dict, request: Request) -> Dict:
    """Exchange an email + password for a session token.

    An unknown email and a wrong password are refused identically, and both are
    audited without the credential. Anything else — "no such user", "wrong
    password", a different status code, a different message — turns the login
    form into a user-enumeration oracle, which is the same class of leak the
    ownership guard closed on the read routes.

    A repeated-failure budget is checked BEFORE the credential is verified, so a
    grinding attacker cannot make the password verifier do unbounded work. Only
    failures count; a real success clears the per-email budget but not the
    per-IP one, so a host that knows one password cannot spray other accounts.
    A 429 carries no token and no hint about whether the email exists.
    """
    limiter = _auth_attempt_limiter()
    email = payload.get("email")
    keys = _auth_rate_keys("login", request, str(email or ""))
    retry = limiter.is_limited(*keys)
    if retry is not None:
        identity.record_audit("api", "auth.login.throttled", "User", "unknown",
                              {"email_supplied": bool(email)})
        return _auth_rate_refuse(retry)
    password = payload.get("password")
    user_id = identity.verify_password(email or "", password or "")
    if not user_id:
        limiter.record_failure(*keys)
        identity.record_audit("api", "auth.login.failed", "User", "unknown",
                              {"email_supplied": bool(email)})
        raise HTTPException(status_code=401, detail="invalid credentials")
    # A genuine login forgives the target, not the source: keep the IP budget so
    # valid credentials cannot be used to walk the budget clean between accounts.
    limiter.clear(*keys[1:])
    _user = identity.get_user(user_id)
    if _user is not None and getattr(_user, "banned", False):
        identity.record_audit("api", "auth.login.banned", "User", user_id, {})
        from operations import governance_alerts

        governance_alerts.record_violation(
            "banned_login_attempt", actor_id=user_id, target_id=user_id,
            identity_service=identity)
        raise HTTPException(status_code=403, detail={
            "code": "account_banned",
            "message": "this account is banned by the admin / "
                       "هذا الحساب محظور من الأدمين"})
    token, session = auth.issue(user_id)
    identity.record_audit("api", "auth.login.ok", "User", user_id,
                          {"expires_at": session.expires_at})
    user = identity.get_user(user_id)
    return {"token": token, "token_type": "Bearer", "user_id": user_id,
            "email": user.email, "plan": user.plan.value,
            "session": session.as_dict()}


@app.get("/auth/rate-limit")
def auth_rate_limit_policy() -> Dict:
    """The auth abuse budget, stated honestly and without secrets.

    Read-only and gated (health-gating, Phase 4): an unauthenticated caller
    learns the exact lockout budget from this route, which is the H4 leak —
    the 429 response itself already carries `retry_after_seconds`, so a
    caller who hit the limit does not need this route to understand it. An
    authenticated operator can still read the policy here.
    """
    return {"ok": True, **_auth_attempt_limiter().policy(),
            "trade_authority": "risk/governor.py"}


@app.get("/auth/cognito/policy")
def cognito_policy() -> Dict:
    """What Cognito login this deployment will accept, stated honestly.

    Open by necessity -- a caller cannot hold a session before signing in -- and
    safe to be: it names configuration, never a key or a token. `configured:
    false` is the truthful answer on a deployment that has not set
    `COGNITO_USER_POOL_ID` / `COGNITO_CLIENT_ID`, and the dashboard shows that
    instead of a sign-in form that cannot work.
    """
    return {"ok": True, **cognito_auth.policy()}


@app.post("/auth/cognito")
def cognito_session(payload: Dict, request: Request) -> Dict:
    """Exchange a Cognito ID token for the deployment's own session token.

    Cognito authenticates the person; this API still authorises them. The ID
    token is verified HERE, server-side, before anything is created or linked --
    a client-supplied email or sub is never read as identity. On success the
    response is deliberately the same shape as `POST /auth/login`,
    because every route behind this one understands that
    session and nothing else. Only an ID token is accepted: an access token
    carries no email and is refused by the verifier.

    A new Cognito account becomes a `free` / `pending` local user: registered,
    not entitled, not armed. Contributions of accounts and credentials stay in
    onboarding, behind their own gates.

    Verification costs a JWKS lookup, so the failure budget is checked before it
    and keyed by source IP only -- a sub cannot be trusted until after the token
    is verified, and unverified claims make a spoofable limiter key. Bad tokens
    and rejected logins both spend the budget.
    """
    limiter = _auth_attempt_limiter()
    keys = _auth_rate_keys("cognito", request)
    retry = limiter.is_limited(*keys)
    if retry is not None:
        identity.record_audit("api", "auth.cognito.throttled", "User",
                              "unknown", {})
        return _auth_rate_refuse(retry)
    token = payload.get("id_token")
    try:
        claims = cognito_auth.verify_id_token(token)
    except cognito_auth.CognitoAuthError as exc:
        limiter.record_failure(*keys)
        # The token itself is never recorded -- not even truncated. The reason is
        # enough to diagnose a misconfigured deployment without turning the audit
        # trail into a credential store.
        identity.record_audit(
            "api", "auth.cognito.failed", "User", "unknown",
            {"reason": exc.detail})
        raise HTTPException(status_code=exc.status_code,
                            detail=exc.detail) from None

    try:
        result = cognito_login.login(claims)
    except cognito_login.CognitoLoginError as exc:
        limiter.record_failure(*keys)
        identity.record_audit(
            "api", "auth.cognito.failed", "User",
            claims.sub, {"reason": exc.detail,
                         "provider": claims.sign_in_provider})
        raise HTTPException(status_code=exc.status_code,
                            detail=exc.detail) from None

    if getattr(result.user, "banned", False):
        identity.record_audit("api", "auth.cognito.banned", "User",
                              result.user.user_id, {})
        from operations import governance_alerts

        governance_alerts.record_violation(
            "banned_login_attempt", actor_id=result.user.user_id,
            target_id=result.user.user_id, identity_service=identity)
        raise HTTPException(status_code=403, detail={
            "code": "account_banned",
            "message": "this account is banned by the admin / "
                       "هذا الحساب محظور من الأدمين"})
    token_out, session = auth.issue(result.user.user_id)
    identity.record_audit(
        "api", "auth.cognito.ok", "User", result.user.user_id,
        {"provider": claims.sign_in_provider,
         "created": result.created,
         "linked_by_email": result.linked_by_email})
    return {
        "token": token_out,
        "token_type": "Bearer",
        "user_id": result.user.user_id,
        "email": result.user.email,
        "plan": result.user.plan.value,
        "session": session.as_dict(),
        "cognito": result.as_dict(),
    }


@app.post("/auth/logout")
def logout(request: Request) -> Dict:
    session = _current_session(request)
    if session is None:
        raise HTTPException(status_code=401, detail="no session to end")
    auth.revoke(session)
    identity.record_audit("api", "auth.logout", "User", session.user_id, {})
    durable = auth.revocation_is_durable()
    return {"revoked": True, "durable": durable,
            "note": ("the revocation is mirrored to disk and restored at boot"
                     if durable else
                     "the revocation list could not be mirrored to disk, so a "
                     "restart un-revokes this token; it remains bounded by its "
                     "expiry")}


# ---------------------------------------------------------------------------
# Developer API tokens (S10 Developer Platform)
# ---------------------------------------------------------------------------


def _developer_actor() -> str:
    """The acting principal, or a 409 -- a token is minted FOR its owner."""
    actor = _acting_actor()
    if actor is None:
        raise HTTPException(
            status_code=409,
            detail=("no acting principal exists to hold a developer token; "
                    "create a user first"))
    return actor


@app.get("/developer/policy")
def developer_policy() -> Dict:
    """The developer-token policy: the bounded scopes, the prefix, the TTL and
    whether the registry is durable. Read-only; never an authority."""
    policy = api_tokens.policy()
    policy["enforcement_enabled"] = auth.enforcement_enabled()
    policy["note"] = ("a token authenticates as its owner and is a ceiling over "
                      "the owner's entitlements; a write scope still needs the "
                      "owner's entitlement")
    return {"ok": True, **policy}


@app.get("/developer/tokens")
def developer_list_tokens() -> Dict:
    """List the acting principal's developer tokens. Never returns a secret."""
    actor = _developer_actor()
    rows = [t.as_dict() for t in api_tokens.list_all(user_id=actor)]
    return {"ok": True, "count": len(rows), "tokens": rows,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/developer/tokens/{token_id}")
def developer_get_token(token_id: str) -> Dict:
    """Read one of the acting principal's tokens, or a distinct 404."""
    _developer_actor()
    record = api_tokens.get(token_id)
    if record is None:
        raise HTTPException(status_code=404,
                            detail="no such developer token")
    _own(record.user_id, action="read")
    return {"ok": True, "token": record.as_dict(), "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/developer/tokens")
def developer_mint_token(payload: Optional[Dict] = None) -> Dict:
    """Mint a scoped developer token for the acting principal.

    The plaintext is returned ONCE (under ``token``); only its digest is stored.
    Scopes are a ceiling -- a write scope still passes the owner's entitlement
    gate on each request. The mint is audited.
    """
    actor = _developer_actor()
    payload = payload or {}
    try:
        minted = api_tokens.mint(
            actor,
            label=str(payload.get("label") or ""),
            scopes=payload.get("scopes") or ("read",),
            ttl_seconds=payload.get("ttl_seconds"))
    except AuthError as exc:
        status_code = getattr(exc, "status_code", 400) or 400
        return JSONResponse(status_code=status_code, content={
            "ok": False, "reason": "invalid_token_request", "detail": exc.detail})
    identity.record_audit(
        actor, "developer.token_minted", "ApiToken", minted["token_id"],
        {"label": minted["label"], "scopes": minted["scopes"],
         "prefix": minted["prefix"]})
    return {"ok": True, **minted,
            "warning": ("store this token now; it is not retrievable again"),
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/developer/tokens/{token_id}/revoke")
def developer_revoke_token(token_id: str) -> Dict:
    """Revoke one of the acting principal's tokens. Durable; 404 if unknown."""
    actor = _developer_actor()
    record = api_tokens.get(token_id)
    if record is None:
        raise HTTPException(status_code=404, detail="no such developer token")
    _own(record.user_id, action="revoke")
    revoked = api_tokens.revoke(token_id).as_dict()
    identity.record_audit(actor, "developer.token_revoked", "ApiToken",
                          token_id, {"label": revoked["label"]})
    return {"ok": True, "token": revoked, "action": "revoked",
            "durable": api_tokens.durable,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(payload: Dict) -> Dict:
    """Create a user.

    The PRIMARY gate is the session middleware, not this route: `POST /users`
    is not in `auth.OPEN_PATHS`, so with enforcement on
    `auth.requires_session("POST", "/users")` is True and an unauthenticated
    caller is rejected before this handler runs. This check is a deliberate
    second line for the same hole, so that the door cannot be reopened by an
    edit elsewhere -- specifically, so that adding `/users` to `OPEN_PATHS` to
    fix a bootstrap deadlock would NOT silently hand every caller the ability to
    mint principals. The bootstrap case still works: the first identity is free
    (`list_users()` empty), and every identity after it needs a caller.

    Conditioned on enforcement rather than always-on so the suite (which pins
    `TRADERAIG_AUTH=0`) keeps describing the code and not the operator's `.env`.
    """
    email = payload.get("email")
    if not email:
        raise HTTPException(status_code=400, detail="email required")
    if auth.enforcement_enabled() and identity.list_users():
        actor = current_caller()
        if actor is None:
            raise HTTPException(
                status_code=401,
                detail="a user already exists: authenticate to create another")
        identity.record_audit(actor, "user.create", "User", "pending",
                              {"email_supplied": True})
    user = identity.create_user(
        email=email,
        display_name=payload.get("display_name", ""),
        plan=SubscriptionPlan(payload.get("plan", "free")),
    )
    return user.as_dict()


@app.get("/users")
def list_users(limit: int = 100) -> List[Dict]:
    """All users -- ADMIN ONLY (owner directive 2026-12-20).

    This route used to answer any authenticated caller (and the machine
    service token) with every user's email: the address book behind a
    login. Seeing users is an admin act, so it now requires the same
    proven allowlisted-operator session as credential enrolment.
    """
    _require_operator("list_users")
    users = identity.list_users()[:limit]
    return [
        {
            "user_id": u.user_id,
            "email": u.email,
            "display_name": u.display_name,
            "plan": u.plan.value,
            "status": u.subscription_status.value,
            "banned": bool(getattr(u, "banned", False)),
            "banned_at": getattr(u, "banned_at", None),
            "banned_reason": getattr(u, "banned_reason", None),
            "created_at": time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(u.created_at)),
        }
        for u in users
    ]


@app.get("/admin/users")
def admin_users(limit: int = 200) -> Dict:
    """Admin view: every user with their accounts. ADMIN ONLY.

    Account rows carry alias/label/status/owner only -- never credentials,
    never consent or trading authority. Ban/unban below changes usage
    only; it does not move ownership, clearance or workers.
    """
    _require_operator("list_users_accounts")
    from persistence.repositories_accounts import AccountRegistryRepository

    try:
        accounts = AccountRegistryRepository().list_all()
    except Exception:  # noqa: BLE001 - named, not invented
        accounts = []
    by_owner: Dict[str, List[Dict]] = {}
    for row in accounts:
        by_owner.setdefault(str(row.get("owner_user_id") or ""), []).append({
            "account_id": row.get("account_id"),
            "label": row.get("display_name"),
            "venue": row.get("venue"),
            "status": row.get("status"),
            "visibility": "admin_read_only",
        })
    users = []
    for u in identity.list_users()[:limit]:
        users.append({
            "user_id": u.user_id,
            "email": u.email,
            "display_name": u.display_name,
            "plan": u.plan.value,
            "status": u.subscription_status.value,
            "banned": bool(getattr(u, "banned", False)),
            "banned_at": getattr(u, "banned_at", None),
            "banned_reason": getattr(u, "banned_reason", None),
            "accounts": by_owner.get(u.user_id, []),
        })
    return {"ok": True, "users": users, "admin_only": True,
            "live_effect": "none"}


def _admin_ban_target(user_id: str, admin_id: str) -> None:
    """Refuse bans that would lock out administration itself."""
    from accounts import isolation

    from operations import governance_alerts

    if user_id == admin_id:
        governance_alerts.record_violation(
            "ban_self_attempt", actor_id=admin_id, target_id=user_id,
            identity_service=identity)
        raise HTTPException(status_code=409, detail={
            "code": "cannot_ban_self",
            "message": "the admin cannot ban their own account"})
    if isolation.is_operator(user_id, identity):
        governance_alerts.record_violation(
            "ban_admin_attempt", actor_id=admin_id, target_id=user_id,
            identity_service=identity)
        raise HTTPException(status_code=409, detail={
            "code": "cannot_ban_admin",
            "message": "an allowlisted admin cannot be banned; remove them "
                       "from TRADERAIG_OPERATOR_EMAILS first"})


@app.post("/admin/users/{user_id}/ban")
def admin_ban_user(user_id: str, payload: Optional[Dict] = None) -> Dict:
    """Ban a user from using the platform. ADMIN ONLY, audited.

    Blocks password + Cognito sign-in, existing sessions, developer
    tokens and entitlements. Deletes nothing, moves no account, stops
    no worker and grants/revokes no trading consent.
    """
    admin_id = _require_operator("ban_user")
    if identity.get_user(user_id) is None:
        raise HTTPException(status_code=404, detail="user not found")
    _admin_ban_target(user_id, admin_id)
    reason = str((payload or {}).get("reason") or "").strip()
    if not reason:
        from operations import governance_alerts

        governance_alerts.record_violation(
            "ban_without_reason", actor_id=admin_id, target_id=user_id,
            identity_service=identity)
        raise HTTPException(status_code=400, detail={
            "code": "missing_requirement:ban_reason_required",
            "message": "a ban requires a written reason / "
                       "الحظر يتطلب سبباً مكتوباً"})
    user = identity.ban_user(user_id, actor=admin_id, reason=reason)
    return {"ok": True, "user_id": user_id, "banned": True,
            "banned_at": user.banned_at,
            "banned_reason": user.banned_reason,
            "status": user.subscription_status.value}


@app.post("/admin/users/{user_id}/unban")
def admin_unban_user(user_id: str) -> Dict:
    """Lift a ban, restoring the pre-ban subscription status. ADMIN ONLY."""
    admin_id = _require_operator("unban_user")
    if identity.get_user(user_id) is None:
        raise HTTPException(status_code=404, detail="user not found")
    user = identity.unban_user(user_id, actor=admin_id)
    return {"ok": True, "user_id": user_id, "banned": False,
            "status": user.subscription_status.value}


@app.get("/admin/governance-alerts")
def admin_governance_alerts() -> Dict:
    """Missing requirements + recent violations. ADMIN ONLY, read-only.

    Alerts notify and name the decision owner; they grant nothing,
    ban nobody and change no clearance, consent or worker state.
    """
    _require_operator("governance_alerts")
    from accounts import isolation
    from operations import governance_alerts
    from persistence.repositories_accounts import AccountRegistryRepository

    try:
        accounts = AccountRegistryRepository().list_all()
    except Exception:  # noqa: BLE001 - named empty, not invented
        accounts = []
    missing = governance_alerts.missing_requirements(
        identity.list_users(), accounts, isolation.operator_emails())
    violations = []
    for entry in identity.audit_log(limit=200):
        if entry.action.startswith("governance.alert."):
            violations.append({
                "code": entry.action.removeprefix("governance.alert."),
                "timestamp": entry.timestamp,
                "target": str(entry.object_id or "")[:8],
                "live_effect": "none",
            })
    return {"ok": True, "missing_requirements": missing,
            "recent_violations": violations[:50],
            "admin_only": True, "live_effect": "none"}


@app.get("/users/{user_id}")
def get_user(user_id: str) -> Dict:
    _own(user_id, action="read")
    user = identity.get_user(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    return user.as_dict()


@app.post("/users/{user_id}/subscription/activate")
def activate_subscription(user_id: str, payload: Dict) -> Dict:
    """Set a subscription plan. NO LONGER DEFAULTS TO `free`, and never
    downgrades silently.

    Two defects lived in this one route, and both were reachable by a body
    carrying no intent at all:

    * `payload.get("plan", "free")` made `{}` mean "downgrade to free". Since
      `grant_plan_entitlements()` replaces the whole entitlement set, one
      unlabelled POST stripped `can_trade` from the operating principal — and
      because `/mt5/connect` and every gated decision call are guarded by that
      entitlement, the platform's own `TAIG-Backend-Watchdog` starts getting
      403s on its very next tick. The system takes itself offline in response
      to a malformed request. That is the same silent-downgrade shape as the
      "pay a smaller amount" incident, arriving through a different door, and
      it is the reason `plan` is now required instead of defaulted.
    * even an explicit lower plan was accepted as an ordinary "activation", so
      taking authority away and granting it were the same unlabelled operation.

    Downgrading is still possible, deliberately: `confirm_downgrade: true` says
    it, and the response names exactly which entitlements are being given up so
    the caller cannot do it by accident. `POST /users/{id}/subscription/revoke`
    is the better verb for actually revoking, because it records the removal
    under its own audit action.
    """
    _own(user_id, action="activate a subscription for")
    raw_plan = payload.get("plan")
    if not isinstance(raw_plan, str) or not raw_plan.strip():
        raise HTTPException(
            status_code=400,
            detail="plan is required and must be named explicitly; this "
                   "endpoint used to default a missing plan to 'free', which "
                   "silently removed the caller's entitlements")
    try:
        plan = SubscriptionPlan(raw_plan.strip())
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"unknown plan {raw_plan!r}; expected one of "
                   f"{[p.value for p in SubscriptionPlan]}")

    lost = identity.entitlements_lost_by_plan(user_id, plan)
    if lost and not payload.get("confirm_downgrade"):
        identity.record_audit(
            "api", "subscription.downgrade.refused", "User", user_id,
            {"requested_plan": plan.value,
             "would_lose": sorted(e.value for e in lost)})
        raise HTTPException(
            status_code=409,
            detail={"error": "this change would remove entitlements",
                    "requested_plan": plan.value,
                    "would_lose": sorted(e.value for e in lost),
                    "hint": "resend with confirm_downgrade=true to accept the "
                            "loss, or POST /users/{id}/subscription/revoke to "
                            "record a deliberate revocation"})

    duration = payload.get("duration_seconds", 30 * 24 * 3600)
    sub = identity.activate_subscription(user_id, plan, duration)
    return sub.as_dict()


@app.post("/users/{user_id}/subscription/revoke")
def revoke_subscription(user_id: str, payload: Dict) -> Dict:
    """Take a user's entitlements away on purpose, with the removal named in
    the audit trail.

    This is the endpoint that should have existed all along. Revocation used to
    be possible only as a side effect of "activating" a lower plan, which is why
    it was unreviewable, unlabelled, and one typo away from an outage.

    `confirm_lockout` is required when the target is the acting principal. That
    is not a fake safety check: on a single-tenant deployment the principal IS
    the operator, so revoking yourself removes the entitlement the trading
    rails are gated on, and the platform will refuse its own guarded calls on
    the next watchdog tick. Sometimes that is exactly what an operator wants
    (stop the system trading), so this refuses to block it and makes the
    operator say so instead. Revocation genuinely removes authority for
    every user now, including the configured primary owner (the permanent
    override was removed 2026-12-03, review step 8), so revoking the
    acting principal claims a lockout like any other revocation.
    """
    _own(user_id, action="revoke the subscription of")
    try:
        identity.get_user(user_id)  # existence only; the state we need is below
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    lost = identity.effective_entitlements(user_id)
    if lost and user_id == identity.principal_user_id() \
            and not payload.get("confirm_lockout"):
        raise HTTPException(
            status_code=409,
            detail={"error": "you are revoking your own authority",
                    "would_lose": sorted(e.value for e in lost),
                    "consequence": "guarded calls (/mt5/connect, every gated "
                                   "decision route) will start returning 403, "
                                   "including the boot calls made by "
                                   "TAIG-Backend-Watchdog",
                    "hint": "resend with confirm_lockout=true if that is what "
                            "you want, or re-activate a plan afterwards"})

    sub = identity.revoke_subscription(user_id, reason=payload.get("reason"))
    return {"revoked": True, "revoked_entitlements": sorted(e.value for e in lost),
            "subscription": sub.as_dict()}


@app.delete("/users/{user_id}")
def delete_user(user_id: str, confirm: bool = False) -> Dict:
    """Remove a user record. Audited and durable.

    Ordering is enforced rather than left to the operator: a user with a live
    subscription must be revoked first, because deleting a record that still
    carries authority is the same silent-removal shape as the downgrade this
    milestone closed, only with the audit trail describing it less clearly.

    Deleting the acting principal is refused without `confirm=true`, because it
    does not merely remove a user — it changes who (or whether anyone) is the
    principal, and the gate's answer would change with it.
    """
    _own(user_id, action="delete")
    try:
        user = identity.get_user(user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    if user.subscription_status == SubscriptionStatus.ACTIVE:
        raise HTTPException(
            status_code=409,
            detail={"error": "this user still has an active subscription",
                    "hint": "POST /users/{id}/subscription/revoke first, then "
                            "delete; deleting an authorised user outright is "
                            "exactly the silent removal this guards against"})

    if user_id == identity.principal_user_id() and not confirm:
        raise HTTPException(
            status_code=409,
            detail={"error": "you are deleting the acting principal",
                    "consequence": "the entitlement gate will fall back to "
                                   "bootstrap (no principal) until another "
                                   "identity exists, which reopens every route "
                                   "that bootstrap lets through",
                    "hint": "resend with ?confirm=true if that is intended"})

    identity.delete_user(user_id)
    return {"deleted": True, "user_id": user_id}


@app.get("/users/{user_id}/can/{entitlement}")
def can_do(user_id: str, entitlement: str) -> Dict:
    _own(user_id, action="probe entitlements of")
    try:
        ent = Entitlement(entitlement)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"unknown entitlement {entitlement}")
    from governance.products import products
    return {"allowed": identity.can(user_id, ent) or products.has(user_id, ent)}


@app.get("/entitlements/status")
def entitlements_status() -> Dict:
    """Effective server-side authority: is the entitlement gate live, and for
    which acting identity? The gate is hard once a primary identity exists;
    before that the control plane is in bootstrap mode (dashboard shows
    "create your identity first")."""
    actor = identity.principal_user_id()
    if actor is None:
        return {
            "enforcement_active": False,
            "actor": None,
            "bootstrap": True,
            "entitlements": {},
            "owner_override": False,
            "product_entitlements": [],
        }
    from governance.products import products
    product_status = products.status(actor)
    product_entitlements = product_status["effective_entitlements"]
    ent = {
        e.value: (
            identity.can(actor, e) or e.value in product_entitlements
        )
        for e in Entitlement
    }
    # The acting identity's own record, so a surface can display WHO is acting
    # instead of inventing one. This endpoint previously returned the actor id
    # and nothing else, which is why the dashboard had to hard-code a user
    # (§28.4): it had no way to learn the real name behind the id.
    principal = identity.get_user(actor)
    return {
        "enforcement_active": True,
        "actor": actor,
        "actor_email": principal.email if principal else None,
        "actor_display_name": principal.display_name if principal else None,
        "plan": principal.plan.value if principal else None,
        "subscription_status": (principal.subscription_status.value
                                if principal else None),
        "bootstrap": False,
        "entitlements": ent,
        # No identity-based primary-owner override anymore (removed
        # 2026-12-03, review step 8): the key stays, always False,
        # because the live dashboard reads it.
        "owner_override": False,
        "product_entitlements": product_entitlements,
    }


# ---------------------------------------------------------------------------
# Secrets Vault (28.18 Security Boundary)
# ---------------------------------------------------------------------------


def _refresh_vault_consumers() -> None:
    """Re-derive the credential-bound singletons from the vault so a rotated
    key applies to the running control plane without a restart. Never raises:
    a refresh failure is logged and the previous credential keeps serving."""
    try:
        from execution.cex.gateway import cex_gateway
        cex_gateway.refresh()
    except Exception:  # noqa: BLE001
        pass
    try:
        from governance.payments import payments_service
        payments_service.refresh_provider()
    except Exception:  # noqa: BLE001
        pass


def _is_registered_webhook_secret_slot(slot: str) -> bool:
    from core.secrets_vault import parse_dynamic_slot

    parsed = parse_dynamic_slot(slot)
    if not parsed or parsed.get("kind") != "webhook":
        return False
    from persistence.repositories_accounts import ExternalProviderRepository

    return ExternalProviderRepository().get(parsed["provider_id"]) is not None


def _is_evidence_webhook_secret_slot(slot: str) -> bool:
    """Reserved signing slots for the four evidence seams need no partner row."""
    from core.secrets_vault import parse_dynamic_slot

    parsed = parse_dynamic_slot(slot) or {}
    provider_id = str(parsed.get("provider_id") or "").strip().lower()
    return bool(
        parsed.get("kind") == "webhook"
        and parsed.get("field") == "signing_secret"
        and provider_id in {_evidence_webhook_provider_id(k)
                            for k in EVIDENCE_WEBHOOK_KINDS})


@app.get("/secrets/status")
def secrets_status() -> Dict:
    """Vault status: encryption backend + which slots are set (never values).

    Reading status is open (bootstrap-friendly); it exposes only booleans and
    never the material itself, so a fresh control plane can render the
    "enroll keys" surface without any principal. Writing/revoking keys is a
    decision endpoint gated by API_ACCESS below.
    """
    from core.secrets_vault import vault
    st = vault.status()
    return {
        "backend": st["backend"],
        "persistable": st["persistable"],
        "count": st["count"],
        "slots": st["slots"],
    }


@app.put("/secrets/{slot}")
def secrets_set(slot: str, payload: Dict) -> Dict:
    """Enroll/rotate a canonical secret slot. Value is stored encrypted and
    never echoed back. API_ACCESS (institutional) required once an identity
    exists; bootstrap (no identity) passes so the operator can enroll keys on
    a fresh control plane."""
    _guard(Entitlement.API_ACCESS)
    from core.secrets_vault import VAULT_SLOTS, vault
    if (slot not in VAULT_SLOTS
            and not _is_registered_webhook_secret_slot(slot)
            and not _is_evidence_webhook_secret_slot(slot)):
        raise HTTPException(status_code=400, detail=f"unknown vault slot: {slot}")
    value = (payload or {}).get("value", "")
    if not value:
        raise HTTPException(status_code=400, detail="value is required")
    rotated = vault.exists(slot)
    try:
        vault.set(slot, value)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    _refresh_vault_consumers()
    try:
        identity.record_audit(
            "api", "secrets.set", "Secret", slot, {"rotated": rotated})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "slot": slot, "set": True, "rotated": rotated}


@app.delete("/secrets/{slot}")
def secrets_delete(slot: str) -> Dict:
    """Revoke a secret slot (falls back to env, then unset)."""
    _guard(Entitlement.API_ACCESS)
    from core.secrets_vault import VAULT_SLOTS, vault
    if (slot not in VAULT_SLOTS
            and not _is_registered_webhook_secret_slot(slot)
            and not _is_evidence_webhook_secret_slot(slot)):
        raise HTTPException(status_code=400, detail=f"unknown vault slot: {slot}")
    removed = vault.delete(slot)
    _refresh_vault_consumers()
    try:
        identity.record_audit(
            "api", "secrets.delete", "Secret", slot, {"removed": removed})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "slot": slot, "removed": removed}


def _require_operator(action: str = "operator_access") -> str:
    """Authenticated allowlisted operator, or a named 403.

    ``current_caller()`` is the proven session identity only -- never
    the server-selected principal fallback -- so an unauthenticated or
    non-operator caller cannot reach operator credential enrolment.
    A refused attempt is a governance violation: audited and alerted
    (throttled, notify-only, live_effect none).
    """
    from accounts import isolation

    caller = current_caller()
    if not isolation.is_operator(caller, identity):
        from operations import governance_alerts

        governance_alerts.record_violation(
            f"non_admin_{action}", actor_id=caller,
            identity_service=identity)
        raise HTTPException(status_code=403, detail={
            "code": "operator_required",
            "message": "admin only: limited to the allowlisted operator "
                       "with an authenticated session / "
                       "للأدمين فقط"})
    return str(caller)


@app.get("/operator/bybit-testnet/credentials/status")
def bybit_testnet_credentials_status() -> Dict:
    """Operator-only enrolment state: booleans/timestamps, never values."""
    _require_operator()
    from core.secrets_vault import vault
    from operations import bybit_testnet_enrolment as enrolment

    return {"ok": True, **enrolment.status(vault)}


@app.post("/operator/bybit-testnet/credentials")
def bybit_testnet_credentials_submit(payload: Dict) -> Dict:
    """Operator-only masked enrolment of Bybit TESTNET keys.

    The pair is stored encrypted in the cloud vault and queued for
    the device poll, which writes it into the device vault and
    confirms; the cloud copy is then erased. The response and audit
    record carry booleans only -- the values are never echoed or
    logged. Grants no clearance, consent or execution.
    """
    caller = _require_operator()
    from core.secrets_vault import vault
    from operations import bybit_testnet_enrolment as enrolment

    body = payload or {}
    try:
        result = enrolment.submit(
            vault, body.get("api_key"), body.get("api_secret"))
    except enrolment.EnrolmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    try:
        identity.record_audit(
            caller, "bybit_testnet.enrolment_submitted", "Secret",
            "cex.bybit.demo",
            {"pending_device_transfer":
             result["pending_device_transfer"]})
    except Exception:  # noqa: BLE001
        pass
    return result


@app.get("/operator/bybit-live/credentials/status")
def bybit_live_credentials_status() -> Dict:
    """Operator-only live OAuth/enrolment state; no values."""
    _require_operator()
    from core.secrets_vault import vault
    from operations import bybit_live_enrolment as enrolment
    from operations import bybit_oauth

    return {"ok": True, **enrolment.status(vault),
            "oauth": bybit_oauth.status(vault)}


@app.post("/operator/bybit-live/oauth/start")
def bybit_live_oauth_start(request: Request) -> Dict:
    """Start Bybit AI-subaccount OAuth PKCE; operator session only."""
    caller = _require_operator()
    from core.secrets_vault import vault
    from operations import bybit_oauth

    # Bybit's ai-agent client allowlists only its local callback.
    # An arbitrary cloud redirect is ignored and Bybit displays a
    # one-time token instead; that token enters only the masked
    # operator form below, never chat or logs.
    redirect_uri = bybit_oauth.OFFICIAL_REDIRECT_URI
    try:
        result = bybit_oauth.start(vault, redirect_uri)
    except bybit_oauth.EnrolmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    try:
        identity.record_audit(
            caller, "bybit_live.oauth_started", "Secret", "cex.bybit",
            {"account_type": "ai_subaccount",
             "clearance_granted": False,
             "consent_granted": False,
             "execution_locked": True})
    except Exception:  # noqa: BLE001
        pass
    return result


@app.get("/operator/bybit-live/oauth/callback")
def bybit_live_oauth_callback(
        code: str = "", oauth_state: str = Query("", alias="state")):
    """Bybit browser callback; one-time state, then back to the site.

    Code/token/key/secret never enter the redirect or response.
    """
    import os

    from core.secrets_vault import vault
    from operations import bybit_oauth

    site = os.getenv(
        "TRADERAIG_SITE_URL",
        "https://d3hjgigs1uzgvq.cloudfront.net").rstrip("/")
    try:
        bybit_oauth.callback(vault, code, oauth_state)
        outcome = "select"
    except bybit_oauth.EnrolmentError as exc:
        outcome = exc.code
    return RedirectResponse(
        url=f"{site}/?bybit_oauth={outcome}", status_code=303)


@app.post("/operator/bybit-live/oauth/token")
def bybit_live_oauth_token(payload: Dict) -> Dict:
    """Use displayed cloud OAuth token once; operator session only.

    The token is never stored, returned, audited or logged.
    """
    caller = _require_operator()
    from core.secrets_vault import vault
    from operations import bybit_oauth

    body = payload or {}
    try:
        result = bybit_oauth.submit_access_token(
            vault, body.get("access_token"))
    except bybit_oauth.EnrolmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    try:
        identity.record_audit(
            caller, "bybit_live.oauth_token_used", "Secret", "cex.bybit",
            {"account_type": "ai_subaccount",
             "candidate_count": len(result.get("candidates") or []),
             "clearance_granted": False,
             "consent_granted": False,
             "execution_locked": True})
    except Exception:  # noqa: BLE001
        pass
    return result

@app.post("/operator/bybit-live/oauth/select")
def bybit_live_oauth_select(payload: Dict) -> Dict:
    """Queue only the operator-selected AI subaccount for device."""
    caller = _require_operator()
    from core.secrets_vault import vault
    from operations import bybit_oauth

    body = payload or {}
    try:
        result = bybit_oauth.select(
            vault, body.get("selection_id"),
            acknowledgement=body.get("acknowledgement"))
    except bybit_oauth.EnrolmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    try:
        identity.record_audit(
            caller, "bybit_live.oauth_selected", "Secret", "cex.bybit",
            {"account_type": "ai_subaccount",
             "pending_device_transfer":
             result["pending_device_transfer"],
             "clearance_granted": False,
             "consent_granted": False,
             "execution_locked": True})
    except Exception:  # noqa: BLE001
        pass
    return result


@app.post("/operator/bybit-live/oauth/cancel")
def bybit_live_oauth_cancel() -> Dict:
    """Erase any pending OAuth flow/candidates; operator only."""
    _require_operator()
    from core.secrets_vault import vault
    from operations import bybit_oauth

    return bybit_oauth.cancel(vault)

@app.get("/users/current/plan")
def current_plan() -> Dict:
    """Acting identity's plan, shaped for the dashboard subscriber card."""
    actor = _acting_actor()
    user = identity.get_user(actor) if actor else None
    if user is None:
        raise HTTPException(
            status_code=404, detail="no identity yet — create one via POST /users")
    subscription = identity.get_subscription(actor)
    catalogue = [
        ("Read-only governance view", Entitlement.READ_ONLY),
        ("Trading + risk control", Entitlement.CAN_TRADE),
        ("Copy / multi-account", Entitlement.CAN_COPY),
        ("Multi-account consolidation", Entitlement.MULTI_ACCOUNT),
        ("API access", Entitlement.API_ACCESS),
        ("Risk policy management", Entitlement.CAN_MANAGE_RISK),
    ]
    names = {
        SubscriptionPlan.FREE: "Free",
        SubscriptionPlan.STARTER: "Starter",
        SubscriptionPlan.PRO: "Pro",
        SubscriptionPlan.INSTITUTIONAL: "Institutional",
    }
    prices = {
        SubscriptionPlan.FREE: 0,
        SubscriptionPlan.STARTER: 49,
        SubscriptionPlan.PRO: 129,
        SubscriptionPlan.INSTITUTIONAL: 399,
    }
    plan = user.plan
    return {
        "id": f"PLAN-{plan.value.upper()}",
        "name": names[plan],
        "priceMonthly": prices[plan],
        "status": user.subscription_status.value,
        # No identity-based primary-owner override anymore (removed
        # 2026-12-03, review step 8): the key stays, always False,
        # because the live dashboard reads it.
        "ownerOverride": False,
        "expiresAt": (
            subscription.expires_at
            if subscription is not None and subscription.expires_at > 0
            else None
        ),
        "featureSet": [
            {
                "label": label,
                "unlocked": identity.can(actor, ent),
                "premium": ent not in (Entitlement.READ_ONLY, Entitlement.CAN_TRADE),
            }
            for label, ent in catalogue
        ],
    }


@app.get("/recommendations")
def recommendations() -> List[Dict]:
    """Live decision-board + registry/risk-backed recommendations (derived, honest)."""
    out: List[Dict] = []
    for c in candidate_board.list_open_candidates():
        out.append({
            "id": f"R-{c.candidate_id[:12]}",
            "priority": "now" if c.priority >= 80 else "review",
            "title": f"{c.symbol} {c.direction.value} candidate ({c.priority}/100)",
            "detail": "open trade candidate awaiting approval — approve, reject, or let it expire.",
            "cta": "Open Research",
            "page": "research",
        })
    staged: List = []
    try:
        staged = [e for e in _lab_registry().list()
                  if getattr(e.stage, "value", e.stage) in ("validated", "paper")]
    except Exception:
        pass
    if staged:
        out.append({
            "id": "R-promote",
            "priority": "review",
            "title": f"{len(staged)} strategie(s) staged for promotion",
            "detail": "validated/paper stage entries awaiting promotion review in the lab.",
            "cta": "Open Strategy Lab",
            "page": "strategy-lab",
        })
    vetoes = (lambda s: s.risk.vetoes if s.risk else [])(_caller_state())
    if vetoes:
        out.append({
            "id": "R-risk",
            "priority": "now",
            "title": f"{len(vetoes)} risk veto(es) active",
            "detail": "recent candidates blocked by the risk governor — review before trading.",
            "cta": "Open Risk",
            "page": "risk",
        })
    return out


# ---------------------------------------------------------------------------
# Opportunity Engine surface (Phase B — 27.10/28.11: opportunity != trade)

@app.get("/opportunities/status")
def opportunities_status() -> Dict:
    """Gate mode + board counts. Open read (like /secrets/status): it exposes
    state, never decision authority."""
    from decision.opportunity import opportunity_board, opportunity_gate_mode
    counts: Dict[str, int] = {}
    for o in opportunity_board.list():
        counts[o.status.value] = counts.get(o.status.value, 0) + 1
    return {
        "mode": opportunity_gate_mode(),
        "counts": counts,
        "pending": len(opportunity_board.ready_to_execute()),
    }


@app.get("/opportunities")
def list_opportunities(status: Optional[str] = Query(None)) -> List[Dict]:
    """Surfaced opportunities (newest first), optional ?status= filter."""
    from decision.opportunity import opportunity_board
    statuses = [s.strip() for s in status.split(",")] if status else None
    return [o.as_dict() for o in opportunity_board.list(statuses=statuses)]


@app.get("/opportunities/{opportunity_id}")
def get_opportunity(opportunity_id: str) -> Dict:
    """Full evidence dossier for one opportunity (governor checks, allocation,
    stage, screen rubric). Open read for the operator surface."""
    from decision.opportunity import opportunity_board
    opp = opportunity_board.get(opportunity_id)
    if opp is None:
        raise HTTPException(status_code=404, detail=f"unknown opportunity: {opportunity_id}")
    return opp.as_dict()


@app.post("/opportunities/{opportunity_id}/approve")
def approve_opportunity(opportunity_id: str) -> Dict:
    """Explicit operator approval (gate=confirm). Marks APPROVED +
    execute_pending; the pipeline runs it on the next bar with a fresh
    execution-time Risk Governor check. This endpoint never touches the
    executor directly."""
    _guard(Entitlement.CAN_TRADE)
    from decision.opportunity import opportunity_board, opportunity_gate_mode
    opp = opportunity_board.get(opportunity_id)
    if opp is None:
        raise HTTPException(status_code=404, detail=f"unknown opportunity: {opportunity_id}")
    if opp.status.value != OpportunityStatus.QUALIFIED.value:
        raise HTTPException(status_code=409,
                            detail=f"opportunity not awaiting approval (status={opp.status.value})")
    opp.approve(note="operator approved via API")
    opportunity_board.update(opp)
    try:
        identity.record_audit(
            "api", "opportunity.approve", "Opportunity", opportunity_id,
            {"mode": opportunity_gate_mode(), "symbol": opp.symbol, "direction": opp.direction})
    except Exception:  # noqa: BLE001
        pass
    return opp.as_dict()


@app.post("/opportunities/{opportunity_id}/reject")
def reject_opportunity(opportunity_id: str, payload: Dict = Body(default={})) -> Dict:
    """Explicit operator rejection. Marks REJECTED; nothing will execute."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    from decision.opportunity import opportunity_board
    opp = opportunity_board.get(opportunity_id)
    if opp is None:
        raise HTTPException(status_code=404, detail=f"unknown opportunity: {opportunity_id}")
    if opp.status.value in (OpportunityStatus.REJECTED.value, OpportunityStatus.EXPIRED.value):
        raise HTTPException(status_code=409,
                            detail=f"opportunity already closed ({opp.status.value})")
    reason = (payload or {}).get("reason") or "operator rejected via API"
    opp.reject(reason)
    opportunity_board.update(opp)
    try:
        identity.record_audit(
            "api", "opportunity.reject", "Opportunity", opportunity_id, {"reason": reason})
    except Exception:  # noqa: BLE001
        pass
    return opp.as_dict()


@app.get("/paper/requests")
def paper_requests() -> List[Dict]:
    """Fills the dashboard's paper-requests surface from the Opportunity board.
    Everything is honest: only real fields; `pnl` is absent until an executed
    opportunity reports a realized outcome. Extra fields (opportunityStatus,
    screenReasons, evidence) are carried for the operator surface."""
    from decision.opportunity import opportunity_board, opportunity_gate_mode
    mode = opportunity_gate_mode()
    rows: List[Dict] = []
    for o in opportunity_board.list():
        paper_state = _paper_state(o.status.value, o.execute_pending, mode,
                                   executed=bool(o.executed_at))
        row = {
            "id": o.opportunity_id,
            "strategyId": o.strategy_id or f"THE-{o.thesis_id or 'none'}",
            "symbol": o.symbol,
            "direction": o.direction,
            "state": paper_state,
            "size": o.size,
            "entry": o.entry,
            "sl": o.stop_loss,
            "tp": o.take_profit,
            "createdAt": o.as_dict()["detected_at"],
            "opportunityStatus": o.status.value,
            "screenReasons": o.screen_reasons,
            "riskReason": o.risk_reason,
            "score": o.score,
            "evidence": o.evidence,
            "history": o.history,
        }
        if o.executed_at:
            row["executedAt"] = o.as_dict()["executed_at"]
        if o.executed_at and o.ticket_key:
            row["exitReason"] = "executed"
        rows.append(row)
    return rows


def _paper_state(status: str, execute_pending: bool, mode: str,
                 executed: bool = False) -> str:
    if executed:
        # Real fill happened (ticket recorded on the opportunity) — the row is
        # a dispatched paper request, whatever the terminal status is.
        return "dispatched"
    if status == OpportunityStatus.EXPIRED.value:
        return "vetoed"
    if status == OpportunityStatus.REJECTED.value:
        return "vetoed"
    if status == OpportunityStatus.APPROVED.value:
        return "dispatched" if execute_pending else "approved"
    if status == OpportunityStatus.QUALIFIED.value:
        return "approved" if mode == "confirm" else "handoff"
    return "queued"


# ---------------------------------------------------------------------------
# In-process exercise (fills the live veto/learning feeds with real pipeline data)
# ---------------------------------------------------------------------------

_EXERCISE: Dict[str, Any] = {
    "running": False,
    "last_run": None,
    "duration_s": 0,
    "error": None,
}


def _exercise_target(duration_s: float) -> None:
    from main import run_demo  # local import: heavy module, only on demand
    _EXERCISE["running"] = True
    _EXERCISE["error"] = None
    try:
        start = time.time()
        run_demo(float(duration_s))
        _EXERCISE["duration_s"] = round(time.time() - start, 2)
        _EXERCISE["last_run"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    except Exception as exc:  # noqa: BLE001
        log.exception("exercise failed")
        _EXERCISE["error"] = str(exc)
    finally:
        _EXERCISE["running"] = False
        _persist_exercise_run()


def _persist_exercise_run() -> None:
    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import OpsRunRepository

        if not persistence_enabled():
            return
        session = make_live_session()
        try:
            OpsRunRepository(session).save_last(
                last_run=_EXERCISE["last_run"],
                duration_s=_EXERCISE["duration_s"],
                error=_EXERCISE["error"],
            )
        finally:
            session.close()
    except Exception:  # noqa: BLE001
        log.debug("exercise-run persistence skipped")


def _hydrate_exercise_run() -> None:
    if _EXERCISE["running"] or _EXERCISE["last_run"] is not None:
        return
    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import OpsRunRepository

        if not persistence_enabled():
            return
        session = make_live_session()
        try:
            saved = OpsRunRepository(session).get_last()
        finally:
            session.close()
        if saved:
            _EXERCISE["last_run"] = saved["last_run"]
            _EXERCISE["duration_s"] = saved["duration_s"]
            _EXERCISE["error"] = saved["error"]
    except Exception:  # noqa: BLE001
        pass


@app.get("/ops/exercise/auto/status")
def exercise_auto_status() -> Dict:
    """Read scheduled synthetic-market exercise state."""
    try:
        from operations.market_exercise import market_exercise_auto
        report = market_exercise_auto.status()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": "store_unavailable",
            "detail": "market exercise auto-status could not be read",
            "error": str(exc),
        })
    return {"ok": True, "exercise": report, "read_only": True,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/ops/exercise/auto/cycle")
def exercise_auto_cycle() -> Dict:
    """Start one synthetic-market exercise cycle now."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    try:
        from operations.market_exercise import market_exercise_auto
        report = market_exercise_auto.cycle()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False,
            "reason": "store_unavailable",
            "detail": "market exercise cycle could not be started",
            "error": str(exc),
        })
    return {"ok": True, "exercise": report, "action": "exercise_auto_cycle",
            "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/ops/exercise")
def exercise_status() -> Dict:
    _hydrate_exercise_run()
    return _EXERCISE


@app.post("/ops/exercise")
def start_exercise(seconds: float = 20.0) -> Dict:
    """Run a short in-process demo exercise so live feeds (vetoes, learning)
    populate with real pipeline data. Never blocks the API; bounded runtime."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    if _EXERCISE["running"]:
        raise HTTPException(status_code=409, detail="exercise already running")
    bounded = max(1.0, min(float(seconds), 60.0))
    threading.Thread(target=_exercise_target, args=(bounded,),
                     daemon=True).start()
    return {"started": True, "running": True, "approx_duration_s": bounded}


# ---------------------------------------------------------------------------
# Risk
# ---------------------------------------------------------------------------


@app.get("/risk/state")
def risk_state() -> Dict:
    return _caller_state().risk.as_dict()


@app.get("/risk/policy/limits")
def risk_policy_limits(limit: int = 300) -> Dict:
    """The limits the risk governor actually enforces (institutional merge)
    plus a live failure tally per gate across the recent veto window."""
    from risk.governor import RiskGovernor

    s = _caller_state()
    s.hydrate_risk_vetoes(limit)
    eff = RiskGovernor(s)._enforceable_limits(None)
    rows = list(s.risk.vetoes)[-max(1, limit):]
    failures: Dict[str, int] = {}
    for v in rows:
        for c in v.get("checks") or []:
            name = c.get("name")
            if name and c.get("passed") is False:
                failures[name] = failures.get(name, 0) + 1
    gates = [
        {"name": "stop_loss", "enforced": bool(eff["require_stop_loss"]), "unit": "bool",
         "desc": "stop loss required on every order"},
        {"name": "position_count", "enforced": eff["max_open_positions"], "unit": "positions",
         "desc": "max concurrent open positions"},
        {"name": "daily_loss", "enforced": eff["max_daily_loss"], "unit": "pct",
         "desc": "max intraday loss vs peak equity"},
        {"name": "drawdown", "enforced": eff["max_drawdown"], "unit": "pct",
         "desc": "max drawdown vs approved reference equity"},
        {"name": "symbol_exposure", "enforced": round(eff["max_leverage"] * 0.5, 4), "unit": "lots",
         "desc": "max exposure per symbol (leverage × 0.5)"},
        {"name": "size", "enforced": 2.0, "unit": "lots",
         "desc": "XAU/BTC size cap; else equity × min(0.10, risk cap)"},
        {"name": "price_quality", "enforced": 0.002, "unit": "spread_ratio",
         "desc": "max spread/last ratio for execution"},
    ]
    return {
        "policy_source": "institutional_defaults",
        "limits": eff,
        "gates": gates,
        "window": {"vetoes": len(rows), "failure_counts": failures},
    }


@app.get("/risk/vetoes")
def risk_vetoes(limit: int = 200) -> List[Dict]:
    """Most-recent N risk-governor records (newest last); bounds dashboard/board payloads."""
    s = _caller_state()
    s.hydrate_risk_vetoes()  # lazy: refill from persistence after a restart
    rows = list(s.risk.vetoes)
    return rows[-max(1, limit):]


@app.get("/risk/vetoes/by-strategy")
def risk_vetoes_by_strategy() -> List[Dict]:
    """Per-strategy veto counts by reason code (the linkage view).

    One entry per (strategy_id, reason_code) with its count, most
    refused first. Rows with no strategy are grouped under
    strategy_id "" (unattributed). Rows written before the complete-row
    fix carry no reason_code; their code is re-derived from the first
    failed check, or "unspecified" when there is none.
    """
    s = _caller_state()
    s.hydrate_risk_vetoes()  # lazy: refill from persistence after a restart
    counts: Dict[tuple, int] = {}
    for row in s.risk.vetoes:
        code = str(row.get("reason_code") or "")
        if not code:
            failed = [c for c in (row.get("checks") or [])
                      if not c.get("passed", True)]
            code = str(failed[0].get("name")) if failed else "unspecified"
        key = (str(row.get("strategy_id") or ""), code)
        counts[key] = counts.get(key, 0) + 1
    return [{"strategy_id": strategy_id, "reason_code": code, "count": n}
            for (strategy_id, code), n in
            sorted(counts.items(), key=lambda kv: -kv[1])]


# ---------------------------------------------------------------------------
# Portfolio Intelligence (Phase A)
# ---------------------------------------------------------------------------


@app.get("/portfolio/state")
def portfolio_state() -> Dict:
    """Portfolio snapshot: gross/net exposure per symbol and strategy,
    concentration, and the realized/unrealized PnL view."""
    from portfolio.investment import portfolio_intelligence
    return portfolio_intelligence.snapshot().as_dict()


@app.get("/portfolio/correlation")
def portfolio_correlation() -> Dict:
    """Cross-strategy PnL correlation matrix over the experience ledger.

    Strategies with fewer pairwise samples are reported as insufficient_data
    rather than fabricated with a number (dashboard honesty).
    """
    from portfolio.correlation import strategy_correlation
    from learning.experience import ledger as _ledger
    return strategy_correlation(ledger_ref=_ledger)


@app.get("/portfolio/allocation")
def portfolio_allocation() -> Dict:
    """Explicit allocation caps plus the gate's live view for every strategy."""
    from portfolio.investment import allocation_board, allocation_gate
    caps = allocation_board.caps()
    live: Dict[str, Dict] = {}
    for sid in sorted(caps):
        decision = allocation_gate.check(sid)
        live[sid] = decision.as_dict()
    return {
        "institutional_default_cap": allocation_board.cap_for("__default__"),
        "explicit_caps": caps,
        "live_gate": live,
    }


@app.post("/portfolio/allocation")
def portfolio_allocation_set(payload: Dict) -> Dict:
    """Set a strategy's capital allocation cap (fraction of equity).

    Widening beyond the institutional default requires ``allow_override=true``
    and is audited. Single authority: only this API mutates allocation state.
    """
    _guard(Entitlement.CAN_MANAGE_RISK)
    from portfolio.investment import (
        MIN_CAP,
        MAX_CAP,
        INSTITUTIONAL_STRATEGY_CAP,
        allocation_board,
    )
    sid = str((payload or {}).get("strategy_id") or "").strip()
    cap = float((payload or {}).get("cap") or 0.0)
    if not sid:
        raise HTTPException(status_code=400, detail="strategy_id is required")
    if not (MIN_CAP <= cap <= MAX_CAP):
        raise HTTPException(
            status_code=400,
            detail=f"cap must be in [{MIN_CAP}, {MAX_CAP}] (fraction of equity)")
    allow_override = bool((payload or {}).get("allow_override"))
    stored = allocation_board.set_cap(sid, cap, allow_override=allow_override)
    if stored is None:
        raise HTTPException(status_code=400, detail="cap out of bounds")
    if not allow_override and cap > INSTITUTIONAL_STRATEGY_CAP:
        stored = INSTITUTIONAL_STRATEGY_CAP
    try:
        identity.record_audit("portfolio", "allocation.set", {
            "strategy_id": sid, "cap": cap, "applied": stored,
            "widened": cap > INSTITUTIONAL_STRATEGY_CAP,
        })
    except Exception:  # noqa: BLE001
        pass
    return {"strategy_id": sid, "cap_applied": stored,
            "clamped_to_institutional": cap > INSTITUTIONAL_STRATEGY_CAP}


@app.delete("/portfolio/allocation/{strategy_id}")
def portfolio_allocation_clear(strategy_id: str) -> Dict:
    """Remove an explicit allocation cap (falls back to institutional default)."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    from portfolio.investment import allocation_board
    removed = allocation_board.clear_cap(strategy_id)
    try:
        identity.record_audit("portfolio", "allocation.clear", {
            "strategy_id": strategy_id, "removed": removed,
        })
    except Exception:  # noqa: BLE001
        pass
    return {"strategy_id": strategy_id, "removed": removed}


@app.get("/portfolio/allocation-engine")
def portfolio_allocation_engine(method: str = "risk_parity") -> Dict:
    """Advisory cross-strategy allocation proposal (S4, read-only).

    Deterministic risk-parity weights over the existing aggregation, damped for
    concentrated correlation and clamped to each strategy's cap. It proposes
    only: nothing is ordered, no cap is mutated. When evidence is insufficient
    it reports ``unavailable`` rather than inventing weights.
    """
    from portfolio.allocation import METHODS, PortfolioAllocationEngine
    from learning.experience import ledger as _ledger
    if method not in METHODS:
        raise HTTPException(
            status_code=400,
            detail=f"unknown method {method!r}; expected one of "
                   f"{', '.join(METHODS)}")
    return PortfolioAllocationEngine(ledger_ref=_ledger).propose(method=method).as_dict()


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------


@app.get("/learning/experiences")
def experiences(limit: int = 200) -> List[Dict]:
    """Most-recent N ExperienceRecords (newest last); bounds dashboard payloads."""
    owner = _tenant_filter()
    ledger.load_from_db(owner_user_id=owner)  # lazy: refill after a restart
    rows = ledger.list(owner_user_id=owner)
    return [r.as_dict() for r in rows[-max(1, limit):]]


@app.get("/learning/stats")
def learning_stats() -> Dict:
    owner = _tenant_filter()
    # lazy: refill from persistence after a restart (same as /learning/experiences)
    ledger.load_from_db(owner_user_id=owner)
    return ledger.stats(owner_user_id=owner)


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------


@app.post("/system/expire-check")
def run_expiry_check() -> Dict:
    _guard(Entitlement.CAN_MANAGE_RISK)
    try:
        expired = identity.check_expirations()
    except Exception as exc:
        log.exception("manual subscription expiry check failed")
        raise HTTPException(
            status_code=500, detail="subscription expiry check failed") from exc
    return {"expired_users": expired}


def _visible_audit_entries(limit: int = 100) -> List:
    """Audit rows the acting principal may see (Phase 4 tenant isolation).

    The deployment principal (identity.principal_user_id()) sees the full
    trail: the audit log is the operator's governance record, and the
    dashboard's Governance view reads it as the operator. Any other tenant
    sees only rows that concern it -- rows it acted on, or rows about an
    account it owns. Bootstrap (no principal at all) sees everything: with
    no principal configured there is nothing to protect, matching _own().
    """
    entries = identity.audit_log(limit)
    principal = owner_scope() or identity.principal_user_id()
    if principal is None or principal == identity.principal_user_id():
        return entries
    try:
        from persistence.repositories_accounts import AccountRegistryRepository

        owned = {str(r.get("account_id") or "")
                 for r in AccountRegistryRepository().list_all()
                 if str(r.get("owner_user_id") or "") == principal}
    except Exception:  # noqa: BLE001 - an unreadable registry denies, not leaks
        owned = set()
    return [e for e in entries
            if str(getattr(e, "actor", "") or "") == principal
            or str(getattr(e, "account_id", "") or "") in owned
            or (str(getattr(e, "object_type", "") or "") == "Account"
                and str(getattr(e, "object_id", "") or "") in owned)]


@app.get("/audit")
def get_audit(limit: int = 100) -> List[Dict]:
    return [e.as_dict() for e in _visible_audit_entries(limit)]


# ---------------------------------------------------------------------------
# Performance & Alerts
# ---------------------------------------------------------------------------


@app.get("/performance")
def performance_report(ownership: Optional[str] = None) -> Dict:
    """M8.5: performance attribution refuses to mix ownership classes.

    ``ownership`` may be "system" (default, runtime decisions) or "manual"
    (operator-entered records). Without it the report exposes both sides so
    accountability never bleeds across the two tracks.
    """
    ledger.load_from_db()  # L4: hydrate like /learning/experiences
    if ownership in ("system", "manual"):
        report = attributor.generate(ownership=ownership).as_dict()
        report["by_strategy"] = attributor.by_strategy(ownership=ownership)
        return report
    return {
        "system": attributor.generate(ownership="system").as_dict(),
        "manual": attributor.generate(ownership="manual").as_dict(),
        "by_strategy": attributor.by_strategy(),
        "note": ("system vs manual owned PnL are attributed separately "
                 "and are never merged"),
    }


# ---------------------------------------------------------------------------
# Company -- P&L attribution (S8 AI Company)
# ---------------------------------------------------------------------------


def _pnl_attribution():
    from company.pnl_attribution import PnLAttribution
    return PnLAttribution(asset_layer=_asset_layer())


@app.get("/company/pnl-attribution")
def company_pnl_attribution(ownership: Optional[str] = None) -> Dict:
    """S8: where realised PnL came from and who is accountable (read-only).

    Rolls the per-strategy realised PnL up to its desk (strategy family) and its
    accountable owner, so the AI company's revenue is attributable. Honest:
    strategies with no recorded owner roll into ``unattributed`` and thin
    evidence is marked ``proven=False`` -- never dressed up as a track record.
    This is accountability, not authority (no trade permission).
    """
    ledger.load_from_db()
    ownership = ownership if ownership in ("system", "manual") else None
    return _pnl_attribution().report(ownership=ownership)


@app.post("/alerts/test")
def send_test_alert(payload: Dict) -> Dict:
    _guard(Entitlement.CAN_MANAGE_RISK)
    message = payload.get("message", "TraderAIG test alert")
    enabled = alerts.enabled
    if not enabled:
        return {"sent": False,
                "reason": "telegram not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID)"}
    sent = alerts._send_telegram(message)
    return {"sent": sent, "configured": True}


# ---------------------------------------------------------------------------
# Per-user risk policy
# ---------------------------------------------------------------------------


@app.put("/users/{user_id}/risk-policy")
def set_user_risk_policy(user_id: str, payload: Dict) -> Dict:
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=user_id)
    _own(user_id, action="write the risk policy of")
    allowed_fields = {
        "max_risk_per_trade", "max_daily_loss", "max_drawdown",
        "max_open_positions", "max_leverage", "require_stop_loss",
        "drawdown_mode", "drawdown_lab_cap_r", "drawdown_gov_cap_r",
        "drawdown_gov_override",
    }
    unknown = set(payload) - allowed_fields
    if unknown:
        raise HTTPException(status_code=400,
                            detail=f"unknown policy fields: {sorted(unknown)}")
    policy = RiskPolicy(**{k: v for k, v in payload.items()
                           if k in allowed_fields})
    identity.set_risk_policy(user_id, policy)
    return identity.get_user(user_id).risk_policy.as_dict()


@app.get("/users/{user_id}/risk-policy")
def get_user_risk_policy(user_id: str) -> Dict:
    _own(user_id, action="read the risk policy of")
    user = identity.get_user(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    return user.risk_policy.as_dict()


# ---------------------------------------------------------------------------
# CEX gateway (paper/testnet-first; live gated OFF by default)
# ---------------------------------------------------------------------------


@app.get("/cex/status")
def cex_status() -> Dict:
    from execution.cex.gateway import cex_gateway
    return cex_gateway.status()


@app.get("/cex/venues")
def cex_venues() -> Dict:
    from core.config import settings
    from execution.cex import venues as cex_venues_mod
    return {
        "available": list(cex_venues_mod._VENUES.keys()),
        "selected": settings.cex.venue,
    }


@app.get("/cex/positions")
def cex_positions() -> List[Dict]:
    return [p.as_dict() for p in _caller_state().open_positions()]


@app.post("/cex/paper/execute")
def cex_paper_execute(payload: Dict) -> Dict:
    """Paper-only on-demand candidate execution (no live gate involved)."""
    _guard(Entitlement.CAN_TRADE)
    from core.contracts import TradeDirection
    from core.config import settings
    from decision.thesis import TradeCandidate
    from execution.cex.gateway import CexGateway
    from execution.cex.venues import build_venue
    from risk.governor import RiskDecision, RiskDecisionKind

    candidate = TradeCandidate(
        candidate_id=payload.get("candidate_id", "manual-cex"),
        thesis_id=payload.get("thesis_id", "no-thesis"),
        symbol=payload.get("symbol", "BTCUSDT"),
        direction=TradeDirection(payload.get("direction", "long")),
        entry=float(payload.get("entry", 0.0)),
        stop_loss=float(payload.get("stop_loss", 0.0)),
        take_profit=float(payload.get("take_profit", 0.0)),
        size=float(payload.get("size", 0.001)),
        risk_reward=float(payload.get("risk_reward", 1.0)),
        confidence=float(payload.get("confidence", 0.5)),
    )
    decision = RiskDecision(
        decision_id="manual",
        candidate_id=candidate.candidate_id,
        kind=RiskDecisionKind.APPROVED,
        reason="manual paper execute",
    )
    paper_gateway = CexGateway(
        venue=build_venue(settings.cex.venue, mode="paper"))
    ticket = paper_gateway.execute(candidate, decision)
    return {"ticket": getattr(ticket, "__dict__", ticket),
            "status": paper_gateway.status()}


@app.get("/cex/engine")
def cex_engine_status() -> Dict:
    """Status of the CEX live engine (watch loop + venue gate)."""
    from operations.cex_engine import cex_live_engine
    return cex_live_engine.status()


@app.post("/cex/engine/start")
def cex_engine_start(payload: Dict) -> Dict:
    """Start the CEX feed loop. Defaults to paper watch; venue orders only
    when the gate is explicitly armed (CEX_MODE/CEX_LIVE_ALLOWED/keys)."""
    _guard(Entitlement.CAN_TRADE)
    from operations.cex_engine import cex_live_engine
    interval = float(payload.get("interval", 15))
    symbols = payload.get("symbols")
    started = cex_live_engine.start(interval)
    st = cex_live_engine.status()
    return {"started": started, "interval": interval,
            "symbols": symbols or st.get("symbols"), "status": st}


@app.post("/cex/engine/stop")
def cex_engine_stop() -> Dict:
    _guard(Entitlement.CAN_TRADE)
    from operations.cex_engine import cex_live_engine
    cex_live_engine.stop()
    return {"stopped": True, "status": cex_live_engine.status()}


@app.get("/paper/engine")
def paper_engine_status() -> Dict:
    """Status of the in-process paper watch (no venue orders exist on this path).

    Read-only, so it is not entitlement-gated: the operator must be able to
    SEE that the paper desk is off without holding CAN_TRADE, and the payload
    contains no position, credential or order data.
    """
    from operations.live_engine import paper_engine
    return paper_engine.status()


@app.post("/paper/engine/start")
def paper_engine_start(payload: Dict) -> Dict:
    """Start the paper decision loop in this process.

    The same `LiveEngine(paper=True)` the `--paper` flag used to build in a
    second uvicorn, now sharing the API's one market plane and canonical state.
    `paper=True` is not a label: each symbol gets a `PaperExecutor` desk, so an
    approved candidate is filled on paper and no order path to the venue is
    ever constructed.

    Starting the paper desk refuses while a live desk is running: one
    account is traded once, and a routine re-assert (boot, Host rails)
    must never silently kill the live engine. Stop the live desk first,
    or pass force=true to switch desks explicitly. A paper desk that is
    already running is a no-op.
    """
    _guard(Entitlement.CAN_TRADE)
    from operations.live_engine import live_engine, paper_engine
    interval = float(payload.get("interval", 30))
    if paper_engine is not None and paper_engine.status().get("running"):
        st = paper_engine.status()
        return {"started": True, "interval": interval,
                "symbols": st.get("symbols"), "status": st}
    if live_engine is not None and live_engine is not paper_engine:
        if live_engine.status().get("running"):
            if not bool(payload.get("force")):
                raise HTTPException(
                    status_code=409,
                    detail="live engine is running; stop it first "
                           "(or pass force=true to switch desks)")
            live_engine.stop(reason="paper desk requested with force",
                             caller="paper-start")
    started = paper_engine.start(interval)
    st = paper_engine.status()
    return {"started": started, "interval": interval,
            "symbols": st.get("symbols"), "status": st}


@app.post("/paper/engine/stop")
def paper_engine_stop() -> Dict:
    _guard(Entitlement.CAN_TRADE)
    from operations.live_engine import paper_engine
    paper_engine.stop()
    return {"stopped": True, "status": paper_engine.status()}


# ---------------------------------------------------------------------------
# Live MT5 execution (real venue orders) -- OFF unless explicitly armed
# ---------------------------------------------------------------------------

@app.get("/mt5/engine")
def mt5_engine_status(account_id: Optional[str] = None) -> Dict:
    """Whether real MT5 execution is armed, and what would let it trade.

    Read-only and not entitlement-gated, for the same reason as
    `/paper/engine`: an operator must be able to see that live trading is NOT
    armed without holding CAN_TRADE. The payload carries arm state, the
    promotion-cleared strategies, launch evidence, and engine status -- no
    position, credential or order data.

    `would_start` is true only when the arm flag, an eligible strategy, and all
    measured launch evidence pass. The evidence checks are read-only and the
    endpoint never arms or starts the engine.

    `account_id` (optional query) names the engine to report (Option A
    registry). Without it the configured account's singleton engine is
    reported, exactly as before.
    """
    from operations.live_engine import live_engine_readiness

    return live_engine_readiness(account_id)


# -- Live-trading state bridge (Phase 1, bundle §3) ----------------------
# The device is the source of truth for live-trading state. The device
# pushes snapshots to the cloud and polls for pending deferred requests;
# the site reads snapshots here. The cloud never initiates a connection
# to the device, and the device backend stays localhost-only.


def _live_state_device_token(request: Request) -> None:
    """Machine-to-machine auth for the device->cloud bridge.

    The token is a provisioned env secret (TRADERAIG_LIVE_STATE_TOKEN);
    the value is never generated, printed, or stored by this code. A
    missing env value means the bridge is not configured: every
    device-side call refuses (503), never falls back to open access.
    """
    from operations.live_state import (
        LIVE_STATE_TOKEN_ENV, device_token_valid)

    expected = os.getenv(LIVE_STATE_TOKEN_ENV, "")
    if not expected:
        raise HTTPException(
            status_code=503, detail="live-state bridge is not configured")
    if not device_token_valid(request.headers.get("authorization", ""),
                              expected=expected):
        raise HTTPException(
            status_code=401, detail="invalid live-state token")


@app.post("/live-state/snapshots")
def receive_live_state_snapshot(request: Request, payload: Dict) -> Dict:
    """Accept one device-pushed live-trading snapshot (device auth only).

    The snapshot is keyed by its venue identity (venue_login +
    venue_server), resolved here against the cloud accounts table:
    device and cloud use different account_id namespaces for the same
    account, so the device id in the payload can never be the storage
    key. A venue identity with no cloud account is refused (404) and
    nothing is stored. The device account_id travels inside the payload
    for audit only.
    """
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import LiveStateRepository
    from persistence.repositories_accounts import AccountRegistryRepository

    _live_state_device_token(request)
    account_id = str((payload or {}).get("account_id") or "").strip()
    snapshot = (payload or {}).get("payload")
    if not account_id or not isinstance(snapshot, dict):
        raise HTTPException(
            status_code=400,
            detail="account_id and a payload object are required")
    venue = str(snapshot.get("venue") or "mt5").strip().lower()
    if venue != "mt5":
        raise HTTPException(
            status_code=400, detail="live-state bridge is MT5-only")
    venue_login = str(snapshot.get("venue_login") or "").strip()
    venue_server = str(snapshot.get("venue_server") or "").strip()
    if not venue_login or not venue_server:
        raise HTTPException(
            status_code=400,
            detail="venue_login and venue_server are required in the snapshot")
    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    received_at = float((payload or {}).get("received_at") or time.time())
    source = str((payload or {}).get("source") or "device")
    session = make_live_session()
    try:
        cloud_account = AccountRegistryRepository(session).get_by_identity(
            "mt5", venue_login, venue_server)
        if cloud_account is None:
            raise HTTPException(
                status_code=404,
                detail="unknown venue identity: no cloud account matches "
                       "this MT5 login/server")
        cloud_account_id = str(cloud_account["account_id"])
        saved = LiveStateRepository(session).save_snapshot(
            cloud_account_id, snapshot, received_at=received_at,
            source=source)
    finally:
        session.close()
    return {"ok": True, "account_id": cloud_account_id,
            "device_account_id": account_id,
            "received_at": saved["received_at"], "source": saved["source"]}


@app.get("/live-state/snapshots/{account_id}")
def get_live_state_snapshot(account_id: str) -> Dict:
    """The device's latest live-trading snapshot for an owned account.

    A missing or stale snapshot is reported as unavailable, never as
    unauthorized: the cloud does not hold this account's live-trading
    truth (bundle §3.3). The site shows "unavailable" and must not
    read the cloud's own authorization row in its place.
    """
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import LiveStateRepository
    from operations.live_state import (
        SNAPSHOT_MAX_AGE_SECONDS, snapshot_state)

    principal, access = _account_risk_policy_access(account_id)
    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    session = make_live_session()
    try:
        snapshot = LiveStateRepository(session).get_snapshot(account_id)
    finally:
        session.close()
    freshness = snapshot_state(snapshot)
    return {
        "account_id": account_id,
        "state": freshness,
        "fresh": freshness == "fresh",
        "max_age_seconds": SNAPSHOT_MAX_AGE_SECONDS,
        "snapshot": snapshot["payload"] if snapshot else None,
        "received_at": snapshot["received_at"] if snapshot else None,
        "source": snapshot["source"] if snapshot else None,
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.get("/live-state/grant-requests/pending")
def list_pending_live_grant_requests(request: Request) -> Dict:
    """Pending deferred requests, for the device poller (device auth only)."""
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import LiveGrantRequestRepository

    _live_state_device_token(request)
    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    session = make_live_session()
    try:
        requests = LiveGrantRequestRepository(session).list_pending()
    finally:
        session.close()
    return {"requests": requests}


@app.post("/live-state/grant-requests/{request_id}/resolve")
def resolve_live_grant_request(request: Request, request_id: str,
                               payload: Dict) -> Dict:
    """Record the device's outcome for one deferred request (device auth only).

    Idempotent: resolving an already-resolved row returns its current
    state instead of a second outcome.
    """
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import LiveGrantRequestRepository

    _live_state_device_token(request)
    status = str((payload or {}).get("status") or "").strip().lower()
    if status not in ("granted", "refused"):
        raise HTTPException(
            status_code=400, detail="status must be granted or refused")
    reason = str((payload or {}).get("reason") or "")
    resolved_by = str((payload or {}).get("resolved_by") or "device")
    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    session = make_live_session()
    try:
        repo = LiveGrantRequestRepository(session)
        result = repo.resolve(
            request_id, status=status, reason=reason,
            resolved_by=resolved_by, resolved_at=time.time())
        if result is None:
            existing = repo.get_request(request_id)
            if existing is None:
                raise HTTPException(status_code=404, detail="unknown request")
            result = existing
    finally:
        session.close()
    return result


@app.get("/live-state/bybit-testnet/pending")
def pending_bybit_testnet_enrolment(request: Request) -> Dict:
    """Pending operator-submitted Bybit testnet pair (device auth only).

    This response is the ONE place the pair travels: from the cloud
    vault, over the bridge, straight into the device vault. Nothing
    here grants clearance, consent or execution.
    """
    from core.secrets_vault import vault
    from operations import bybit_testnet_enrolment as enrolment

    _live_state_device_token(request)
    return enrolment.pending_payload(vault)


@app.post("/live-state/bybit-testnet/resolve")
def resolve_bybit_testnet_enrolment(request: Request,
                                    payload: Dict) -> Dict:
    """Record the device enrolment outcome (device auth only).

    ``enrolled`` erases the cloud copy: the device vault is the
    credential's only home now. ``refused`` keeps the pair queued
    with the named reason. Idempotent. No clearance or consent.
    """
    from core.secrets_vault import vault
    from operations import bybit_testnet_enrolment as enrolment

    _live_state_device_token(request)
    body = payload or {}
    try:
        result = enrolment.resolve(
            vault, str(body.get("status") or ""),
            reason=str(body.get("reason") or ""))
    except enrolment.EnrolmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    _refresh_vault_consumers()
    try:
        identity.record_audit(
            "device", "bybit_testnet.enrolment_resolved", "Secret",
            "cex.bybit.demo",
            {"status": str(body.get("status") or ""),
             "credential_erased": bool(result.get("credential_erased"))})
    except Exception:  # noqa: BLE001
        pass
    return result


@app.get("/live-state/bybit-live/pending")
def pending_bybit_live_enrolment(request: Request) -> Dict:
    """Pending operator-submitted Bybit live pair (device auth only)."""
    from core.secrets_vault import vault
    from operations import bybit_live_enrolment as enrolment

    _live_state_device_token(request)
    return enrolment.pending_payload(vault)


@app.post("/live-state/bybit-live/resolve")
def resolve_bybit_live_enrolment(request: Request,
                                 payload: Dict) -> Dict:
    """Record live enrolment outcome; enrolled erases cloud copy."""
    from core.secrets_vault import vault
    from operations import bybit_live_enrolment as enrolment

    _live_state_device_token(request)
    body = payload or {}
    try:
        result = enrolment.resolve(
            vault, str(body.get("status") or ""),
            reason=str(body.get("reason") or ""))
    except enrolment.EnrolmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    _refresh_vault_consumers()
    try:
        identity.record_audit(
            "device", "bybit_live.enrolment_resolved", "Secret",
            "cex.bybit",
            {"status": str(body.get("status") or ""),
             "credential_erased": bool(result.get("credential_erased")),
             "clearance_granted": False,
             "consent_granted": False,
             "execution_locked": True})
    except Exception:  # noqa: BLE001
        pass
    return result


@app.get("/live-state/link-sync/pending")
def list_pending_link_sync(request: Request) -> Dict:
    """Pending cloud->device link-sync rows, for the device poller.

    Device auth only. This response is the ONE place a queued
    credential travels: resolved live from the cloud vault, over the
    bridge, straight into the unified entry on the device. A row
    whose credential is no longer complete is reported with an empty
    password so the device refuses it by name instead of guessing.
    Nothing here grants consent or starts a worker.
    """
    from accounts.registry import CredentialService
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import Mt5LinkSyncRequestRepository

    _live_state_device_token(request)
    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    session = make_live_session()
    try:
        rows = Mt5LinkSyncRequestRepository(session).list_pending()
    finally:
        session.close()
    creds = CredentialService()
    requests = []
    for row in rows:
        values = creds.resolve_for_account("mt5", row["account_id"])
        requests.append({
            **row,
            "credentials": {
                "login": values.get("login") or row["venue_login"],
                "password": values.get("password") or "",
                "server": values.get("server") or row["venue_server"],
            },
        })
    return {"requests": requests}


@app.post("/live-state/link-sync/{request_id}/resolve")
def resolve_link_sync(request: Request, request_id: str,
                      payload: Dict) -> Dict:
    """Record the device's link-sync outcome (device auth only).

    ``verified`` flips the cloud account's declared state to
    verified (terminal fingerprint + environment as reported by the
    device probe) and erases the cloud credential: the device vault
    is its only home now. ``refused`` keeps ``stored_unverified``
    with the refusal as the declared reason and erases the refused
    credential. ``deferred`` records the attempt and leaves the row
    pending with the credential retained, declared. Idempotent:
    resolving an already-resolved row returns its current state and
    the erase runs once. No consent is granted here, ever.
    """
    from accounts import verification as verification_state
    from accounts.registry import CredentialService
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import Mt5LinkSyncRequestRepository
    from persistence.repositories_accounts import AccountRegistryRepository

    _live_state_device_token(request)
    status = str((payload or {}).get("status") or "").strip().lower()
    if status not in ("verified", "refused", "deferred"):
        raise HTTPException(
            status_code=400,
            detail="status must be verified, refused or deferred")
    reason = str((payload or {}).get("reason") or "")
    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    session = make_live_session()
    try:
        repo = Mt5LinkSyncRequestRepository(session)
        existing = repo.get_request(request_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="unknown request")
        if existing["status"] != "pending":
            return existing
        if status == "deferred":
            return repo.defer(request_id, reason=reason)
        # Terminal outcome: erase the cloud credential first, so a
        # crash between erase and resolve re-runs the device poll
        # against an empty credential and refuses by name rather
        # than leaving a confirmed secret sitting in the cloud.
        erased = CredentialService().clear("mt5", existing["account_id"])
        result = repo.resolve(
            request_id, status=status, reason=reason,
            device_account_id=str(
                (payload or {}).get("device_account_id") or ""),
            credential_erased=erased > 0,
            resolved_by=str((payload or {}).get("resolved_by")
                            or "device"),
            resolved_at=time.time())
        accounts_repo = AccountRegistryRepository(session)
        if status == "verified":
            verification_state.persist(
                accounts_repo, existing["account_id"],
                verification_state.verified_record(
                    terminal_identity=str(
                        (payload or {}).get("terminal_identity") or ""),
                    environment=(payload or {}).get(
                        "account_environment")))
        else:
            verification_state.persist(
                accounts_repo, existing["account_id"],
                verification_state.stored_unverified_record(
                    f"device_refused:{reason}" if reason
                    else "device_refused"))
    finally:
        session.close()
    identity.record_audit(
        existing["owner_user_id"], "account.link_sync.resolved",
        "Account", existing["account_id"],
        {"request_id": request_id, "status": status,
         "credential_erased": bool(result.get("credential_erased"))},
        account_id=existing["account_id"])
    return result



# -- Device identity provisioning wiring (flag-gated, default off) -------
# Cloud enqueue for the acting principal only; the device pulls on the
# poll cadence and reports applied/refused/deferred. Owner definition
# only: no credential, live consent, clearance or invitation travels
# here, and with the flag off every route refuses by name.


def _identity_wiring_call(fn):
    from accounts.device_identity_provisioning import (
        DeviceIdentityError)
    from persistence.db import make_live_session, persistence_enabled

    if not persistence_enabled():
        raise HTTPException(
            status_code=503, detail="persistence is unavailable")
    session = make_live_session()
    try:
        return fn(session)
    except DeviceIdentityError as exc:
        raise HTTPException(status_code=409, detail={
            "code": exc.code, "message": str(exc),
            "live_effect": "none"}) from exc
    finally:
        session.close()


@app.post("/device-identity/requests")
def enqueue_device_identity_request(payload: Dict) -> Dict:
    """Queue provisioning for the acting principal (own identity)."""
    from accounts.device_identity_wiring import (
        cloud_enqueue_identity_request)

    principal = _acting_actor()
    return _identity_wiring_call(
        lambda session: cloud_enqueue_identity_request(
            session, principal=principal or "", payload=payload or {}))


@app.get("/live-state/device-identity/pending")
def list_pending_device_identity(request: Request) -> Dict:
    """Pending identity-provisioning rows, for the device poller."""
    from accounts.device_identity_wiring import (
        pending_identity_requests)

    _live_state_device_token(request)
    return {"requests": _identity_wiring_call(
        lambda session: pending_identity_requests(session))}


@app.post("/live-state/device-identity/{request_id}/resolve")
def resolve_device_identity(request: Request, request_id: str,
                            payload: Dict) -> Dict:
    """Record the device outcome (device auth only)."""
    from accounts.device_identity_wiring import (
        resolve_identity_request)

    _live_state_device_token(request)
    return _identity_wiring_call(
        lambda session: resolve_identity_request(
            session, request_id=request_id,
            status=str((payload or {}).get("status") or ""),
            outcome_code=str(
                (payload or {}).get("outcome_code") or "")))


# ---------------------------------------------------------------------------
# Cloud mirror (design §3): display-only snapshots the device publishes.
#
# One-way only. The cloud NEVER governs from these snapshots: no step_down,
# no evaluation module, no ReviewLoop, no stage change reads them. POSTs
# are device-authenticated with the bridge token (same as the live-state
# POSTs); GETs are session-gated reads like any other read. There is no
# write path from the cloud back to the device anywhere in this section.
# ---------------------------------------------------------------------------


def _mirror_envelope(request: Request, payload: Dict) -> Dict:
    """Validate the mirror envelope and stamp received_at (device auth)."""
    from operations.live_state import snapshot_state

    _live_state_device_token(request)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be an object")
    if payload.get("source") != "device":
        raise HTTPException(status_code=400,
                            detail="source must be device")
    if not isinstance(payload.get("payload"), dict):
        raise HTTPException(status_code=400, detail="payload is required")
    received_at = float((payload or {}).get("received_at") or time.time())
    return {"payload": payload["payload"], "received_at": received_at,
            "state": snapshot_state({"received_at": received_at})}


@app.post("/mirror/lab-summary")
def receive_mirror_lab_summary(request: Request, payload: Dict) -> Dict:
    """Store a device-pushed lab summary (design §3.1, device auth only).

    The summary is counts per stage/asset + the paper list + the registry
    hash -- the full 245-entry registry is never carried and never stored.
    The content_hash is verified before the row is written; a mismatch is
    refused and never stored.
    """
    from operations.mirror import validate_lab_summary
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    envelope = _mirror_envelope(request, payload)
    inner = envelope["payload"]
    error = validate_lab_summary(inner)
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        MirrorRepository(session).save_lab_summary(
            inner, received_at=envelope["received_at"])
    finally:
        session.close()
    return {"ok": True, "state": envelope["state"],
            "received_at": envelope["received_at"]}


@app.get("/mirror/lab-summary")
def get_mirror_lab_summary() -> Dict:
    """Latest lab summary, with provenance (session-gated read).

    When nothing has ever been published the payload is null and the
    state is "missing": the site renders the provenance line, never a
    silent zero.
    """
    from operations.live_state import snapshot_state
    from operations.mirror import MIRROR_MAX_AGE_SECONDS
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    if not persistence_enabled():
        return {"ok": True, "payload": None, "received_at": None,
                "state": "missing",
                "provenance": "no lab summary published yet"}
    session = make_live_session()
    try:
        entry = MirrorRepository(session).get_latest_lab_summary()
    finally:
        session.close()
    if entry is None:
        return {"ok": True, "payload": None, "received_at": None,
                "state": "missing",
                "provenance": "no lab summary published yet"}
    freshness = snapshot_state({"received_at": entry["received_at"]},
                               max_age_seconds=MIRROR_MAX_AGE_SECONDS)
    return {"ok": True, "payload": entry["payload"],
            "received_at": entry["received_at"], "state": freshness,
            "provenance": _mirror_provenance(entry)}


@app.post("/mirror/venue-candles")
def receive_mirror_venue_candles(request: Request, payload: Dict) -> Dict:
    """Store a device-pushed venue window (design §3.2b, device auth only).

    Venue MT5 bars are stored here and ONLY here: they are never mixed
    into the canonical plane and never served by /market/candles.
    """
    from operations.mirror import validate_venue_candles
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    envelope = _mirror_envelope(request, payload)
    inner = envelope["payload"]
    error = validate_venue_candles(inner)
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        MirrorRepository(session).save_venue_candles(
            str(inner.get("symbol") or ""), str(inner.get("timeframe") or ""),
            inner, received_at=envelope["received_at"],
            venue=str(inner.get("venue") or "mt5"))
    finally:
        session.close()
    return {"ok": True, "state": envelope["state"],
            "received_at": envelope["received_at"]}


@app.post("/mirror/account-trips")
def receive_mirror_account_trips(request: Request, payload: Dict) -> Dict:
    """Store a sanitized per-account trips window (device auth only).

    Alias + opaque hashed key + whitelisted fields; validate refuses
    any login/server/credential field. Display only.
    """
    from operations.mirror import validate_account_trips
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    envelope = _mirror_envelope(request, payload)
    inner = envelope["payload"]
    error = validate_account_trips(inner)
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        MirrorRepository(session).save_account_trips(
            inner, received_at=envelope["received_at"])
    finally:
        session.close()
    return {"ok": True, "state": envelope["state"],
            "received_at": envelope["received_at"]}


@app.post("/mirror/execution-telemetry")
def receive_mirror_execution_telemetry(
        request: Request, payload: Dict) -> Dict:
    """Store device-pushed sanitized execution telemetry (device auth).

    Alias + opaque hashes + allowlisted metrics only; the store
    validator refuses login/server/credential/order fields by
    name. Behind TRADERAIG_EXECUTION_TELEMETRY on the cloud too:
    flag off refuses by name and stores nothing. Display only --
    the cloud never governs from mirrored telemetry.
    """
    from operations.execution_telemetry_mirror import (
        receive_execution_telemetry_mirror,
        validate_execution_telemetry_mirror)
    from operations.execution_telemetry_wiring import (
        TelemetryError, telemetry_enabled_by_env)
    from persistence.db import make_live_session, persistence_enabled

    envelope = _mirror_envelope(request, payload)
    if not telemetry_enabled_by_env():
        raise HTTPException(
            status_code=409,
            detail="execution_telemetry_disabled")
    inner = envelope["payload"]
    error = validate_execution_telemetry_mirror(inner)
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        result = receive_execution_telemetry_mirror(
            session, inner, enabled=True)
    except TelemetryError as exc:
        raise HTTPException(
            status_code=409, detail=exc.code) from exc
    finally:
        session.close()
    return {"ok": True, "state": envelope["state"],
            "received_at": envelope["received_at"],
            "created": result["created"],
            "existing": result["existing"],
            "records": result["records"],
            "live_effect": "none"}


@app.get("/mirror/venue-candles")
def get_mirror_venue_candles(symbol: str = "",
                             timeframe: str = "M15",
                             venue: str = "mt5") -> Dict:
    """Latest venue window for one venue + symbol + timeframe.

    The venue stream is 2x-timeframe fresh (M1 -> 2 min, M15 -> 30 min),
    which is the state rule applied here; the provenance line names the
    source and the age so the site never shows venue bars as live when
    they are stale. ``venue`` defaults to "mt5" so the existing site
    call (symbol + timeframe only) keeps reading the December stream.
    """
    from operations.mirror import MIRROR_VENUE_TIMEFRAME, timeframe_seconds
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    symbol = str(symbol or "").strip().upper()
    timeframe = str(timeframe or "").strip().upper() or MIRROR_VENUE_TIMEFRAME
    venue = str(venue or "").strip().lower() or "mt5"
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    if not persistence_enabled():
        return {"ok": True, "payload": None, "received_at": None,
                "state": "missing",
                "provenance": "no venue candles published yet"}
    session = make_live_session()
    try:
        entry = MirrorRepository(session).get_latest_venue_candles(
            symbol, timeframe, venue=venue)
    finally:
        session.close()
    if entry is None:
        return {"ok": True, "payload": None, "received_at": None,
                "state": "missing",
                "provenance": "no venue candles published yet"}
    age = max(0.0, time.time() - float(entry["received_at"]))
    freshness = "fresh" if age <= 2 * timeframe_seconds(timeframe) else "stale"
    return {"ok": True, "payload": entry["payload"],
            "received_at": entry["received_at"], "state": freshness,
            "provenance": _mirror_provenance(entry)}


@app.post("/mirror/alert-window")
def receive_mirror_alert_window(request: Request, payload: Dict) -> Dict:
    """Store one alert's evaluation bar window (design §2.2, device auth).

    The window is the alert's own bars, written with the alert: the
    single source of truth for the chart-measured outcome. The alert
    record itself is emitted by the evaluator in step (b); this route
    stores bars only, never a decision.
    """
    from operations.mirror import validate_alert_window
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    envelope = _mirror_envelope(request, payload)
    inner = envelope["payload"]
    error = validate_alert_window(inner)
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        MirrorRepository(session).save_alert_window(
            str(inner.get("alert_id") or ""),
            inner, received_at=envelope["received_at"])
    finally:
        session.close()
    return {"ok": True, "state": envelope["state"],
            "received_at": envelope["received_at"]}


@app.post("/mirror/alert-window/append")
def append_mirror_alert_window(request: Request, payload: Dict) -> Dict:
    """Append post-issue bars to a stored alert window (design §2.2).

    The outcome job (step c) calls this as new venue bars arrive. It
    never creates a window: 404 when the alert has none — the evaluator
    must write the window first.
    """
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    envelope = _mirror_envelope(request, payload)
    inner = envelope["payload"]
    alert_id = str(inner.get("alert_id") or "").strip()
    if not alert_id:
        raise HTTPException(status_code=400, detail="alert_id is required")
    bars = inner.get("bars")
    if not isinstance(bars, list) or not bars:
        raise HTTPException(status_code=400,
                            detail="bars must be a non-empty list")
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        try:
            entry = MirrorRepository(session).append_alert_bars(
                alert_id, bars, received_at=envelope["received_at"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    finally:
        session.close()
    if entry is None:
        raise HTTPException(status_code=404,
                            detail="no stored window for alert_id")
    return {"ok": True,
            "bars": len(entry["payload"].get("bars") or []),
            "last_bar_time": entry["payload"].get("last_bar_time"),
            "state": envelope["state"],
            "received_at": envelope["received_at"]}


@app.get("/mirror/alert-window")
def get_mirror_alert_window(alert_id: str = "") -> Dict:
    """One alert's stored evaluation window, with bar freshness.

    Freshness is bar recency (2x the window's timeframe): a window
    whose last bar is older than that has gone stale and measurement
    stops — the site shows the state line, never a silent number.
    """
    from operations.mirror import alert_window_state
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    alert_id = str(alert_id or "").strip()
    if not alert_id:
        raise HTTPException(status_code=400, detail="alert_id is required")
    if not persistence_enabled():
        return {"ok": True, "payload": None, "received_at": None,
                "state": "missing",
                "provenance": "no alert window published yet"}
    session = make_live_session()
    try:
        entry = MirrorRepository(session).get_alert_window(alert_id)
    finally:
        session.close()
    if entry is None:
        return {"ok": True, "payload": None, "received_at": None,
                "state": "missing",
                "provenance": "no alert window published yet"}
    payload = entry["payload"]
    freshness = alert_window_state(payload.get("last_bar_time"),
                                   str(payload.get("timeframe") or ""))
    return {"ok": True, "payload": payload,
            "received_at": entry["received_at"], "state": freshness,
            "provenance": _mirror_provenance(entry)}


@app.post("/mirror/alert")
def receive_mirror_alert(request: Request, payload: Dict) -> Dict:
    """Store one alert event in the register (design §1/§10, device auth).

    The record is the recommendation as issued (status ``open``); its
    evaluation bars live in the window (POST /mirror/alert-window), never
    here. The pusher writes the window first: a record without its window
    is unmeasurable (design §5), so a record is never stored alone.
    """
    from operations.mirror import validate_alert_record
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    envelope = _mirror_envelope(request, payload)
    inner = envelope["payload"]
    error = validate_alert_record(inner)
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        MirrorRepository(session).save_alert_record(
            str(inner.get("alert_id") or ""),
            inner, received_at=envelope["received_at"])
    finally:
        session.close()
    return {"ok": True, "state": envelope["state"],
            "received_at": envelope["received_at"]}


@app.post("/mirror/alert/outcome")
def receive_mirror_alert_outcome(request: Request, payload: Dict) -> Dict:
    """Settle one alert with its measured outcome (design §10, step (c)).

    Device auth. The record must already exist (404); a settled
    record is final (409); a tampered identity or a bad outcome
    block is refused (400). The outcome never rewrites the
    recommendation -- only the status and the outcome block move.
    """
    from operations.mirror import validate_settled_alert_record
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    envelope = _mirror_envelope(request, payload)
    inner = envelope["payload"]
    alert_id = str(inner.get("alert_id") or "").strip()
    if not alert_id:
        raise HTTPException(status_code=400, detail="alert_id is required")
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        repo = MirrorRepository(session)
        entry = repo.get_alert_record(alert_id)
        if entry is None:
            raise HTTPException(status_code=404,
                                detail="unknown alert: %s" % alert_id)
        stored = entry["payload"]
        stored_status = str(stored.get("status") or "")
        error = validate_settled_alert_record(
            inner, stored_status=stored_status, stored=stored)
        if error is not None:
            if "already settled" in error:
                raise HTTPException(status_code=409, detail=error)
            raise HTTPException(status_code=400, detail=error)
        repo.save_alert_record(alert_id, inner,
                               received_at=envelope["received_at"])
    finally:
        session.close()
    return {"ok": True, "state": envelope["state"],
            "received_at": envelope["received_at"]}


@app.post("/mirror/alert/revoke")
def receive_mirror_alert_revoke(request: Request, payload: Dict) -> Dict:
    """Revoke one open/entered alert (recommendations step 3).

    Device auth. The record must already exist (404); a settled or
    already-revoked record is final (409); a bad revocation block is
    refused (400). Revocation ends the alert: it is never measured
    after, and the recommendation itself is never rewritten. The
    caller pushes the full revoked record (status ``revoked`` plus
    the revocation block), mirroring the outcome route.
    """
    from operations.mirror import validate_revoked_alert_record
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    envelope = _mirror_envelope(request, payload)
    inner = envelope["payload"]
    alert_id = str(inner.get("alert_id") or "").strip()
    if not alert_id:
        raise HTTPException(status_code=400, detail="alert_id is required")
    if not persistence_enabled():
        raise HTTPException(status_code=503,
                            detail="persistence is unavailable")
    session = make_live_session()
    try:
        repo = MirrorRepository(session)
        entry = repo.get_alert_record(alert_id)
        if entry is None:
            raise HTTPException(status_code=404,
                                detail="unknown alert: %s" % alert_id)
        stored = entry["payload"]
        stored_status = str(stored.get("status") or "")
        error = validate_revoked_alert_record(
            inner, stored_status=stored_status, stored=stored)
        if error is not None:
            if "already settled" in error:
                raise HTTPException(status_code=409, detail=error)
            raise HTTPException(status_code=400, detail=error)
        repo.save_alert_record(alert_id, inner,
                               received_at=envelope["received_at"])
    finally:
        session.close()
    return {"ok": True, "state": envelope["state"],
            "received_at": envelope["received_at"]}


@app.get("/mirror/alert")
def get_mirror_alert(alert_id: str = "") -> Dict:
    """One alert record by id, with its register status.

    The record is the recommendation as issued; the outcome (step (c))
    moves the status from ``open``. The bars are read from the window
    (GET /mirror/alert-window), never from this record.
    """
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    alert_id = str(alert_id or "").strip()
    if not alert_id:
        raise HTTPException(status_code=400, detail="alert_id is required")
    if not persistence_enabled():
        return {"ok": True, "payload": None, "received_at": None,
                "state": "missing",
                "provenance": "no alert published yet"}
    session = make_live_session()
    try:
        entry = MirrorRepository(session).get_alert_record(alert_id)
    finally:
        session.close()
    if entry is None:
        return {"ok": True, "payload": None, "received_at": None,
                "state": "missing",
                "provenance": "no alert published yet"}
    return {"ok": True, "payload": entry["payload"],
            "received_at": entry["received_at"],
            "state": str(entry["payload"].get("status") or "open"),
            "provenance": _mirror_provenance(entry)}


@app.get("/mirror/alerts")
def list_mirror_alerts(status: str = "", venue: str = "",
                       symbol: str = "", account: str = "",
                       limit: int = 100) -> Dict:
    """The register list (design §10.1): newest first, never pruned.

    ``status`` is a comma-separated list: ``open,entered`` is the NEW
    group, the settled statuses are FINISHED. An empty status lists
    every record. ``account`` restricts the list to one account
    (step 3: per-account separation). The chart layer (step (d))
    reads this list; the outcome job (step (c)) moves the statuses.
    """
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    statuses = [part.strip() for part in str(status or "").split(",")
                if part.strip()]
    venue = str(venue or "").strip().lower()
    symbol = str(symbol or "").strip().upper()
    account = str(account or "").strip()
    if not persistence_enabled():
        return {"ok": True, "alerts": [], "count": 0,
                "provenance": "no alert published yet"}
    session = make_live_session()
    try:
        entries = MirrorRepository(session).list_alert_records(
            statuses=statuses or None,
            venue=venue or None, symbol=symbol or None,
            account=account or None, limit=limit)
    finally:
        session.close()
    return {"ok": True, "alerts": entries, "count": len(entries),
            "provenance": "mirror register"}


@app.get("/mirror/register")
def get_mirror_register(account: str = "") -> Dict:
    """The single register feed (recommendations step 3, design §6).

    One feed for every account and venue: the NEW/FINISHED groups
    per account (never combined across accounts), the under-review
    list without execution fields, and per-card readiness. Readiness
    is unknown for every account here: this read carries no
    per-account live coverage, so no condition that needs a live
    read is ever guessed (decided 2026-12-08). A caller with live
    coverage reads the feed through operations.register_feed
    directly.
    """
    from operations.register_feed import build_register_feed
    from persistence.db import make_live_session, persistence_enabled

    account = str(account or "").strip()
    if not persistence_enabled():
        return {"ok": True,
                "feed": {"schema": 1, "generated_at": None,
                         "accounts": {}, "under_review": [],
                         "problems": ["persistence is unavailable"]},
                "provenance": "no alert published yet"}
    session = make_live_session()
    try:
        feed = build_register_feed(session, account=account or None)
    finally:
        session.close()
    return {"ok": True, "feed": feed, "provenance": "mirror register"}


def _mirror_provenance(entry: Dict) -> str:
    """Provenance line for a stored mirror snapshot (§5)."""
    import datetime as _dt

    payload = entry.get("payload") or {}
    collected = payload.get("collected_at")
    when = (_dt.datetime.fromtimestamp(
        float(collected), tz=_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if isinstance(collected, (int, float)) else "unknown time")
    return (f"published by {entry.get('published_by') or 'device'} "
            f"from the device at {when} "
            f"(source: {entry.get('source') or 'device'})")


@app.get("/market/candles")
def get_market_candles(request: Request, symbol: str = "",
                       timeframe: str = "M15", count: int = 300) -> Dict:
    """Twelve Data candles, served by the cloud (device auth only).

    The device's market plane pulls its primary feed from here; the
    cloud is the one place that spends Twelve Data credits, behind a
    shared TTL cache and a daily budget guard. The device authenticates
    with the same bridge token as the live-state routes (503
    unconfigured, 401 invalid). Symbols are the canonical TraderAIG
    spellings (EURUSD); the service maps them to Twelve Data.
    """
    from operations.cloud_candles import (
        CloudCandlesError, get_cloud_candle_service)

    _live_state_device_token(request)
    try:
        result = get_cloud_candle_service().candles(
            symbol, timeframe=timeframe, count=count)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except CloudCandlesError as exc:
        raise HTTPException(
            status_code=exc.http_status, detail=str(exc)) from exc
    _publish_candles_to_plane(symbol, timeframe, result)
    return {"ok": True, "source": "twelvedata", "served_by": "cloud",
            **result}


def _publish_candles_to_plane(symbol: str, timeframe: str,
                              result: Dict) -> None:
    """Publish a fetched Twelve Data window into the canonical plane.

    Design §3.2a: the fetch already happened (cached or fresh), so this
    costs zero extra Twelve Data credits -- it reuses the bars the
    response already carries. The plane is the Twelve Data window only;
    venue MT5 bars never enter it (they live in /mirror/venue-candles).
    A publish failure never breaks the candles response.
    """
    try:
        from core.contracts import Candle
        from core.market_plane import market_plane

        bars = result.get("candles") or []
        if not bars:
            return
        candles = []
        for bar in bars:
            candles.append(Candle(
                symbol=str(symbol).upper(),
                timeframe=str(timeframe).upper(),
                time=float(bar["time"]),
                open=float(bar["open"]),
                high=float(bar["high"]),
                low=float(bar["low"]),
                close=float(bar["close"]),
                volume=float(bar.get("volume") or 0.0),
                # Twelve Data reports traded volume only; there is no
                # tick volume in its bars.
                tick_volume=0.0,
            ))
        market_plane.publish_candles(symbol, timeframe, candles,
                                     source="twelvedata")
    except Exception as exc:  # noqa: BLE001
        log.debug("plane publish skipped for %s %s: %s", symbol, timeframe,
                  exc)


def _start_managed_engine(account_id: str, managed: Dict,
                          payload: Dict, principal: str) -> Dict:
    """Start a managed account's worker-hosted engine.

    The backend is the operator-facing gate (CAN_TRADE was checked by
    the caller; the grant is checked here by identity, the rail and
    the cleared set are checked here); the worker is the execution
    gate (its engine.start() re-validates everything, including the
    operational checks, before the loop starts). No local engine is
    resolved, no symbols are configured here (they are the account's
    deployment record in competitions.json), and the configured
    account's reconciliation loop is never started for a managed
    account.
    """
    from accounts.live_authorization import (
        LiveAuthorizationError,
        account_live_authorizations,
    )
    from execution.worker_client import (
        WorkerClient,
        WorkerError,
        endpoint_for,
    )
    from operations.live_engine import (
        mt5_live_armed,
        paper_engine,
        promotion_cleared_strategies,
    )

    login = str(managed.get("venue_login") or "").strip()
    server = str(managed.get("venue_server") or "").strip()
    try:
        account_live_authorizations.require_for_start(
            account_id, owner_user_id=principal,
            login=login, server=server)
    except LiveAuthorizationError as exc:
        log.warning(
            "managed engine start refused: account %s (login %s, server %s): %s: %s",
            account_id, login, server, exc.code, exc)
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc
    if not mt5_live_armed():
        log.warning(
            "managed engine start refused: account %s (login %s, server %s): MT5_LIVE_TRADING is not enabled",
            account_id, login, server)
        raise HTTPException(
            status_code=403,
            detail="MT5_LIVE_TRADING is not enabled. Real venue orders stay off "
                   "until the operator arms them explicitly; this is the same "
                   "default-off convention as CEX_LIVE_ALLOWED.")
    cleared = promotion_cleared_strategies()
    if not cleared:
        log.warning(
            "managed engine start refused: account %s (login %s, server %s): no strategy is at the paper/production stage",
            account_id, login, server)
        raise HTTPException(
            status_code=403,
            detail="no strategy is at the paper/production stage, so the "
                   "governor would veto every candidate. Promote a validated "
                   "strategy first.")
    if payload.get("symbols") is not None:
        raise HTTPException(
            status_code=400,
            detail="symbols are the account's deployment record in "
                   "competitions.json, not a per-call override")
    try:
        interval = float(payload.get("interval", 30))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400,
                            detail="interval must be a number") from None
    # The worker's readiness is the launch gate for this account: a
    # red gate refuses here with the named blockers instead of asking
    # the worker to start an engine it must refuse.
    try:
        endpoint = endpoint_for(account_id)
        if endpoint is None:
            raise WorkerError(
                f"no worker recorded for account {account_id}")
        client = WorkerClient(endpoint)
        readiness = client.engine_status()
    except WorkerError as exc:
        log.warning(
            "managed engine start refused: account %s (login %s, server %s): worker engine state unavailable: %s",
            account_id, login, server, exc)
        raise HTTPException(
            status_code=503,
            detail=f"worker engine state unavailable: {exc}") from exc
    if not isinstance(readiness, dict) or readiness.get("ok") is not True:
        detail = (str(readiness.get("error") or "")
                  if isinstance(readiness, dict) else "")
        log.warning(
            "managed engine start refused: account %s "
            "(login %s, server %s): worker engine state "
            "unavailable%s",
            account_id, login, server,
            (f": {detail}" if detail else "")),
        raise HTTPException(
            status_code=503,
            detail="worker engine state unavailable"
                   + (f": {detail}" if detail else ""))
    if readiness.get("would_start") is not True:
        blockers = readiness.get("refusals") or ["launch gate is not green"]
        log.warning(
            "managed engine start refused: account %s "
            "(login %s, server %s): live launch evidence "
            "failed: %s",
            account_id, login, server,
            ", ".join(str(b) for b in blockers)),
        raise HTTPException(
            status_code=403,
            detail="live launch evidence failed: " + ", ".join(
                str(b) for b in blockers))
    if paper_engine is not None:
        if paper_engine.status().get("running"):
            paper_engine.stop()
    try:
        result = client.engine_start(interval)
    except WorkerError as exc:
        log.warning(
            "managed engine start refused: account %s (login %s, server %s): worker engine start failed: %s",
            account_id, login, server, exc)
        raise HTTPException(
            status_code=503,
            detail=f"worker engine start failed: {exc}") from exc
    if not isinstance(result, dict) or result.get("ok") is not True:
        detail = (str(result.get("error") or "")
                  if isinstance(result, dict) else "")
        errors = (result.get("errors") if isinstance(result, dict) else None)
        log.warning(
            "managed engine start refused: account %s "
            "(login %s, server %s): live engine refused "
            "to start%s%s",
            account_id, login, server,
            (f": {detail}" if detail else ""),
            (f" ({errors})" if errors else "")),
        raise HTTPException(
            status_code=409,
            detail="live engine refused to start"
                   + (f": {detail}" if detail else "")
                   + (f" ({errors})" if errors else ""))
    st = result.get("engine_status") or {}
    return {"started": True, "interval": interval, "live": True,
            "account_id": account_id,
            "promotion_cleared": cleared,
            "worker_engine": True,
            "symbols": st.get("symbols"), "status": st}


def _stop_managed_engine(account_id: str) -> Dict:
    """Stop a managed account's worker-hosted engine.

    The configured account's reconciliation loop is NOT stopped here:
    it belongs to the singleton's engine, and stopping it for a
    managed stop would kill the singleton's freshness evidence. The
    worker engine's stop records caller "api:/mt5/engine/stop", so
    the Host respects the operator stop and does not auto-restart.
    A missing worker means nothing is running to stop.
    """
    from execution.worker_client import (
        WorkerClient,
        WorkerError,
        endpoint_for,
    )

    try:
        endpoint = endpoint_for(account_id)
        if endpoint is None:
            return {"stopped": False, "account_id": account_id,
                    "reason": "no worker recorded for this account",
                    "status": {"running": False}}
        result = WorkerClient(endpoint).engine_stop(
            reason="operator stop via API",
            caller="api:/mt5/engine/stop")
    except WorkerError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"worker engine stop failed: {exc}") from exc
    if not isinstance(result, dict) or result.get("ok") is not True:
        detail = (str(result.get("error") or "")
                  if isinstance(result, dict) else "")
        raise HTTPException(
            status_code=503,
            detail="worker engine stop failed"
                   + (f": {detail}" if detail else ""))
    return {"stopped": True, "account_id": account_id,
            "was_running": bool(result.get("stopped")),
            "status": result.get("engine_status") or {}}


@app.post("/mt5/engine/start")
def mt5_engine_start(payload: Dict) -> Dict:
    """Start the live MT5 decision loop, placing real venue orders.

    Requires CAN_TRADE, explicit MT5 live consent, an order-eligible strategy,
    and static launch evidence. Static evidence is checked before stopping the
    paper desk; the engine repeats its checks at the execution boundary.
    """
    payload = payload or {}
    account_id = str(payload.get("account_id") or "").strip()
    if not account_id:
        raise HTTPException(status_code=400, detail="account_id is required")
    from operations.live_engine import managed_account_row

    # A managed account's engine lives in its worker, not in this
    # process: delegate the start (and its full re-validation) to the
    # worker. The singleton is never touched for a managed account.
    # The managed row is resolved BEFORE the ownership gate: the gate
    # runs as the backend process's primary owner, so it would refuse
    # any managed account that is not the primary owner's -- even though
    # the grant is enforced downstream by require_for_start. For a
    # managed account the principal is the row's recorded owner.
    managed = managed_account_row(account_id)
    if managed is not None:
        principal = _managed_start_principal(account_id, managed)
        _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
        return _start_managed_engine(account_id, managed, payload,
                                     principal)
    principal, _ = _account_risk_policy_access(account_id)
    _guard(Entitlement.CAN_TRADE, owner_user_id=principal)
    from operations.live_engine import (mt5_live_armed,
                                        promotion_cleared_strategies,
                                        resolve_live_engine)
    from accounts.live_authorization import (
        LiveAuthorizationError,
        account_live_authorizations,
    )

    # Option A registry: a registered engine for this account wins; the
    # singleton serves the configured account (and, when no engine is
    # registered, any id -- the pre-existing behaviour).
    engine = resolve_live_engine(account_id)
    try:
        account_live_authorizations.require_for_start(
            account_id,
            owner_user_id=principal,
            login=engine.adapter.login,
            server=engine.adapter.server,
        )
    except LiveAuthorizationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": str(exc)}) from exc

    if not mt5_live_armed():
        raise HTTPException(
            status_code=403,
            detail="MT5_LIVE_TRADING is not enabled. Real venue orders stay off "
                   "until the operator arms them explicitly; this is the same "
                   "default-off convention as CEX_LIVE_ALLOWED.")
    cleared = promotion_cleared_strategies()
    if not cleared:
        raise HTTPException(
            status_code=403,
            detail="no strategy is at the paper/production stage, so the "
                   "governor would veto every candidate. Promote a validated "
                   "strategy first.")
    from operations.launch import collect_mt5_runtime_checks

    static_checks = collect_mt5_runtime_checks(
        engine=engine, eligible_strategies=cleared,
        include_operational=False)
    static_blockers = [
        check["id"] for check in static_checks if not check["ok"]]
    if static_blockers:
        raise HTTPException(
            status_code=403,
            detail="live launch evidence failed: "
                   + ", ".join(static_blockers))
    interval = float(payload.get("interval", 30))
    configured_symbols = payload.get("symbols")
    if configured_symbols is not None:
        if not isinstance(configured_symbols, list):
            raise HTTPException(status_code=400,
                                detail="symbols must be a list")
        try:
            engine.configure_symbols(configured_symbols)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(
                status_code=409 if isinstance(exc, RuntimeError) else 400,
                detail=str(exc),
            ) from exc
    # One account, one desk. Stop the paper desk here as well as inside the
    # engine, so the rule is visible at the route and does not depend on the
    # engine's internals: a paper fill reported against a live account that
    # never took it is worse than either desk being plainly off.
    from operations.live_engine import paper_engine

    if paper_engine is not None and paper_engine is not engine:
        if paper_engine.status().get("running"):
            paper_engine.stop()
    started = engine.start(interval)
    if not started:
        raise HTTPException(status_code=409,
                            detail=f"live engine refused to start: "
                                   f"{engine.status().get('errors')}")
    # The launch gate's reconciliation evidence must come from the venue
    # that actually trades: the account worker's terminal. Keep a backend
    # pass polling the worker so the freshness check measures real passes.
    from operations.worker_reconciliation import worker_reconciliation_loop

    worker_reconciliation_loop.start()
    st = engine.status()
    return {"started": True, "interval": interval, "live": True,
            "account_id": account_id,
            "promotion_cleared": cleared,
            "worker_reconciliation": worker_reconciliation_loop.status(),
            "symbols": st.get("symbols"), "status": st}


@app.post("/mt5/engine/stop")
def mt5_engine_stop(payload: Optional[Dict] = None) -> Dict:
    """Stop the live MT5 decision loop.

    `account_id` (optional, in the JSON body) names the engine to stop
    (Option A registry). Without it the configured account's singleton
    engine is stopped, exactly as before.
    """
    _guard(Entitlement.CAN_TRADE)
    from operations.live_engine import (
        live_engine, managed_account_row, resolve_live_engine)
    from operations.worker_reconciliation import worker_reconciliation_loop

    account_id = str((payload or {}).get("account_id") or "").strip()
    if account_id:
        managed = managed_account_row(account_id)
        if managed is not None:
            return _stop_managed_engine(account_id)
    engine = (resolve_live_engine(account_id) if account_id
              else live_engine)
    worker_reconciliation_loop.stop()
    engine.stop(reason="operator stop via API",
                caller="api:/mt5/engine/stop")
    return {"stopped": True, "account_id": engine.account_id,
            "status": engine.status()}


# ---------------------------------------------------------------------------
# Billing & Wallet (sandbox-first; live gated OFF by default)
# ---------------------------------------------------------------------------


@app.get("/payments/status")
def payments_status() -> Dict:
    from governance.payments import payments_service
    return payments_service.status()


@app.get("/payments/providers")
def payments_providers() -> Dict:
    from governance.payments import payments_service
    return payments_service.providers()


@app.get("/payments/wallet/{user_id}")
def payments_wallet(user_id: str) -> Dict:
    _own(user_id, action="read the wallet of")
    from governance.payments import payments_service
    wallet = payments_service.wallet(user_id)
    if not wallet["entries"]:
        if identity.get_user(user_id) is None:
            raise HTTPException(status_code=404, detail="user not found")
    return wallet


@app.get("/payments/products")
def payments_products(user_id: str = "") -> Dict:
    """The catalogue of things that can be bought, and what the caller holds.

    Separate from `/payments/status` on purpose: that one is the provider's
    view of the deployment, this one is a shopping list. They were merged for a
    while and the result was a route whose answer changed meaning depending on
    who asked.

    §34.19 is why this is a catalogue and not a boolean: `challenge_management`
    has to be the same thing the operator buys and the thing the governor
    checks, or one of the two is describing a service that does not exist.
    """
    from governance.products import products

    actor = user_id or _acting_actor() or ""
    if user_id:
        _own(user_id, action="read the product holdings of")
    return {"ok": True, "catalog": products.catalog(),
            "actor": actor or None,
            "entitlements": (products.status(actor)
                              if actor else {"entitlements": []})}


def _payment_idempotency_key(payload: Dict, request: Optional[Request]) -> str:
    """The retry key for a money mutation, from the header or the body.

    A client that retries after a lost response must send the same key; the
    server then returns the first result instead of charging again. Passing no
    key leaves the route's behaviour unchanged, so existing callers keep working
    while new clients opt into exactly-once semantics.
    """
    key = ""
    if request is not None:
        key = request.headers.get("Idempotency-Key", "") or ""
    if not key:
        key = str(payload.get("idempotency_key", "") or "")
    return key.strip()


def _payment_idem_replay(svc, user_id: str, key: str) -> Optional[Dict]:
    """Return a cached money-mutation result, or None to proceed.

    Raises 409 when the same key is currently in flight: a concurrent duplicate
    must not start a second provider charge. A completed key returns its stored
    response with ``idempotent_replay`` set so the client can tell it apart.
    """
    if not key:
        return None
    cached = svc.mutation_result(user_id, key)
    if cached is not None:
        return {**cached, "idempotent_replay": True}
    if not svc.claim_mutation(user_id, key):
        raise HTTPException(
            status_code=409,
            detail="an operation with this idempotency key is already in flight")
    return None


@app.post("/payments/product")
def payments_product_charge(payload: Dict, request: Request) -> Dict:
    """Buy a product at the server's price and activate it on confirmation (§34.2).

    Deliberately NOT `/payments/charge` with a plan name. A plan goes through
    `activate_subscription`, which REPLACES the user's entitlements: routing a
    $9.99 challenge purchase through that path would remove `can_trade` from the
    operator who just paid, which is the silent downgrade this codebase already
    shipped once and had to fix. The separate route is the fix.

    The request carries `product_id` and nothing about money. Price, duration
    and the entitlement itself are read from `governance.products`, so a caller
    cannot buy the service at a price it chooses, and cannot buy an entitlement
    it chooses.

    The entitlement is granted by the billing service, never by this route:
    sandbox confirms inline, live providers leave the charge PENDING until a
    verified webhook arrives. §34.20 is the reason — a failed payment must not
    leave a half-activated service behind.
    """
    from governance.payments import PaymentLockedError, PaymentProviderKind
    from governance.payments import payments_service as svc
    from governance.products import get_product

    user_id = str(payload.get("user_id", "") or "")
    _own(user_id, action="buy a product for")
    product_id = str(payload.get("product_id", "") or "").strip()
    product = get_product(product_id)
    if product is None:
        raise HTTPException(
            status_code=400,
            detail=f"unknown product {product_id!r}; "
                   "price and entitlement come from the catalogue")
    if identity.get_user(user_id) is None:
        raise HTTPException(status_code=404, detail="user not found")

    prov = None
    provider_name = str(payload.get("provider", "") or "")
    if provider_name and provider_name != PaymentProviderKind.SANDBOX.value:
        prov = build_payment_provider_for_name(provider_name)

    idem_key = _payment_idempotency_key(payload, request)
    replay = _payment_idem_replay(svc, user_id, idem_key)
    if replay is not None:
        return replay
    try:
        result = svc.charge_product(user_id, product.product_id, provider=prov)
        if result.status.value == "failed":
            svc.release_mutation(user_id, idem_key, None)
            raise HTTPException(status_code=400,
                                detail=result.message or "charge failed")
        response = {"ok": True, **result.as_dict(),
                    "entitlement": product.entitlement.value,
                    "grants_trade_permission": product.grants_trade_permission}
        svc.release_mutation(user_id, idem_key, response)
        return response
    except HTTPException:
        raise
    except PaymentLockedError as exc:
        svc.release_mutation(user_id, idem_key, None)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        svc.release_mutation(user_id, idem_key, None)
        raise


@app.post("/payments/charge")
def payments_charge(payload: Dict, request: Request) -> Dict:
    """Charge a user's billing account; activates their subscription when a
    plan is supplied. Sandbox succeeds deterministically; live providers land
    PENDING until a verified webhook confirms.

    The ownership check is load-bearing and was added after this route was
    found granting entitlements to any caller. It takes `user_id` in the BODY,
    so the earlier path-parameter sweep missed it, and it activates a real
    subscription: an unauthenticated POST could mint an `institutional`
    subscription for an arbitrary user id (verified live against the running
    backend — `activated=True`), and could equally aim a `plan: "free"` charge
    at the operator's own id, which is exactly the silent-downgrade footgun
    this project has already been bitten by, and it drops `can_trade` so the
    next `TAIG-Backend-Watchdog` tick gets a 403 on `/mt5/connect`.

    Leaving billing wide open was a deliberate over-correction: the reason
    recorded earlier was that gating activation would deadlock a new principal
    into never acquiring entitlements. Ownership resolves that properly —
    bootstrap still passes, so the first identity can enrol itself, and after
    that a caller may only ever bill itself. Enrolling *somebody else* is a
    governance action that needs a real admin authority, which this deployment
    does not have yet.
    """
    from governance.payments import PaymentProviderKind, PaymentLockedError
    from governance.payments import payments_service as svc

    user_id = payload.get("user_id", "")
    _own(user_id, action="charge a subscription for")
    amount = float(payload.get("amount_usd", 0.0))
    plan = str(payload.get("plan", "") or "")
    provider_name = str(payload.get("provider", "") or "")
    if identity.get_user(user_id) is None:
        raise HTTPException(status_code=404, detail="user not found")
    if plan:
        from governance.identity import SubscriptionPlan
        try:
            SubscriptionPlan(plan)
        except ValueError:
            raise HTTPException(status_code=400,
                                detail=f"unknown plan {plan}") from None

    prov = None
    if provider_name and provider_name != PaymentProviderKind.SANDBOX.value:
        prov = build_payment_provider_for_name(provider_name)

    idem_key = _payment_idempotency_key(payload, request)
    replay = _payment_idem_replay(svc, user_id, idem_key)
    if replay is not None:
        return replay
    try:
        result = svc.charge(
            user_id=user_id, amount_usd=amount, plan=plan,
            provider=prov, description=payload.get("description", ""),
            metadata=payload.get("metadata"))
        if result.status.value == "failed":
            svc.release_mutation(user_id, idem_key, None)
            raise HTTPException(status_code=400,
                                detail=result.message or "charge failed")
        response = result.as_dict()
        svc.release_mutation(user_id, idem_key, response)
        return response
    except HTTPException:
        raise
    except PaymentLockedError as exc:
        svc.release_mutation(user_id, idem_key, None)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        svc.release_mutation(user_id, idem_key, None)
        raise


@app.post("/payments/refund")
def payments_refund(payload: Dict, request: Request) -> Dict:
    """Refund a charge. The owner is resolved from the charge id, not supplied
    by the caller — a refund route that trusted a `user_id` would be checking
    ownership of something other than what it is about to move money on."""
    from governance.payments import PaymentLockedError
    from governance.payments import payments_service as svc
    charge_id = payload.get("charge_id", "")
    owner = svc.charge_owner(charge_id)
    if owner:
        _own(owner, action="refund a charge of")
    # A refund is about a charge, not a user, so the idempotency namespace is
    # the charge's owner (falling back to the charge id for an unknown one,
    # where the refund will be refused anyway).
    idem_key = _payment_idempotency_key(payload, request)
    namespace = owner or str(charge_id or "")
    replay = _payment_idem_replay(svc, namespace, idem_key)
    if replay is not None:
        return replay
    try:
        result = svc.refund(charge_id)
        if result.status.value == "failed":
            svc.release_mutation(namespace, idem_key, None)
            raise HTTPException(status_code=400, detail=result.message)
        response = result.as_dict()
        svc.release_mutation(namespace, idem_key, response)
        return response
    except HTTPException:
        raise
    except PaymentLockedError as exc:
        svc.release_mutation(namespace, idem_key, None)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        svc.release_mutation(namespace, idem_key, None)
        raise


@app.post("/payments/webhook")
def payments_webhook(payload: Dict) -> Dict:
    """Ingest a provider webhook event. Signature is verified when the
    provider has a webhook secret configured (live providers always reject
    unsigned events)."""
    from governance.payments import PaymentLockedError
    from governance.payments import payments_service as svc
    provider_name = str(payload.get("provider", "") or "")
    body = payload.get("payload", "")
    signature = str(payload.get("signature", "") or "")
    prov = build_payment_provider_for_name(provider_name) if provider_name else None
    try:
        return svc.handle_webhook(body, signature, provider=prov)
    except PaymentLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def build_payment_provider_for_name(name: str):
    """Resolve an explicit provider by name (used by charge/webhook)."""
    from governance.payments import (
        PaymentProviderKind,
        SandboxPaymentProvider,
        StripePaymentProvider,
    )
    if name == PaymentProviderKind.STRIPE.value:
        from core.secrets_vault import vault
        return StripePaymentProvider(
            secret_key=vault.resolve("payments.stripe.secret_key"),
            webhook_secret=vault.resolve("payments.stripe.webhook_secret"))
    if name == PaymentProviderKind.SANDBOX.value:
        return SandboxPaymentProvider()
    raise HTTPException(status_code=400, detail=f"unknown provider {name}") from None


# ---------------------------------------------------------------------------
# S6 XTAIG Economy -- research-credit rewards tied to the wallet ledger (row 781)
#
# A strategy whose validation PASSES earns its owner research credits (XTAIG)
# that land in the one wallet ledger (governance/payments.py). The amount comes
# from the strategy's STORED report and the payee from its recorded asset owner,
# so neither is caller-chosen; the credit is idempotent and never a trade gate.
# ---------------------------------------------------------------------------


@app.get("/economy/research-reward/policy")
def economy_research_reward_policy() -> Dict:
    """The research-credit model's public envelope (read-only; row 781)."""
    from accounts.research_rewards import ResearchRewardService
    return {"ok": True, **ResearchRewardService.policy()}


@app.post("/economy/research-reward")
def economy_research_reward(payload: Dict) -> Dict:
    """Award the research credit a validated strategy earned (S6, row 781).

    Governed (`CAN_MANAGE_RISK`): issuing economy credit is an operator action,
    not a self-service claim. The request supplies only `strategy_id` -- the
    amount is computed by the credit model from the strategy's *stored*
    validation report and the beneficiary is the owner recorded on the strategy
    asset, so a caller can invent neither the number nor the payee. The grant is
    idempotent: awarding the same validation again credits once.
    """
    actor = _acting_actor()
    _guard(Entitlement.CAN_MANAGE_RISK)
    from accounts.research_rewards import ResearchRewardService
    strategy_id = str((payload or {}).get("strategy_id", "") or "").strip()
    if not strategy_id:
        raise HTTPException(status_code=400, detail="strategy_id is required")
    result = ResearchRewardService().award_for_validation(
        strategy_id, asset_layer=_asset_layer())
    if result.get("reason") == "unknown_strategy":
        raise HTTPException(status_code=404, detail="unknown strategy")
    try:
        identity.record_audit(actor, "economy.research_reward", "strategy",
                              strategy_id,
                              {"granted": result.get("granted"),
                               "credits": result.get("credits"),
                               "user_id": result.get("user_id"),
                               "reason": result.get("reason")})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **result}


# ---------------------------------------------------------------------------
# S7 Strategy NFT + Marketplace -- tokenised strategies, traded (row 782)
#
# A verified strategy is minted as a token (evidence-gated, idempotent); owners
# list/delist at a fixed price; a buyer purchases and the money settles through
# the one wallet ledger (buyer debited, seller credited). Ownership is a
# certificate, never a trade permission.
# ---------------------------------------------------------------------------

_NFT_LOCK = threading.Lock()


def _nft_service():
    from accounts.strategy_nft import StrategyNFTService, StrategyNFTStore
    return StrategyNFTService(
        store=StrategyNFTStore(str(LAB_DATA_DIR / "strategy_nfts.json")))


@app.get("/economy/nfts")
def economy_nfts_list(for_sale: bool = False) -> Dict:
    """List minted strategy NFTs (read-only); `for_sale` filters to listings."""
    svc = _nft_service()
    rows = svc.listings() if for_sale else svc.all()
    return {"ok": True, "count": len(rows), "nfts": rows,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/economy/nfts/{token_id}")
def economy_nft_get(token_id: str) -> Dict:
    """Read one strategy NFT or 404."""
    token = _nft_service().get(token_id)
    if token is None:
        raise HTTPException(status_code=404, detail="unknown token")
    return {"ok": True, "token": token}


@app.post("/economy/nfts/mint")
def economy_nft_mint(payload: Dict) -> Dict:
    """Tokenise a VALIDATED-or-higher strategy (governed; row 782).

    The request supplies only `strategy_id`; whether the strategy may be minted
    (its stage, its passing report, its recorded owner) and the token's
    provenance are read from the strategy asset, so a caller cannot mint an
    unverified certificate. Idempotent: the same evidence yields the same token.
    """
    actor = _acting_actor()
    _guard(Entitlement.CAN_MANAGE_RISK)
    strategy_id = str((payload or {}).get("strategy_id", "") or "").strip()
    if not strategy_id:
        raise HTTPException(status_code=400, detail="strategy_id is required")
    with _NFT_LOCK:
        result = _nft_service().mint(strategy_id, asset_layer=_asset_layer())
    if result.get("reason") == "unknown_strategy":
        raise HTTPException(status_code=404, detail="unknown strategy")
    if result.get("reason") in ("not_validated", "no_passing_validation",
                                "no_owner_recorded"):
        raise HTTPException(status_code=409, detail=result["reason"])
    try:
        identity.record_audit(actor, "economy.nft_mint", "strategy",
                              strategy_id,
                              {"minted": result.get("minted"),
                               "token_id": (result.get("token") or {}).get(
                                   "token_id")})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **result}


@app.post("/economy/nfts/{token_id}/list")
def economy_nft_list(token_id: str, payload: Optional[Dict] = None) -> Dict:
    """List your own token at a fixed price (owner-only; row 782)."""
    actor = _acting_actor() or ""
    price = (payload or {}).get("price_usd", 0.0)
    with _NFT_LOCK:
        result = _nft_service().list_for_sale(token_id, price, actor=actor)
    if result.get("reason") == "unknown_token":
        raise HTTPException(status_code=404, detail="unknown token")
    if result.get("reason") == "not_owner":
        raise HTTPException(status_code=403, detail="only the owner may list")
    if not result.get("listed"):
        raise HTTPException(status_code=400, detail=result.get("reason"))
    return {"ok": True, **result}


@app.post("/economy/nfts/{token_id}/delist")
def economy_nft_delist(token_id: str) -> Dict:
    """Delist your own token (owner-only; row 782)."""
    actor = _acting_actor() or ""
    with _NFT_LOCK:
        result = _nft_service().delist(token_id, actor=actor)
    if result.get("reason") == "unknown_token":
        raise HTTPException(status_code=404, detail="unknown token")
    if result.get("reason") == "not_owner":
        raise HTTPException(status_code=403, detail="only the owner may delist")
    if not result.get("delisted"):
        raise HTTPException(status_code=400, detail=result.get("reason"))
    return {"ok": True, **result}


@app.post("/economy/nfts/{token_id}/buy")
def economy_nft_buy(token_id: str, payload: Dict) -> Dict:
    """Buy a listed token; settlement goes through the wallet ledger (row 782).

    The buyer pays from their own wallet (`_own`), the price is the listing's
    (never the request's), and ownership transfers only after the ledger
    settles. A purchase is a certificate transfer, never a trade permission.
    """
    buyer = str((payload or {}).get("buyer", "") or "").strip()
    _own(buyer, action="buy an NFT for")
    if identity.get_user(buyer) is None:
        raise HTTPException(status_code=404, detail="user not found")
    with _NFT_LOCK:
        result = _nft_service().buy(token_id, buyer)
    if result.get("reason") == "unknown_token":
        raise HTTPException(status_code=404, detail="unknown token")
    if result.get("reason") == "insufficient_balance":
        raise HTTPException(status_code=402,
                            detail="insufficient wallet balance")
    if not result.get("sold"):
        raise HTTPException(status_code=400, detail=result.get("reason"))
    return {"ok": True, **result}


# ---------------------------------------------------------------------------
# Live MT5 terminal
# ---------------------------------------------------------------------------


@app.get("/mt5/status")
def mt5_status() -> Dict:
    return mt5_adapter.status()


@app.post("/mt5/connect")
def mt5_connect() -> Dict:
    _guard(Entitlement.CAN_TRADE)
    mt5_adapter.connect()
    return mt5_adapter.status()


@app.post("/mt5/disconnect")
def mt5_disconnect() -> Dict:
    """Release the MT5 terminal (and its ownership lock) from the backend.

    The TraderAIG Host calls this with the boot token when the backend
    owns the terminal lock and an account worker must claim it: the
    backend's own rail is refused by design while a worker owns the
    terminal, so disconnecting it loses no live capability. Idempotent:
    disconnecting an unconnected adapter is a no-op.
    """
    _guard(Entitlement.CAN_TRADE)
    mt5_adapter.disconnect()
    return {"disconnected": True,
            "connected": bool(getattr(mt5_adapter, "connected", False))}


@app.post("/mt5/sync")
def mt5_sync(payload: Dict) -> Dict:
    _guard(Entitlement.CAN_TRADE)
    symbols = payload.get("symbols")
    result = mt5_adapter.run_sync_cycle(symbols)
    s = _caller_state()
    return {"account": s.account.as_dict(),
            "positions": [p.as_dict() for p in s.open_positions()],
            "sync": result}


@app.post("/mt5/watcher")
def mt5_watcher(payload: Dict) -> Dict:
    _guard(Entitlement.CAN_TRADE)
    interval = payload.get("interval_seconds", 5.0)
    symbols = payload.get("symbols")
    started = mt5_adapter.start_watcher(interval_seconds=interval,
                                        symbols=symbols)
    return {"started": started, "status": mt5_adapter.status()}


@app.get("/mt5/positions")
def mt5_positions() -> List[Dict]:
    return [p.as_dict() for p in _caller_state().open_positions()]


@app.get("/mt5/history")
def mt5_history() -> List[Dict]:
    """MT5 deal history only -- the ledger's real account fills.

    The route is named for the MT5 rail, so it must not serve paper/CEX rows
    that share the same ledger, and it reads the complete persisted MT5 history
    rather than the 500-row hydration window.
    """
    try:
        from persistence.db import (  # noqa: PLC0415
            make_live_session, persistence_enabled)
        from persistence.repositories import ExperienceRepository  # noqa: PLC0415
        if persistence_enabled():
            session = make_live_session()
            try:
                rows = ExperienceRepository(session).list_by_actual_source("mt5")
            finally:
                session.close()
            if rows:
                return [r.as_dict() for r in rows]
    except Exception:  # noqa: BLE001
        pass
    ledger.load_from_db()
    return [r.as_dict() for r in ledger.all()
            if (r.actual_result or {}).get("source") == "mt5"]


# ---------------------------------------------------------------------------
# Strategy Laboratory (RESEARCH only; spec 7.x) - results served from the
# latest run under research/strategy_lab/data.
# ---------------------------------------------------------------------------

from pathlib import Path as _Path  # noqa: E402
import json as _json  # noqa: E402
import threading as _threading  # noqa: E402

LAB_DATA_DIR = _Path(__file__).resolve().parents[1] / "research" / "strategy_lab" / "data"


def _lab_results() -> Optional[Dict]:
    path = LAB_DATA_DIR / "results.json"
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return _json.load(fh)
    except (OSError, ValueError):
        return None


def _lab_recorder() -> "object":
    from research.strategy_lab.observations import ObservationRecorder
    recorder = ObservationRecorder()
    for asset in ("xauusd", "btcusd"):
        jsonl = LAB_DATA_DIR / f"observations_{asset}.jsonl"
        if jsonl.exists():
            recorder.load_jsonl(str(jsonl))
    return recorder


@app.get("/research/status")
def lab_status() -> Dict:
    results = _lab_results()
    if results is None:
        return {"ok": False, "message": "no strategy lab run yet"}
    return {"ok": True, "run_id": results["run_id"],
            "ran_at": results["ran_at"],
            "source": results["source"],
            "elapsed_seconds": results["elapsed_seconds"],
            "drawdown_policy": results.get("drawdown_policy"),
            "assets": results.get("assets", {})}


@app.get("/strategies")
def lab_strategies() -> List[Dict]:
    """Live registry entries with attached validation.

    Prefers the mutable registry.json so drag-promotions/quarantines from the
    dashboard reflect immediately; falls back to the last run snapshot.
    """
    registry_path = LAB_DATA_DIR / "registry.json"
    if registry_path.exists():
        from research.strategy_lab.registry import StrategyRegistry
        registry = StrategyRegistry(str(registry_path))
        registry.load()
        return [e.as_dict() for e in registry.list()]
    results = _lab_results()
    if results is not None:
        return results.get("registry", [])
    return []


@app.get("/observations")
def lab_observations(strategy_id: Optional[str] = None,
                     limit: int = 2000) -> Dict:
    recorder = _lab_recorder()
    rows = recorder.all(strategy_id=strategy_id)
    if len(rows) > limit:
        rows = rows[-limit:]
    return {"records": [o.as_dict() for o in rows], "total": recorder.count}


@app.get("/validation/reports")
def lab_validation() -> List[Dict]:
    reports = []
    for entry in lab_strategies():
        validation = entry.get("validation")
        if validation:
            reports.append(validation)
    return reports


@app.get("/regime/state")
def lab_regimes() -> List[Dict]:
    results = _lab_results()
    out = []
    for asset, info in (results or {}).get("assets", {}).items():
        out.append({
            "symbol": asset.upper(),
            "bars": info.get("bar_count", 0),
            "trades": info.get("total_trades", 0),
            "regime": info.get("regime", "unknown"),
        })
    return out


@app.get("/research/policy")
def lab_policy() -> Dict:
    """Current drawdown policy: persisted run value, else governance default."""
    from governance.identity import drawdown_policy as gov_policy
    results = _lab_results()
    if results is not None and results.get("drawdown_policy"):
        return results["drawdown_policy"]
    return gov_policy().as_dict()


@app.post("/research/revalidate")
def lab_revalidate(payload: Dict) -> Dict:
    """Interactive lab knob: re-validate STORED observations under a drawdown
    policy without re-running the pipeline.

    - governed (default): lab opens the gate, governance holds the cap.
    - lab_veto: strict lab cap, governance cannot override.
    - gov_approve: lab closes; governance may override to approve.

    ``promote=false`` re-scores the stored observations and attaches the new
    report without moving any stage. It exists so an operator can reconcile
    evidence on an already-promoted strategy without that act escalating it
    (a passing report would otherwise promote one step, e.g. paper ->
    production).
    """
    _guard(Entitlement.CAN_MANAGE_RISK)
    promote = bool(payload.get("promote", True))
    from research.strategy_lab.contracts import DrawdownMode, DrawdownPolicy
    if not _lab_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="another run is active")
    try:
        from research.strategy_lab.registry import StrategyRegistry
        from research.strategy_lab.validation import ValidationLab
        from research.strategy_lab.ranking import rank_strategies

        try:
            mode = DrawdownMode(payload.get("mode", "governed"))
        except ValueError:
            mode = DrawdownMode.GOVERNED
        policy = DrawdownPolicy(
            mode=mode,
            lab_cap_r=float(payload.get("lab_cap_r", 3.0)),
            gov_cap_r=float(payload.get("gov_cap_r", 12.0)),
            gov_override=bool(payload.get("gov_override", False)),
        )

        registry = StrategyRegistry(str(LAB_DATA_DIR / "registry.json"))
        registry.load()
        recorder = _lab_recorder()
        lab = ValidationLab()
        reports = []
        deferred = []
        for entry in registry.list():
            rows = recorder.all(strategy_id=entry.strategy_id)
            if not rows:
                continue
            report = lab.evaluate(entry.strategy_id, entry.asset, rows,
                                  drawdown=policy)
            reports.append(report)
            stage_before = entry.stage.value
            registry.attach_validation(entry.strategy_id, report)
            if entry.stage.value != stage_before:
                # A demotion here pulls a strategy out of the market. It must
                # never be silent: the audit trail is where "who refused, and
                # why" is answered later, and the engine's start gate only
                # says that nothing is promotion-cleared.
                identity.record_audit(
                    "lab", "lab.quarantine", "strategy", entry.strategy_id,
                    details={"from": stage_before, "to": entry.stage.value,
                             "policy": policy.as_dict(),
                             "reason": "revalidation_failed",
                             "samples": report.samples,
                             "max_drawdown": report.max_drawdown})
            if report.passed and promote:
                result = _lab_apply_guarded(
                    "promote", entry.strategy_id, "lab_revalidate")
                if (not result["applied"]
                        and result["reason"] == "engine_running"):
                    deferred.append({
                        "strategy_id": entry.strategy_id,
                        "reason": result.get("reason", "not applied"),
                        "detail": "validation attached; stage transition deferred",
                    })

        # The lab choice is pushed into governance defaults + audit trail.
        from governance.identity import set_governance_drawdown
        set_governance_drawdown(policy)
        identity.record_audit(
            "lab", "lab.policy_change", "drawdown_policy",
            policy.mode.value, details=policy.as_dict())

        results = _lab_results()
        if results is not None:
            results["drawdown_policy"] = policy.as_dict()
            results["validation_reports"] = [r.as_dict() for r in reports]
            results["ranking"] = [
                {"strategy_id": sid, "score": sc,
                 "passed": rep.passed, "ev": rep.expected_value,
                 "trades": rep.samples, "survival": rep.monte_carlo_survival}
                for sid, sc, rep in rank_strategies(reports)
            ]
            results["registry"] = [e.as_dict() for e in registry.list()]
            path = LAB_DATA_DIR / "results.json"
            with open(path, "w", encoding="utf-8") as fh:
                _json.dump(results, fh, indent=2, ensure_ascii=False)

        validated = sum(1 for e in registry.list()
                        if e.validation is not None and e.validation.passed)
        return {"ok": True,
                "policy": policy.as_dict(),
                "promoted": promote,
                "evaluated": len(reports),
                "validated": validated,
                "deferred": deferred,
                "registered": len(registry.list())}
    finally:
        _lab_lock.release()


_lab_lock = _threading.Lock()


def _lab_registry() -> "StrategyRegistry":
    from research.strategy_lab.registry import StrategyRegistry
    registry = StrategyRegistry(str(LAB_DATA_DIR / "registry.json"))
    registry.load()
    return registry


def _lab_apply_guarded(kind: str, strategy_id: str, reason: str) -> Dict:
    """Share the M9.5 engine-safety guard with the research endpoints.

    promote/quarantine/demote/revalidate mutate the same durable registry state
    machine as /ops/review/apply, so they must run under the same ReviewLoop
    guard: a running engine defers the transition (retryable) instead of a
    mid-cycle registry mutation destabilizing the live loop.
    """
    from operations.quality import ReviewLoop
    loop = ReviewLoop(registry=_lab_registry())
    result = loop.apply(kind=kind, strategy_id=strategy_id, reason=reason)
    if result["applied"]:
        from operations.event_feed import event_feed
        event_feed.publish("transition", "registry", actor=kind, payload={
            "kind": kind, "strategy_id": strategy_id,
            "asset": result.get("asset", ""),
            "from_stage": result.get("from_stage"), "to_stage": result.get("to_stage"),
            "reason": reason or "review_loop",
        })
    return result


@app.post("/research/promote")
def lab_promote(payload: Dict) -> Dict:
    """Move one stage up (CANDIDATE->VALIDATED requires a passing report)."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    strategy_id = payload.get("strategy_id", "")
    registry = _lab_registry()
    entry = registry.get(strategy_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="strategy not registered")
    before = entry.stage.value
    with _lab_lock:
        result = _lab_apply_guarded("promote", strategy_id,
                                    payload.get("reason", "lab_promote"))
    if result["reason"] == "engine_running":
        raise HTTPException(status_code=409,
                            detail=result.get("detail") or "engine running")
    if result["reason"] in (
            "tokenized_equity_research_only",
            "instrument_type_unknown_research_only"):
        raise HTTPException(
            status_code=409,
            detail=result.get("detail") or result["reason"])
    if not result["applied"]:
        raise HTTPException(
            status_code=409,
            detail="promotion not allowed (passing validation requires report, "
                   "or already at PRODUCTION)")
    return {"ok": True, "strategy_id": strategy_id,
            "from": before, "to": result["to_stage"],
            "history": result.get("history", entry.history)}


@app.post("/research/quarantine")
def lab_quarantine(payload: Dict) -> Dict:
    """Demote any stage into QUARANTINED (governed sink)."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    strategy_id = payload.get("strategy_id", "")
    reason = payload.get("reason", "risk_gate")
    registry = _lab_registry()
    entry = registry.get(strategy_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="strategy not registered")
    before = entry.stage.value
    with _lab_lock:
        result = _lab_apply_guarded("quarantine", strategy_id, reason)
    if result["reason"] == "engine_running":
        raise HTTPException(status_code=409,
                            detail=result.get("detail") or "engine running")
    if not result["applied"]:
        raise HTTPException(status_code=409, detail="already quarantined")
    return {"ok": True, "strategy_id": strategy_id,
            "from": before, "to": result["to_stage"], "reason": reason,
            "history": result.get("history", entry.history)}


@app.post("/research/reinstate")
def lab_reinstate(payload: Dict) -> Dict:
    """Restore a quarantined strategy on a report that passes the live policy.

    `/research/quarantine` is a sink with no automatic exit, so a revalidation
    run under a stricter drawdown cap could pull a live strategy out of the
    market with no governed way back -- and the desk then stays silent for
    hours with the reason living only in a registry file. This is that way
    back, and it is evidence-bound: the stored observations are re-scored
    under the policy in force NOW, and only a passing report can restore the
    stage the strategy actually held (read from its own history, not invented).
    """
    _guard(Entitlement.CAN_MANAGE_RISK)
    strategy_id = str(payload.get("strategy_id", "") or "").strip()
    if not strategy_id:
        raise HTTPException(status_code=400, detail="strategy_id is required")
    from research.strategy_lab.contracts import PromotionStage
    registry = _lab_registry()
    entry = registry.get(strategy_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="strategy not registered")
    if entry.stage is not PromotionStage.QUARANTINED:
        raise HTTPException(
            status_code=409,
            detail=f"strategy is at {entry.stage.value}, not quarantined")
    from governance.identity import drawdown_policy as gov_policy
    with _lab_lock:
        policy = gov_policy()
        rows = _lab_recorder().all(strategy_id=strategy_id)
        report = None
        if rows:
            from research.strategy_lab.validation import ValidationLab
            report = ValidationLab().evaluate(strategy_id, entry.asset, rows,
                                               drawdown=policy)
        if report is None:
            report = entry.validation
        if report is None or not report.passed:
            raise HTTPException(
                status_code=409,
                detail="the strategy does not pass under the policy in force "
                       f"({policy.mode.value}); reinstatement refused")
        registry.attach_validation(strategy_id, report)
        before = entry.stage.value
        result = _lab_apply_guarded("reinstate", strategy_id,
                                    payload.get("reason", "lab_reinstate"))
    if result["reason"] == "engine_running":
        raise HTTPException(status_code=409,
                            detail=result.get("detail") or "engine running")
    if not result["applied"]:
        raise HTTPException(status_code=409,
                            detail="reinstatement not allowed by the registry")
    from governance.identity import identity
    identity.record_audit(
        "lab", "lab.reinstate", "strategy", strategy_id,
        details={"from": before, "to": result["to_stage"],
                 "policy": policy.as_dict(),
                 "reason": payload.get("reason", "lab_reinstate"),
                 "samples": report.samples})
    return {"ok": True, "strategy_id": strategy_id, "from": before,
            "to": result["to_stage"], "policy": policy.as_dict(),
            "history": result.get("history", entry.history)}


@app.post("/research/run")
def lab_run(payload: Dict) -> Dict:
    """Trigger a pipeline run (blocking up to 3 minutes).

    Optional ``assets`` list scopes the run to those lab symbols
    (default: all of ASSETS).
    """
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "an acting principal is required to run the strategy lab"})
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=actor)
    if not _lab_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="another run is active")
    try:
        import scripts.strategy_lab_run as runner
        source = payload.get("source", "synthetic")
        count = int(payload.get("count", 3000))
        start_pos = int(payload.get("start_pos", 0))
        cost_r = float(payload.get("cost_r", 0.0))
        assets = payload.get("assets", None)
        if assets is not None:
            if not isinstance(assets, list):
                return JSONResponse(status_code=400, content={
                    "ok": False, "reason": "invalid_assets",
                    "detail": "assets must be a non-empty list of lab symbols"})
            selected = [str(a).strip().lower() for a in assets]
            selected = [a for a in selected if a]
            if not selected:
                return JSONResponse(status_code=400, content={
                    "ok": False, "reason": "invalid_assets",
                    "detail": "assets must be a non-empty list of lab symbols"})
            unknown = [a for a in selected if a not in runner.ASSETS]
            if unknown:
                return JSONResponse(status_code=400, content={
                    "ok": False, "reason": "unknown_assets",
                    "detail": f"unknown lab assets: {', '.join(unknown)}"})
            assets = selected
        summary = runner.run_all(source=source, count=count,
                                 cost_r=cost_r,
                                 start_pos=start_pos,
                                 assets=assets,
                                 output_dir=LAB_DATA_DIR)
        return {"ok": True, "run_id": summary["run_id"],
                "start_pos": summary["start_pos"],
                "ranking": summary["ranking"],
                "validation": summary["validation_reports"]}
    except Exception as exc:  # research runner must not crash the API
        log.exception("strategy lab run failed")
        return {"ok": False, "error": str(exc)}
    finally:
        _lab_lock.release()


@app.post("/research/live-feed")
def lab_live_feed(payload: Dict) -> Dict:
    """L3 (appendix B): fold real executed performance into the corpus now.

    Metadata-only (never a stage transition). Skips strategies with fewer than
    ``min_trades`` realized samples (default 30).
    """
    _guard(Entitlement.CAN_MANAGE_RISK)
    try:
        from learning.experience import ledger as _ledger
        from research.strategy_lab.live_feed import (
            default_registry, feed_registry_from_ledger)
        _ledger.load_from_db()
        registry = default_registry(LAB_DATA_DIR)
        outcome = feed_registry_from_ledger(
            registry, _ledger.all(),
            min_trades=int(payload.get("min_trades", 30)))
        return {"ok": True, "fed": len(outcome["fed"]),
                "skipped": outcome["skipped"]}
    except Exception as exc:  # never crash the API
        log.exception("research live-feed failed")
        return {"ok": False, "error": str(exc)}


@app.get("/research/dspy/status")
def ai_programs_status() -> Dict:
    """DSPy AI-program compiler status (non-blocking; never imports dspy).

    Reports gating (TRADERAIG_DSPY_ENABLED), package presence, LM provider
    configuration and the governance contract of the layer. Safe to call in
    fully offline environments.
    """
    from ai.dspy.runtime import status as _dspy_status
    return _dspy_status()


@app.get("/research/dspy/models")
def ai_program_models() -> Dict:
    """Read-only LLM model registry / provider adapter snapshot.

    Reports every adapter available right now (local Ollama endpoint reachable
    + models served, cloud keys present), what is configured, and the swap
    contract (switch provider via env, not by rebuilding the school programs).
    Never imports dspy; network probe is short-timeout, so safe offline.
    """
    from ai.dspy.models import catalog
    return catalog()


@app.get("/research/dspy/registry")
def ai_programs_registry() -> Dict:
    """Read-only DSPy program version registry (promotion ladder).

    Exposes every recorded candidate version with its compilation provenance
    (optimizer, baseline/compiled score, LM provider/model, serialization).
    Never imports dspy and never mutates anything.
    """
    from ai.dspy.registry.programs import ProgramRegistry
    return ProgramRegistry().as_dict()


@app.get("/research/dspy/governance")
def ai_programs_governance() -> Dict:
    """Read-only model governance + drift alerts over the program registry.

    Checks every registered program version against the promotion gate
    (compiled vs baseline score) and against the model it was compiled on vs
    the model actually served now. Report-only: it never promotes, quarantines
    or trades, and it invents no number (a missing baseline is ``ungated``).
    """
    from ai.dspy.governance import governance_report
    return governance_report()


# ---------------------------------------------------------------------------
# User strategy intake — describe -> vet -> test -> governed production
#
# The user describes a strategy; the project scrutinizes it immediately
# (VetEngine: family mapping + parameter bounds) and, on a PASS, tests it
# through the strategy-lab pipeline. A tested strategy is registered at
# RESEARCH/CANDIDATE and advances only via the governed promotion ladder
# (engine-safety guard applies) — no user shortcut into production.
# ---------------------------------------------------------------------------

_INTAKE_LOCK = _threading.Lock()
_INTAKE_TEST_LOCK = _threading.Lock()


def _intake_board():
    from research.strategy_lab.user_intake import IntakeBoard
    return IntakeBoard(str(LAB_DATA_DIR / "user_intake.json"))


def _audit_intake(actor, action, entry_id, details=None, success=True):
    identity.record_audit(actor, action, "strategy_intake", entry_id,
                          details or {}, success)


@app.post("/strategies/intake")
def strategy_intake_propose(payload: Dict) -> Dict:
    """User describes a strategy; the project scrutinizes it on the spot."""
    _guard(Entitlement.CAN_TRADE)
    actor = _acting_actor() or str(payload.get("requested_by") or "operator")
    from research.strategy_lab.user_intake import (
        UserStrategySpec,
        VetEngine,
    )
    try:
        spec = UserStrategySpec.from_payload(payload)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    vet = VetEngine().vet(spec).as_dict()
    with _INTAKE_LOCK:
        entry = _intake_board().propose(spec, requested_by=actor, vet=vet)
    _audit_intake(actor, "propose", entry["id"],
                  {"asset": spec.asset, "verdict": vet["verdict"]})
    return {"ok": True, "entry": entry}


@app.get("/strategies/intake")
def strategy_intake_list(status: str = "") -> Dict:
    with _INTAKE_LOCK:
        entries = _intake_board().entries(status=status)
    return {"ok": True, "count": len(entries), "entries": entries}


@app.get("/strategies/intake/{entry_id}")
def strategy_intake_get(entry_id: str) -> Dict:
    with _INTAKE_LOCK:
        entry = _intake_board().get(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="intake entry not found")
    return {"ok": True, "entry": entry}


@app.post("/strategies/intake/{entry_id}/vet")
def strategy_intake_vet(entry_id: str, payload: Dict) -> Dict:
    """Re-run the scrutinizer after the user revised the hints (REVISE loop)."""
    _guard(Entitlement.CAN_TRADE)
    actor = _acting_actor() or "operator"
    from research.strategy_lab.user_intake import (
        UserStrategySpec,
        VetEngine,
    )
    with _INTAKE_LOCK:
        board = _intake_board()
        entry = board.get(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="intake entry not found")
        overrides = dict(payload)
        overrides["description"] = entry["spec"]["description"]
        overrides["asset"] = entry["spec"]["asset"]
        spec = UserStrategySpec.from_payload(overrides)
        vet = VetEngine().vet(spec).as_dict()
        updated = board.set_vet(entry_id, vet)
    _audit_intake(actor, "vet", entry_id,
                  {"verdict": vet["verdict"], "requested_by": entry.get("requested_by")})
    return {"ok": True, "vet": vet, "entry": updated}


@app.post("/strategies/intake/{entry_id}/test")
def strategy_intake_test(entry_id: str, payload: Dict) -> Dict:
    """Test a PASS-vetted strategy through the real lab pipeline (blocking).

    On completion the strategy is registered in the lab registry
    (RESEARCH/CANDIDATE). Promotion further up stays governed.
    """
    from research.strategy_lab.contracts import (
        ExitModel,
        StrategyFamily,
        TriggerModel,
    )
    from research.strategy_lab.user_intake import run_user_test
    _guard(Entitlement.CAN_TRADE)
    with _INTAKE_LOCK:
        board = _intake_board()
        entry = board.get(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="intake entry not found")
        vet = entry.get("vet") or {}
        if vet.get("verdict") != "PASS":
            raise HTTPException(
                status_code=409,
                detail="entry must pass vetting (verdict PASS) before testing")
        spec = entry["spec"]
    if not _INTAKE_TEST_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409,
                            detail="another intake test is already running")
    try:
        result = run_user_test(
            entry_id=entry_id,
            asset=spec["asset"],
            family=StrategyFamily(vet["family"]),
            htf_tf=vet["htf_tf"],
            setup_tf=vet["setup_tf"],
            trigger_tf=vet["trigger_tf"],
            trigger_model=TriggerModel(vet["trigger_model"]),
            exit_model=ExitModel(vet["exit_model"]),
            params=vet["params"],
            sessions=spec.get("sessions") or (),
            source=str(payload.get("source") or "mt5"),
            count=int(payload.get("count") or 20000),
            cost_r=float(payload.get("cost_r") or 0.0),
            data_dir=LAB_DATA_DIR,
        )
    except Exception as exc:  # test failures must never crash the API
        log.exception("user strategy intake test failed")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        _INTAKE_TEST_LOCK.release()
    with _INTAKE_LOCK:
        updated = _intake_board().set_test(entry_id,
                                           result["strategy_id"], result)
    # The actor of a test is whoever ran it, not the entry's proposer (who is
    # already recorded on the entry itself).
    _audit_intake(_acting_actor() or entry["requested_by"], "test", entry_id,
                  {"strategy_id": result["strategy_id"],
                   "passed": result["report"]["passed"]})
    return {"ok": True, "result": result, "entry": updated}


@app.post("/strategies/intake/{entry_id}/promote")
def strategy_intake_promote(entry_id: str, payload: Dict) -> Dict:
    """Advance a tested user strategy up the governed promotion ladder.

    The promotion is attributed to the authenticated principal, never to a
    ``requested_by`` the caller puts in the body: the audit ledger is the record
    of WHO governed the change, so a body field must not be able to name
    somebody else.
    """
    _guard(Entitlement.CAN_MANAGE_RISK)
    with _INTAKE_LOCK:
        board = _intake_board()
        entry = board.get(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="intake entry not found")
        sid = entry.get("registry_strategy_id")
    if not sid:
        raise HTTPException(status_code=409,
                            detail="entry not tested yet — no registry strategy")
    requested_by = _acting_actor() or "operator"
    with _lab_lock:
        result = _lab_apply_guarded("promote", sid, "user_intake")
    if result["reason"] == "engine_running":
        raise HTTPException(status_code=409,
                            detail=result.get("detail") or "engine running")
    if not result["applied"]:
        raise HTTPException(status_code=409,
                            detail="promotion not allowed")
    _audit_intake(requested_by, "promote", entry_id,
                  {"strategy_id": sid,
                   "from": result.get("from_stage"),
                   "to": result.get("to_stage")})
    return {"ok": True, "strategy_id": sid, "entry_id": entry_id,
            "from": result.get("from_stage"), "to": result.get("to_stage")}


# ---------------------------------------------------------------------------
# RMI-04 Research -> Strategy bridge
#
# A delivered Research Package (RMI-03) compiles into a lab-native strategy
# candidate -- a StrategyDefinition plus a bounded set of variants from the
# lab genome -- and is registered at RESEARCH with its package -> strategy
# provenance persisted. The bridge never promotes: a passing validation is the
# only thing that moves the strategy to CANDIDATE, and every further step stays
# governed by the shared ReviewLoop promotion path. Nothing here grants a trade
# permission.
# ---------------------------------------------------------------------------

_RESEARCH_STRATEGY_LOCK = _threading.Lock()
_RESEARCH_VALIDATE_LOCK = _threading.Lock()


def _research_bridge():
    from research.strategy_lab.registry import StrategyRegistry
    from research.strategy_lab.research_bridge import (
        ResearchBindingStore,
        ResearchStrategyBridge,
    )
    registry = StrategyRegistry(str(LAB_DATA_DIR / "registry.json"))
    registry.load()
    store = ResearchBindingStore(
        str(LAB_DATA_DIR / "research_strategies.json"))
    return ResearchStrategyBridge(registry, store)


def _audit_research_strategy(actor, action, strategy_id, details=None,
                             success=True):
    identity.record_audit(actor, action, "research_strategy", strategy_id,
                          details or {}, success)


def _research_compile_kwargs(payload: Dict) -> Dict:
    payload = payload or {}
    return {
        "asset": str(payload.get("asset") or ""),
        "family_hint": str(payload.get("family") or ""),
        "htf_tf": str(payload.get("htf_tf") or ""),
        "setup_tf": str(payload.get("setup_tf") or ""),
        "trigger_tf": str(payload.get("trigger_tf") or ""),
        "trigger_model": str(payload.get("trigger_model") or ""),
        "exit_model": str(payload.get("exit_model") or ""),
        "min_rr": payload.get("min_rr") or None,
        "sessions": payload.get("sessions") or (),
    }


@app.get("/research/strategies")
def research_strategies_list(package_id: str = "") -> Dict:
    """List research -> strategy bindings (read-only), optional package filter."""
    bridge = _research_bridge()
    bindings = (bridge.bindings_for_package(package_id) if package_id
                else bridge.bindings())
    return {"ok": True, "count": len(bindings), "bindings": bindings,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/research/strategies/{strategy_id}")
def research_strategy_get(strategy_id: str) -> Dict:
    """Read one research -> strategy binding, or a distinct 404."""
    binding = _research_bridge().get_binding(strategy_id)
    if binding is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "strategy_id": strategy_id,
            "reason": "unknown_strategy",
            "detail": "no research strategy is bound to that id"})
    return {"ok": True, "binding": binding, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/strategies/compile")
def research_strategy_compile(payload: Optional[Dict] = None) -> Dict:
    """Compile a stored package into a candidate proposal (dry run, read-only).

    No registry is written: this is the inspectable "what would this package
    become" surface. A package that names no detector family, or cites no
    evidence, is refused (fail-closed) rather than compiled from thin air.
    """
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    from research.strategy_lab.research_bridge import ResearchBridgeError
    package_id = str((payload or {}).get("package_id") or "")
    try:
        package = _research_factory().get(package_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research factory could not be read",
            "error": str(exc)})
    if package is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "package_id": package_id, "reason": "unknown_package",
            "detail": "no such research package"})
    try:
        proposal = _research_bridge().compiler.compile(
            package, **_research_compile_kwargs(payload))
    except ResearchBridgeError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "not_compilable", "detail": str(exc)})
    return {"ok": True, "proposal": proposal.as_dict(), "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/strategies/register")
def research_strategy_register(payload: Optional[Dict] = None) -> Dict:
    """Compile and register a research package as a RESEARCH strategy.

    Governed mutation: the compiled flagship is registered in the lab registry
    at RESEARCH and its package -> strategy provenance is persisted. No
    promotion happens here (a passing validation is the only way up).
    """
    actor = _acting_actor()
    guard = _guard_factory(actor)
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    from research.strategy_lab.research_bridge import ResearchBridgeError
    payload = payload or {}
    package_id = str(payload.get("package_id") or "")
    try:
        package = _research_factory().get(package_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the research factory could not be read",
            "error": str(exc)})
    if package is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "package_id": package_id, "reason": "unknown_package",
            "detail": "no such research package"})
    try:
        with _RESEARCH_STRATEGY_LOCK:
            bridge = _research_bridge()
            proposal = bridge.compile(package,
                                      **_research_compile_kwargs(payload))
            with _lab_lock:
                result = bridge.register(proposal)
    except ResearchBridgeError as exc:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "not_registered", "detail": str(exc)})
    _audit_research_strategy(actor, "research_strategy.register",
                             result["strategy_id"],
                             {"package_id": package_id,
                              "stage": result["stage"]})
    return {"ok": True, **result, "proposal": proposal.as_dict(),
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/research/strategies/{strategy_id}/validate")
def research_strategy_validate(strategy_id: str,
                               payload: Optional[Dict] = None) -> Dict:
    """Run a registered research strategy through the real lab pipeline.

    Uses the same candle -> features -> runner -> validation machinery as the
    automated runs (no lookahead). On a *passing* report the registry entry is
    promoted RESEARCH -> CANDIDATE; a failing report leaves it at RESEARCH.
    Nothing here can reach VALIDATED or above -- that stays the governed
    ReviewLoop's call.
    """
    actor = _acting_actor()
    _guard(Entitlement.CAN_TRADE)
    from research.strategy_lab.research_bridge import (
        ResearchBridgeError,
        ResearchStrategyProposal,
        run_research_validation,
    )
    bridge = _research_bridge()
    binding = bridge.get_binding(strategy_id)
    if binding is None:
        raise HTTPException(
            status_code=404,
            detail="no research strategy is bound to that id")
    try:
        proposal = ResearchStrategyProposal.from_binding(binding)
    except ResearchBridgeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    payload = payload or {}
    if not _RESEARCH_VALIDATE_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="another research validation is already running")
    try:
        result = run_research_validation(
            proposal,
            source=str(payload.get("source") or "mt5"),
            count=int(payload.get("count") or 20000),
            cost_r=float(payload.get("cost_r") or 0.0),
            start_pos=int(payload.get("start_pos") or 0),
            data_dir=LAB_DATA_DIR)
    except Exception as exc:  # validation failures must never crash the API
        log.exception("research strategy validation failed")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        _RESEARCH_VALIDATE_LOCK.release()
    _audit_research_strategy(actor, "research_strategy.validate", strategy_id,
                             {"passed": result["report"]["passed"],
                              "stage": result["stage"]})
    return {"ok": True, "result": result}


# ---------------------------------------------------------------------------
# RMI-05 Strategy Asset Layer
#
# A strategy registered by the lab (or the RMI-04 bridge) becomes a first-class
# asset: durable operator-authored metadata plus a provenance view, valued only
# from real evidence (its validation report and its live performance) through a
# pluggable valuation model. This layer never promotes, never trades and never
# grants a permission -- it is a read-mostly view over the governed registry.
# ---------------------------------------------------------------------------

_ASSET_METADATA_LOCK = _threading.Lock()


def _asset_layer():
    from research.strategy_lab.assets import (
        StrategyAssetLayer,
        StrategyAssetMetadataStore,
    )
    from research.strategy_lab.registry import StrategyRegistry
    from research.strategy_lab.research_bridge import ResearchBindingStore
    registry = StrategyRegistry(str(LAB_DATA_DIR / "registry.json"))
    registry.load()
    bindings = ResearchBindingStore(
        str(LAB_DATA_DIR / "research_strategies.json"))
    metadata = StrategyAssetMetadataStore(
        str(LAB_DATA_DIR / "strategy_assets.json"))
    return StrategyAssetLayer(registry, bindings=bindings, metadata=metadata)


@app.get("/strategy-assets")
def strategy_assets_list() -> Dict:
    """List every registered strategy as a valued asset (read-only)."""
    assets = _asset_layer().assets()
    return {"ok": True, "count": len(assets),
            "assets": [a.as_dict() for a in assets],
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/strategy-assets/{strategy_id}")
def strategy_asset_get(strategy_id: str) -> Dict:
    """Read one strategy asset (metadata + provenance + valuation) or 404."""
    asset = _asset_layer().asset(strategy_id)
    if asset is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "strategy_id": strategy_id,
            "reason": "unknown_strategy",
            "detail": "no such strategy is registered in the lab"})
    return {"ok": True, "asset": asset.as_dict(), "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/strategy-assets/{strategy_id}/metadata")
def strategy_asset_metadata(strategy_id: str,
                            payload: Optional[Dict] = None) -> Dict:
    """Attach operator-authored metadata to a registered strategy (governed).

    Metadata may only be attached to a strategy that already exists in the lab
    registry (fail-closed); the call never registers or promotes anything.
    """
    actor = _acting_actor()
    _guard(Entitlement.CAN_MANAGE_RISK)
    from research.strategy_lab.assets import StrategyAssetError
    try:
        with _ASSET_METADATA_LOCK:
            metadata = _asset_layer().attach_metadata(strategy_id,
                                                      payload or {})
    except StrategyAssetError as exc:
        return JSONResponse(status_code=404, content={
            "ok": False, "strategy_id": strategy_id,
            "reason": "unknown_strategy", "detail": str(exc)})
    try:
        identity.record_audit(actor, "strategy_asset.metadata",
                              "strategy_asset", strategy_id,
                              {"keys": sorted(k for k in metadata
                                              if k not in (
                                                  "strategy_id",
                                                  "created_at",
                                                  "updated_at"))})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "strategy_id": strategy_id, "metadata": metadata,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# S1 Strategy Factory
#
# One factory pipeline over the RMI-04 seam: a declarative StrategySpec is
# compiled into a versioned build (lab genome DNA + content hash), registered
# at RESEARCH, and driven through the single shared validation engine. The
# factory never promotes past CANDIDATE and never grants a trade permission.
# ---------------------------------------------------------------------------

_FACTORY_BUILD_LOCK = _threading.Lock()
_FACTORY_VALIDATE_LOCK = _threading.Lock()


def _factory_layer():
    from research.strategy_lab.factory import FactorySpecStore
    from research.strategy_lab.registry import StrategyRegistry
    registry = StrategyRegistry(str(LAB_DATA_DIR / "registry.json"))
    registry.load()
    store = FactorySpecStore(str(LAB_DATA_DIR / "factory_specs.json"))
    return registry, store


def _factory_spec(payload: Optional[Dict]):
    from research.strategy_lab.factory import StrategySpec
    return StrategySpec.from_dict(payload or {})


@app.get("/strategy-factory/specs")
def strategy_factory_specs(spec_id: str = "") -> Dict:
    """List persisted factory builds (read-only), optional spec filter."""
    _, store = _factory_layer()
    rows = store.for_spec(spec_id) if spec_id else store.rows()
    return {"ok": True, "count": len(rows), "specs": rows, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/strategy-factory/specs/{strategy_id}")
def strategy_factory_spec_get(strategy_id: str) -> Dict:
    """Read one persisted factory build, or a distinct 404."""
    _, store = _factory_layer()
    row = store.get(strategy_id)
    if row is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "strategy_id": strategy_id,
            "reason": "unknown_strategy",
            "detail": "no factory build is persisted for that id"})
    return {"ok": True, "spec": row, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/strategy-factory/compile")
def strategy_factory_compile(payload: Optional[Dict] = None) -> Dict:
    """Compile a StrategySpec into a build (dry run, read-only)."""
    guard = _guard_factory(_acting_actor())
    if guard is not None:
        return guard
    from research.strategy_lab.factory import StrategyFactory
    build = StrategyFactory().compile(_factory_spec(payload))
    return {"ok": build.ok, "build": build.as_dict(), "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/strategy-factory/build")
def strategy_factory_build(payload: Optional[Dict] = None) -> Dict:
    """Compile a spec and register it at RESEARCH (governed, never higher)."""
    actor = _acting_actor()
    guard = _guard_factory(actor)
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    from research.strategy_lab.factory import StrategyFactoryError, build_spec
    try:
        with _FACTORY_BUILD_LOCK:
            registry, store = _factory_layer()
            with _lab_lock:
                result = build_spec(_factory_spec(payload), registry,
                                    store=store)
    except StrategyFactoryError as exc:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "not_built", "detail": str(exc)})
    try:
        identity.record_audit(actor, "strategy_factory.build",
                              "strategy_factory", result["strategy_id"],
                              {"stage": result["stage"]})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **result, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.post("/strategy-factory/{strategy_id}/validate")
def strategy_factory_validate(strategy_id: str,
                              payload: Optional[Dict] = None) -> Dict:
    """Run a persisted factory build through the shared lab pipeline.

    Same candle -> features -> runner -> folds -> validation engine as RMI-04.
    A passing report promotes RESEARCH -> CANDIDATE; nothing here reaches
    VALIDATED or above.
    """
    actor = _acting_actor()
    _guard(Entitlement.CAN_TRADE)
    from research.strategy_lab.factory import StrategyFactory, run_spec
    _, store = _factory_layer()
    row = store.get(strategy_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail="no factory build is persisted for that id")
    build = StrategyFactory().compile(_factory_spec(row.get("spec")))
    if not build.ok:
        raise HTTPException(status_code=409, detail="; ".join(build.reasons))
    payload = payload or {}
    if not _FACTORY_VALIDATE_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="another factory validation is already running")
    try:
        result = run_spec(build,
                          source=str(payload.get("source") or "mt5"),
                          count=int(payload.get("count") or 20000),
                          cost_r=float(payload.get("cost_r") or 0.0),
                          start_pos=int(payload.get("start_pos") or 0),
                          data_dir=LAB_DATA_DIR)
    except Exception as exc:  # validation failures must never crash the API
        log.exception("strategy factory validation failed")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        _FACTORY_VALIDATE_LOCK.release()
    try:
        identity.record_audit(actor, "strategy_factory.validate",
                              "strategy_factory", strategy_id,
                              {"passed": result["report"]["passed"],
                               "stage": result["stage"]})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "result": result}


# ---------------------------------------------------------------------------
# S3 AI Workforce
#
# Ten named section-8 seats (the same seats the UX-13 surface renders) on a
# governed worker loop: a seat may be assigned a bounded task and returns a
# PROPOSAL. The AI Action Gateway refuses Promote Live / Change Risk / Execute a
# Trade / Modify Production and routes them to the Risk Governor and Governance
# OS. Seats propose, never execute; no route here grants a trade permission.
# ---------------------------------------------------------------------------

_WORKFORCE_LOCK = _threading.Lock()


def _workforce_service():
    from research.workforce.service import (
        WorkerProposalStore,
        WorkforceService,
    )
    store = WorkerProposalStore(
        str(LAB_DATA_DIR / "workforce_proposals.json"))
    return WorkforceService(store=store)


def _workforce_unknown_seat(seat_id: str) -> JSONResponse:
    return JSONResponse(status_code=404, content={
        "ok": False, "seat_id": seat_id, "reason": "unknown_seat",
        "detail": "no such seat in the workforce"})


@app.get("/workforce/seats")
def workforce_seats() -> Dict:
    """List the ten named AI seats and the roster summary (read-only)."""
    service = _workforce_service()
    seats = service.seats()
    return {"ok": True, "count": len(seats), "seats": seats,
            "summary": service.summary(), "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/workforce/seats/{seat_id}")
def workforce_seat_get(seat_id: str) -> Dict:
    """Read one named seat, or a distinct 404."""
    seat = _workforce_service().seat(seat_id)
    if seat is None:
        return _workforce_unknown_seat(seat_id)
    return {"ok": True, "seat": seat, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/workforce/proposals")
def workforce_proposals(seat_id: str = "") -> Dict:
    """List seats' proposals (newest first), optional seat filter (read-only)."""
    service = _workforce_service()
    rows = (service.proposals_for(seat_id) if seat_id
            else service.proposals())
    return {"ok": True, "count": len(rows), "proposals": rows,
            "read_only": True, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


@app.get("/workforce/proposals/{proposal_id}")
def workforce_proposal_get(proposal_id: str) -> Dict:
    """Read one proposal, or a distinct 404."""
    row = _workforce_service().proposal(proposal_id)
    if row is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "proposal_id": proposal_id,
            "reason": "unknown_proposal",
            "detail": "no such proposal in the workforce journal"})
    return {"ok": True, "proposal": row, "read_only": True,
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/workforce/{seat_id}/propose")
def workforce_propose(seat_id: str, payload: Optional[Dict] = None) -> Dict:
    """Assign a bounded task to a seat; the seat returns a PROPOSAL, never execution."""
    actor = _acting_actor()
    guard = _guard_factory(actor)
    if guard is not None:
        return guard
    # Proposing work is a governed agent action, not a free-form console helper:
    # it writes a durable seat journal and can drive follow-on research. The
    # gateway route already requires this capability; the propose seam must not
    # be the cheaper back door to the same seats.
    _guard(Entitlement.CAN_MANAGE_RISK)
    service = _workforce_service()
    if service.seat(seat_id) is None:
        return _workforce_unknown_seat(seat_id)
    payload = payload or {}
    try:
        with _WORKFORCE_LOCK:
            proposal = service.propose(
                seat_id=seat_id,
                brief=payload.get("brief", ""),
                note=payload.get("note", ""),
                model=payload.get("model", ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_assignment", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the workforce journal could not be written",
            "error": str(exc)})
    try:
        identity.record_audit(actor, "workforce.propose", "workforce_seat",
                              seat_id,
                              {"proposal_id": proposal["proposal_id"],
                               "act": "propose"})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "proposal": proposal, "action": "proposed",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.post("/workforce/{seat_id}/action")
def workforce_action(seat_id: str, payload: Optional[Dict] = None) -> Dict:
    """Ask the AI Action Gateway whether a seat may take an action.

    The four forbidden actions (Promote Live / Change Risk / Execute a Trade /
    Modify Production) are refused here with 403 and routed to the Risk Governor
    / Governance OS; only `propose` is allowed. This is 'seats propose, never
    execute' as a live control, not a banner.
    """
    actor = _acting_actor()
    guard = _guard_factory(actor)
    if guard is not None:
        return guard
    _guard(Entitlement.CAN_MANAGE_RISK)
    service = _workforce_service()
    if service.seat(seat_id) is None:
        return _workforce_unknown_seat(seat_id)
    payload = payload or {}
    decision = service.request_action(seat_id=seat_id,
                                      action=payload.get("action", ""),
                                      target=payload.get("target", ""))
    try:
        if not decision["allowed"]:
            identity.record_audit(actor, "workforce.action_refused",
                                  "workforce_seat", seat_id,
                                  {"action": decision["action"],
                                   "reason": decision["reason"],
                                   "routed_to": decision["routed_to"]})
        else:
            identity.record_audit(actor, "workforce.action_allowed",
                                  "workforce_seat", seat_id,
                                  {"action": decision["action"]})
    except Exception:  # noqa: BLE001
        pass
    if not decision["allowed"]:
        return JSONResponse(status_code=403, content={
            "ok": False, "reason": decision["reason"],
            "routed_to": decision["routed_to"], "decision": decision,
            "is_authorisation": False, "trade_authority": "risk/governor.py"})
    return {"ok": True, "decision": decision, "is_authorisation": False,
            "trade_authority": "risk/governor.py"}


# ---------------------------------------------------------------------------
# Phase 8/9 monitoring surfaces (M9.1/M9.2)
# ---------------------------------------------------------------------------


def _lab_registry_entries():
    return lab_strategies()


@app.get("/research/summary")
def research_summary() -> Dict:
    """M9.1: research-run pass/fail bottlenecks across validation gates.

    Aggregates the persisted registry: per-stage counts, how many validated,
    and which gate fails most often (the pass-fail bottleneck worth
    attacking next in the Strategy Lab).
    """
    entries = _lab_registry_entries()
    by_stage: Dict[str, int] = {}
    validated_count = 0
    gate_fail: Dict[str, int] = {}
    gate_total: Dict[str, int] = {}
    for e in entries:
        stage = e.get("stage", "unknown")
        by_stage[stage] = by_stage.get(stage, 0) + 1
        v = e.get("validation")
        if not v:
            continue
        validated_count += 1
        for gate, ok in (v.get("gates") or {}).items():
            gate_total[gate] = gate_total.get(gate, 0) + 1
            if not ok:
                gate_fail[gate] = gate_fail.get(gate, 0) + 1
    bottlenecks = sorted(
        [{"gate": g, "fails": f, "evaluated": gate_total.get(g, 0)}
         for g, f in gate_fail.items()],
        key=lambda x: -x["fails"])
    return {
        "ok": True,
        "registered": len(entries),
        "validated": validated_count,
        "by_stage": by_stage,
        "bottlenecks": bottlenecks,
        "template": "work the highest-fail gate first in the Strategy Lab",
    }


# ---------------------------------------------------------------------------
# Research Factory pipeline (UX-14, row 768). One honest live read that walks
# the WebInterface spec's Research Factory (section 8, line 140): External
# World -> n8n -> Normalization -> Deduplication -> Ollama -> Evidence ->
# Research Queue -> Paperclip/CrewAI -> Research Mission -> Strategy Lab ->
# Validation -> Governance. Every figure is a live count read from the same
# canonical service the individual surfaces read -- never a hard-coded number,
# never a guess for an empty store. A stage whose store cannot be read, or
# that is a processing step rather than a ledger (the Ollama layer reports
# reachability, not a count), carries count=null; the UI renders "--".
# ---------------------------------------------------------------------------

RESEARCH_FACTORY_STAGES = (
    "external_world",
    "n8n",
    "normalization",
    "deduplication",
    "ollama",
    "evidence",
    "research_queue",
    "paperclip_crewai",
    "research_mission",
    "strategy_lab",
    "validation",
    "governance",
)


def _research_factory_pipeline() -> List[Dict]:
    from research.evidence_plane import EvidencePlaneService

    def _safe_summary(reader) -> Dict:
        try:
            value = reader()
        except Exception:  # noqa: BLE001
            return {}
        return value if isinstance(value, dict) else {}

    def _safe_entries(reader):
        try:
            value = reader()
        except Exception:  # noqa: BLE001
            return None
        return value if isinstance(value, list) else None

    sources = _safe_summary(lambda: _research_sources_service().summary())
    evidence = _safe_summary(EvidencePlaneService().summary)
    queue = _safe_summary(lambda: _research_queue_service().summary())
    missions = _safe_summary(lambda: _research_mission_service().summary())
    mission_status = missions.get("per_status") or {}
    lab_entries = _safe_entries(_lab_registry_entries)
    lab_total = None if lab_entries is None else len(lab_entries)
    validated = (None if lab_entries is None
                 else sum(1 for e in lab_entries if e.get("validation")))
    cr_rows = _safe_entries(lambda: _cr_store().list())
    governance = None if cr_rows is None else len(cr_rows)

    return [
        {"stage": "external_world", "count": sources.get("total")},
        {"stage": "n8n", "count": sources.get("synced")},
        {"stage": "normalization", "count": sources.get("active")},
        {"stage": "deduplication", "count": evidence.get("total")},
        {"stage": "ollama", "count": None},
        {"stage": "evidence", "count": evidence.get("total")},
        {"stage": "research_queue", "count": queue.get("total")},
        {"stage": "paperclip_crewai",
         "count": mission_status.get("running")},
        {"stage": "research_mission", "count": missions.get("total")},
        {"stage": "strategy_lab", "count": lab_total},
        {"stage": "validation", "count": validated},
        {"stage": "governance", "count": governance},
    ]


@app.get("/research/factory")
def research_factory_surface() -> Dict:
    """UX-14 (row 768): one live read over the whole Research Factory.

    Walks the WebInterface pipeline (spec section 8, line 140) from the
    External World through n8n, normalization, deduplication, the Ollama
    layer, the Evidence Plane, the research queue and missions, the Strategy
    Lab, validation and governance. Read-only: no mutation, no authorisation.
    """
    return {
        "ok": True,
        "stages": _research_factory_pipeline(),
        "read_only": True,
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.get("/research/gates")
def research_gates() -> List[Dict]:
    """M9.1: per-strategy validation gate table (pass/fail detail)."""
    rows = []
    for e in _lab_registry_entries():
        v = e.get("validation")
        if not v:
            continue
        rows.append({
            "strategy_id": e["strategy_id"],
            "stage": e.get("stage"),
            "passed": v.get("passed"),
            "samples": v.get("samples"),
            "expected_value": v.get("expected_value"),
            "gates": v.get("gates", {}),
            "drawdown_gate": v.get("drawdown_gate"),
        })
    return rows


@app.get("/research/promotions")
def research_promotions() -> Dict:
    """M9.2: promotion monitoring - transition timeline + current ladder.

    Parses the registry's append-only history lines
    (``registered#stage`` / ``promote#stage`` / ``quarantine#reason``) into a
    per-strategy timeline so CANDIDATE -> VALIDATED -> PAPER -> PRODUCTION
    flow can be audited and monitored.
    """
    entries = _lab_registry_entries()
    timeline = []
    for e in entries:
        events = []
        for line in e.get("history", []):
            if not line or "#" not in line:
                continue
            kind, _, value = line.partition("#")
            events.append({"kind": kind, "value": value})
        timeline.append({
            "strategy_id": e["strategy_id"],
            "stage": e["stage"],
            "events": events,
        })
    by_stage = {}
    for e in entries:
        by_stage[e["stage"]] = by_stage.get(e["stage"], 0) + 1
    return {"ok": True, "by_stage": by_stage, "timeline": timeline}


@app.get("/learning/split")
def learning_split() -> Dict:
    """M8.4: research vs execution learning - split tracks, split stores.

    Research learning reads the Strategy Lab observation corpus; execution
    learning reads the filled Experience Ledger (slippage/latency/PnL). The
    two tracks are reported side by side and are never merged.
    """
    from learning.learning_split import split as _split

    rows = list(ledger.all())
    recorder = _lab_recorder()
    observations = recorder.all()
    result = _split(records=rows, observations=observations)
    lab_results = _lab_results() or {}
    from research.strategy_lab.learning_proposals import (
        build_learning_proposals,
    )
    result["generation_proposals"] = build_learning_proposals(
        observations,
        source=lab_results.get("source"),
        count=lab_results.get("count"),
        start_pos=lab_results.get("start_pos", 0),
        cost_r=lab_results.get("cost_r"),
        run_id=lab_results.get("run_id"),
        validation_reports=lab_results.get("validation_reports", []),
    )
    return result


@app.get("/monitoring/drift")
def drift_status() -> Dict:
    """M9.3: runtime drift monitoring + quarantine review proposals.

    Computes per-strategy degradation signals from ledger records carrying a
    strategy_id, then lists sustained-alert strategies as *proposals* for the
    governance quarantine path. Read-only: nothing is demoted here.
    """
    ledger.load_from_db()
    from operations.drift import DriftMonitor, DriftThresholds

    monitor = DriftMonitor(thresholds=DriftThresholds())
    monitor.observe(ledger.all())
    signals = monitor.evaluate()
    proposals = [
        {"strategy_id": p["strategy_id"], "reasons": p["reasons"],
         "current": p["current"]}
        for p in monitor.quarantine_proposals(evaluate_first=False)
    ]
    return {
        "ok": True,
        "watched": len(signals),
        "alerts": sum(1 for s in signals if s.status == "alert"),
        "watch": sum(1 for s in signals if s.status == "watch"),
        "signals": [s.as_dict() for s in signals],
        "quarantine_proposals": proposals,
        "contract": ("drift only proposes; quarantine is a governance act via "
                     "/research/quarantine"),
    }


# ---------------------------------------------------------------------------
# M9.4 explicit quality monitoring / M9.5 ongoing review loop
# ---------------------------------------------------------------------------


@app.get("/monitoring/quality")
def quality_status() -> Dict:
    """M9.4: macro freshness, ownership integrity, and confluence quality are
    monitored explicitly. Read-only; each area carries a verdict.
    """
    ledger.load_from_db()
    from operations.macro_feed import macro_updater
    from operations.quality import quality_report
    from schools.board import school_board

    report = quality_report(
        records=ledger.all(),
        macro_status=macro_updater.status(),
        confluence_history=school_board.confluence_history(),
        refresh_seconds=macro_updater.refresh_seconds,
    )
    return {"ok": True, "status": report["status"],
            "generated_at": report["generated_at"],
            "areas": report["areas"],
            "contract": report["contract"]}


@app.get("/monitoring/review")
def review_queue() -> Dict:
    """M9.5: read-only ongoing-review queue.

    Lists quarantine proposals (from drift) and promotion candidates, each
    flagged with the live-execution safety guard. Nothing is mutated here.
    """
    ledger.load_from_db()
    from operations.quality import ReviewLoop

    loop = ReviewLoop(registry=_lab_registry())
    queue = loop.queue(ledger.all())
    queue["ok"] = True
    queue["contract"] = ("queue is advisory; mutate via /ops/review/apply, "
                         "which defers while an engine executes the asset")
    return queue


@app.post("/ops/review/apply")
def review_apply(payload: Dict) -> Dict:
    """M9.5: apply one registry transition from the review queue.

    Mutations are deferred (409) while a LIVE/CEX engine is actively running
    the affected asset's loop, so the review loop never destabilizes live
    execution. Quarantine stays a governance act: it still goes through the
    registry's demote() transition with an audit history line. Demote
    steps one stage down through the registry's step_down() transition.
    """
    kind = payload.get("kind", "")
    strategy_id = payload.get("strategy_id", "")
    reason = payload.get("reason", "")
    _guard(Entitlement.CAN_MANAGE_RISK)
    if kind not in ("promote", "quarantine", "demote"):
        raise HTTPException(status_code=400,
                            detail="kind must be 'promote', 'quarantine' or 'demote'")

    with _lab_lock:
        from operations.quality import ReviewLoop
        loop = ReviewLoop(registry=_lab_registry())
        result = loop.apply(kind=kind, strategy_id=strategy_id, reason=reason)

    if result["reason"] == "unknown_strategy":
        raise HTTPException(status_code=404, detail="strategy not registered")
    if result["reason"] == "engine_running":
        raise HTTPException(
            status_code=409, detail=result.get("detail") or "engine running")
    if result["reason"] == "tokenized_equity_research_only":
        raise HTTPException(
            status_code=409,
            detail=result.get("detail") or result["reason"])
    if result["reason"] == "registry_refused":
        raise HTTPException(status_code=409,
                            detail="registry refused the transition")
    if not result["applied"]:
        raise HTTPException(status_code=409, detail=result.get("reason", "not applied"))
    from operations.event_feed import event_feed
    event_feed.publish("transition", "registry", actor=_acting_actor() or "api", payload={
        "kind": kind, "strategy_id": strategy_id, "asset": result.get("asset", ""),
        "from_stage": result.get("from_stage"), "to_stage": result.get("to_stage"),
        "reason": reason or "review_loop",
    })
    return {"ok": True, **result}


# ---------------------------------------------------------------------------
# Phase B Feature Store -- reproducible feature manifests (28.15)
# ---------------------------------------------------------------------------


@app.get("/features/store")
def features_store(strategy_id: str = "") -> Dict:
    """Read the reproducible feature manifest(s) recorded by lab runs.

    Read-only and not entitlement-gated: the manifest holds a feature
    specification, a market provenance fingerprint and a content hash -- no
    positions, credentials or prices to act on. A missing strategy is reported
    as absent, never fabricated.
    """
    from research.strategy_lab.feature_store import FeatureStore

    store = FeatureStore(str(LAB_DATA_DIR / "feature_store.json"))
    if strategy_id:
        manifest = store.get(strategy_id)
        return {"ok": True, "found": manifest is not None,
                "manifest": manifest}
    rows = store.rows()
    return {"ok": True, "count": len(rows), "manifests": rows,
            "note": ("a manifest records the feature specification, market "
                     "provenance and row content hash -- the rows themselves "
                     "are re-extractable, not stored")}


# ---------------------------------------------------------------------------
# Autonomous Operations -- the scheduled view of the M9.5 review loop (Phase D)
# ---------------------------------------------------------------------------

@app.get("/ops/autonomous/status")
def autonomous_status() -> Dict:
    """Read-only status of the autonomous review loop.

    Not entitlement-gated: the operator must be able to SEE whether the loop
    is running and what it last did without holding CAN_MANAGE_RISK, and the
    payload contains no order, credential or position data. The loop itself is
    opt-in via TRADERAIG_AUTONOMOUS_OPS and always routes through the same
    ReviewLoop guard the manual endpoints use.
    """
    from operations.autonomous import autonomous_ops
    status = autonomous_ops.status()
    status["contract"] = ("applies only what the M9.5 ReviewLoop permits; "
                          "quarantine/promotion still defer while an engine "
                          "executes the asset, and it never trades")
    return {"ok": True, **status}


@app.post("/ops/autonomous/start")
def autonomous_start(payload: Optional[Dict] = None) -> Dict:
    """Start the scheduled autonomous review loop (opt-in, guarded)."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    from operations.autonomous import autonomous_ops
    interval = float((payload or {}).get("interval", 900))
    started = autonomous_ops.start(interval)
    if not started:
        raise HTTPException(
            status_code=409,
            detail=("TRADERAIG_AUTONOMOUS_OPS is not enabled; set it to 1 to "
                    "let the loop run unattended"))
    return {"ok": True, "started": True, "status": autonomous_ops.status()}


@app.post("/ops/autonomous/stop")
def autonomous_stop() -> Dict:
    _guard(Entitlement.CAN_MANAGE_RISK)
    from operations.autonomous import autonomous_ops
    autonomous_ops.stop()
    return {"ok": True, "stopped": True, "status": autonomous_ops.status()}


@app.post("/ops/autonomous/cycle")
def autonomous_cycle() -> Dict:
    """Run exactly one autonomous review pass now (deterministic, not scheduled).

    Useful to make the loop's behaviour observable on demand: it performs the
    same observe -> propose -> apply the scheduler would, and returns what it
    applied, deferred and refused.
    """
    _guard(Entitlement.CAN_MANAGE_RISK)
    from operations.autonomous import autonomous_ops
    return {"ok": True, "result": autonomous_ops.run_once()}


# ---------------------------------------------------------------------------
# Change Governance — audited change-request tracker + approval loop
# ---------------------------------------------------------------------------


def _audit_change(actor, action, cr_id, details=None, success=True):
    from governance.identity import identity
    identity.record_audit(actor, action, "change_request", cr_id,
                          details or {}, success)


def _cr_store():
    from governance.change_requests import change_board
    return change_board


@app.get("/governance/change-requests")
def change_requests_list(status: str = "") -> Dict:
    """Change Governance: list change requests (optionally by status)."""
    status = status or None
    if status and status not in ("pending", "approved", "denied", "cancelled"):
        raise HTTPException(status_code=400,
                            detail="status must be pending/approved/denied/cancelled")
    returns = _cr_store().list(status=status)
    return {"ok": True, "count": len(returns), "requests": returns}


@app.post("/governance/change-requests")
def change_request_submit(payload: Dict) -> Dict:
    """Submit a change request; the registry is never mutated here."""
    actor = _acting_actor()
    _guard(Entitlement.CAN_MANAGE_RISK)
    kind = payload.get("kind", "")
    target = payload.get("target", "")
    reason = payload.get("reason", "")
    requested_by = actor or str(payload.get("requested_by", "") or "operator")
    if kind not in ("promote", "quarantine", "demote", "config"):
        raise HTTPException(status_code=400, detail="unknown change kind")
    try:
        cr = _cr_store().submit(kind=kind, target=target, reason=reason,
                                payload=payload.get("payload"),
                                requested_by=requested_by)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from operations.event_feed import event_feed
    event_feed.publish("requested", "change", actor=requested_by, payload={
        "kind": kind, "target": target, "reason": reason, "request_id": cr.id})
    identity.record_audit(requested_by, "governance.change_request.submit",
                          "change_request", cr.id,
                          {"kind": kind, "target": target})
    return {"ok": True, "request": cr.as_dict()}


@app.post("/governance/change-requests/{cr_id}/approve")
def change_request_approve(cr_id: str, payload: Dict) -> Dict:
    """Approve a pending change. Promote/quarantine/demote are applied under
    the
    engine-safety guard; a running engine defers the request (request stays
    pending, 409) instead of destabilizing live execution."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    # The decision must be attributed to the authenticated caller, never to a
    # body field: a caller that can supply "decided_by" can otherwise attribute
    # an approval to anyone, which breaks the audit this route exists to feed.
    decided_by = _acting_actor() or "operator"
    reason = payload.get("reason", "")
    with _lab_lock:
        result = _cr_store().approve(
            cr_id, decided_by=decided_by, reason=reason,
            registry=_lab_registry(), audit=_audit_change)
    if not result["ok"]:
        err = result.get("reason", "not_approved")
        if err == "unknown_request":
            raise HTTPException(status_code=404, detail="unknown change request")
        if err == "not_pending":
            raise HTTPException(status_code=409, detail=f"request already {result.get('status')}")
        if err in ("engine_running", "registry_refused", "not_applied"):
            raise HTTPException(status_code=409,
                                detail=f"{err}: {result.get('detail', '')} — request stays pending")
        raise HTTPException(status_code=409, detail=result.get("reason", "not approved"))
    from operations.event_feed import event_feed
    cr = _cr_store().get(cr_id)
    event_feed.publish("decided", "change", actor=decided_by, payload={
        "kind": cr.kind if cr else "", "target": cr.target if cr else cr_id,
        "reason": reason or (cr.reason if cr else ""),
        "outcome": result.get("to_stage") or "approved", "request_id": cr_id})
    return {"ok": True, **result}


@app.post("/governance/change-requests/{cr_id}/deny")
def change_request_deny(cr_id: str, payload: Dict) -> Dict:
    _guard(Entitlement.CAN_MANAGE_RISK)
    decided_by = _acting_actor() or "operator"
    reason = payload.get("reason", "")
    result = _cr_store().deny(cr_id, decided_by=decided_by, reason=reason)
    if not result["ok"]:
        if result.get("reason") == "unknown_request":
            raise HTTPException(status_code=404, detail="unknown change request")
        raise HTTPException(status_code=409, detail=f"request already {result.get('status')}")
    from operations.event_feed import event_feed
    cr = _cr_store().get(cr_id)
    event_feed.publish("decided", "change", actor=decided_by, payload={
        "kind": cr.kind if cr else "", "target": cr.target if cr else cr_id,
        "reason": reason, "outcome": "denied", "request_id": cr_id})
    return {"ok": True, **result}


@app.post("/governance/change-requests/{cr_id}/cancel")
def change_request_cancel(cr_id: str, payload: Dict) -> Dict:
    _guard(Entitlement.CAN_MANAGE_RISK)
    requested_by = _acting_actor() or "operator"
    result = _cr_store().cancel(cr_id, requested_by=requested_by)
    if not result["ok"]:
        if result.get("reason") == "unknown_request":
            raise HTTPException(status_code=404, detail="unknown change request")
        raise HTTPException(status_code=409, detail=f"request already {result.get('status')}")
    from operations.event_feed import event_feed
    cr = _cr_store().get(cr_id)
    event_feed.publish("decided", "change", actor=requested_by, payload={
        "kind": cr.kind if cr else "", "target": cr.target if cr else cr_id,
        "reason": "cancelled", "outcome": "cancelled", "request_id": cr_id})
    return {"ok": True, **result}


# ---------------------------------------------------------------------------
# Live operations feed (dashboard / copy-engine consumers)
# ---------------------------------------------------------------------------


@app.get("/ops/events")
def ops_events(after: int = 0, topic: str = "") -> Dict:
    """Resume-by-id event stream for dashboard/copy-engine consumers."""
    from operations.event_feed import event_feed
    events = event_feed.since(after=after, topic=topic or None)
    return {"ok": True, "count": len(events), "latest": event_feed.latest,
            "events": events}


@app.get("/events/log")
def events_log(limit: int = 100, event_type: str = "",
               correlation_id: str = "") -> Dict:
    """Read the durable unified event log (the persistence projection).

    Read-only view of `event_log`. The durable writer is opt-in
    (`TRADERAIG_EVENT_LOG`), so an empty log here means it is simply not
    enabled -- not that nothing happened. `correlation_id` narrows to one
    causal chain; otherwise `event_type` filters, newest-last.
    """
    from persistence import events as event_log
    from persistence.repositories import EventLogRepository

    limit = max(1, min(int(limit), 1000))
    repo = EventLogRepository()
    if correlation_id:
        items = repo.by_correlation(correlation_id, limit=limit)
    else:
        items = repo.list(limit=limit, event_type=event_type or None)
    return {"ok": True, "enabled": event_log.enabled_by_env(),
            "count": len(items), "events": items}


@app.get("/events/replay")
def events_replay(limit: int = 200, event_type: str = "") -> Dict:
    """Phase B Event Store: replay the archived ops/events feed.

    The live feed (`/ops/events`) is a bounded in-process ring; this reads the
    durable archive of the same events back in causal order. Only events
    published while `TRADERAIG_EVENT_ARCHIVE` was on are present, so an empty
    replay means "not archived", never "nothing happened". Read-only, and it
    grants no authority.
    """
    from operations.event_archive import event_archive

    out = event_archive.replay(limit=limit, event_type=event_type)
    return {"ok": True, **out}


@app.get("/ops/copy/follower")
def copy_follower() -> Dict:
    """Copy-engine consumer: reads the shared feed and mirrors master
    registry transitions into a follower view (read-only mirror)."""
    from operations.copy_engine import copy_engine
    copy_engine.consume()
    return {"ok": True, "source": "live",
            "portfolio": copy_engine.follower_portfolio()}


# ---------------------------------------------------------------------------
# Market Chart / Context (live candles + system's market read)
# ---------------------------------------------------------------------------

CHART_TIMEFRAMES = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")
CHART_SYMBOLS = (
    "EURUSD",
    "GBPUSD",
    "ETHUSD",
    "BTCUSD",
    "XAUUSD",
)


def _mt5_ensure_connected_bounded(timeout: float = 10.0) -> bool:
    """Bounded attach to the terminal; never block the API thread on a
    full connect() handshake (the terminal may be down or slow)."""
    if mt5_adapter.connected:
        return True
    running = getattr(mt5_adapter, "_terminal_running", None)
    if not (callable(running) and running()):
        try:
            mt5_adapter._last_error = "MT5_LOCKED: terminal64.exe not running"
        except Exception:  # noqa: BLE001
            pass
        return False
    done = {"ok": False}

    def _run() -> None:
        try:
            done["ok"] = bool(mt5_adapter.connect())
        except Exception:  # noqa: BLE001
            done["ok"] = False

    t = _threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout)
    return bool(done["ok"])


def _ensure_mt5_feed() -> None:
    """Register the terminal as the plane's `mt5` feed, if one is available.

    The engine does this too, but the API must also serve a read on a cold
    process (the dashboard asks before any engine is started).
    """
    from core.market_plane import market_plane

    fetcher = getattr(mt5_adapter, "fetch_candles", None)
    if callable(fetcher):
        market_plane.register_feed("mt5", fetcher)


# The chart is a polling consumer, and the engine only pulls its own single
# timeframe. When the operator watches a symbol/timeframe nothing else pulls,
# the chart's own poll must be what keeps that window moving. The refresh is
# bounded by a worker thread + hard timeout and throttled by the plane's
# min_pull_interval, so it costs at most one terminal round-trip per throttle
# window -- never one per tick, and never a blocked API thread.
_CHART_REFRESH_MAX_AGE = 4.0


def _plane_candles_bounded(symbol: str, timeframe: str, bars: int,
                            timeout: float = 10.0) -> Tuple[List, Dict]:
    """Chart candles from the canonical plane, refreshing the shown series.

    The plane is the one read path (28.6), so the chart shows exactly the bars
    the decision pipeline saw, tagged with their real source. The chart also
    *drives* a guarded refresh so a symbol/timeframe the engine does not itself
    pull still tracks live. The pull runs on a worker with a hard timeout and
    is throttled by the plane's own min_pull_interval, so a slow or dead
    terminal falls back to the cached window instead of blocking the API thread.
    """
    from core.market_plane import market_plane

    _mt5_ensure_connected_bounded(timeout)
    _ensure_mt5_feed()
    result: Dict[str, Any] = {}

    def _run() -> None:
        result["read"] = market_plane.read(
            symbol, timeframe, bars,
            max_age_seconds=_CHART_REFRESH_MAX_AGE)

    t = _threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout)
    read = result.get("read") or market_plane.read(
        symbol, timeframe, bars, allow_pull=False)
    return read.candles, read.provenance


@app.get("/chart/timeframes")
def chart_timeframes() -> Dict:
    return {"symbols": list(CHART_SYMBOLS), "timeframes": list(CHART_TIMEFRAMES)}


def _mirror_chart_candles(symbol: str, timeframe: str, bars: int):
    """Device-mirrored venue bars for the cloud chart (no MT5 there).

    Returns (candles, provenance) or ([], provenance). Provenance names
    the mirror source and freshness; bars never enter the plane.
    """
    from core.contracts import Candle
    from operations.mirror import timeframe_seconds
    from persistence.db import make_live_session, persistence_enabled
    from persistence.repositories import MirrorRepository

    missing = {"source": "device_mirror", "freshness": "missing",
               "detail": "no venue candles published yet"}
    if not persistence_enabled():
        return [], missing
    session = make_live_session()
    try:
        entry = MirrorRepository(session).get_latest_venue_candles(
            symbol, timeframe, venue="mt5")
    finally:
        session.close()
    if entry is None:
        return [], missing
    raw = (entry.get("payload") or {}).get("bars") or []
    candles = []
    for bar in raw[-bars:]:
        try:
            candles.append(Candle(
                symbol=symbol, timeframe=timeframe,
                time=float(bar["time"]), open=float(bar["open"]),
                high=float(bar["high"]), low=float(bar["low"]),
                close=float(bar["close"]),
                volume=float(bar.get("volume") or 0.0),
                tick_volume=float(bar.get("tick_volume") or 0.0)))
        except (KeyError, TypeError, ValueError):
            continue
    if not candles:
        return [], missing
    age = max(0.0, time.time() - float(entry["received_at"]))
    freshness = "fresh" if age <= 2 * timeframe_seconds(timeframe) else "stale"
    return candles, {
        "source": "device_mirror", "freshness": freshness,
        "received_at": entry["received_at"], "age_seconds": round(age, 1),
        "detail": "device-mirrored MT5 venue bars (cloud has no terminal)",
    }


def _chart_candles(symbol: str, timeframe: str, bars: int):
    """Chart candles: MT5 venue bars primary, TwelveData fallback.

    Selection order, each step named in provenance: (1) fresh
    device-mirrored MT5 venue bars -- the broker's own candles, so
    the chart reads the execution venue; (2) the canonical plane
    (MT5 on the device, TwelveData on the cloud) with the mirror's
    missing/stale state as the named fallback reason; (3) a stale
    mirror window as last resort, labelled stale, never as live.
    Provenance gains ``primary_source``, ``fallback_reason``,
    ``last_bar_time``, ``last_close`` and bar ``age_seconds`` so the
    UI can state source and price freshness without guessing.
    """
    mirror_candles, mirror_prov = _mirror_chart_candles(
        symbol, timeframe, bars)
    if mirror_candles and mirror_prov.get("freshness") == "fresh":
        candles, provenance = mirror_candles, dict(mirror_prov)
        provenance["primary_source"] = "mt5_venue"
        provenance["fallback_reason"] = None
    else:
        candles, provenance = _plane_candles_bounded(
            symbol, timeframe, bars)
        provenance = dict(provenance)
        if candles:
            source = str(provenance.get("source") or "")
            provenance["primary_source"] = (
                "mt5_venue" if "mt5" in source else source or "plane")
            provenance["fallback_reason"] = (
                None if "mt5" in source else
                "mt5_mirror_" + str(mirror_prov.get("freshness")
                                     or "missing"))
        elif mirror_candles:
            candles, provenance = mirror_candles, dict(mirror_prov)
            provenance["primary_source"] = "mt5_venue"
            provenance["fallback_reason"] = "plane_empty_stale_mirror"
        else:
            provenance["primary_source"] = None
            provenance["fallback_reason"] = "no_candles_any_source"
    if candles:
        last = candles[-1]
        provenance["last_bar_time"] = float(last.time)
        provenance["last_close"] = round(float(last.close), 5)
        provenance["bar_age_seconds"] = round(
            max(0.0, time.time() - float(last.time)), 1)
    return candles, provenance


def _chart_live_price(candles, provenance) -> Optional[Dict]:
    """Last displayed price with its age and source (not a tick)."""
    if not candles:
        return None
    last = candles[-1]
    return {
        "price": round(float(last.close), 5),
        "bar_time": float(last.time),
        "age_seconds": round(max(0.0, time.time() - float(last.time)), 1),
        "source": provenance.get("primary_source")
        or provenance.get("source"),
        "freshness": provenance.get("freshness"),
        "is_tick": False,
        "label": "last_close",
    }


def _mtf_chart_patterns(symbol: str, timeframe: str, candles,
                        higher_candles=(), higher_prov=None) -> Dict:
    """Current + higher-timeframe projected pattern overlays."""
    from intelligence.chart_patterns import build_mtf_chart_patterns

    return build_mtf_chart_patterns(
        list(candles), timeframe, list(higher_candles), higher_prov)


@app.get("/chart/context")
def chart_context(symbol: str = "XAUUSD", timeframe: str = "M5",
                  bars: int = 300) -> Dict:
    """Live candles + the system's market read for the Chart page."""
    from datetime import datetime as _dt
    from core.market_plane import canonical_symbol
    from intelligence.market_reader import build_market_context

    symbol = canonical_symbol(symbol)
    if symbol not in CHART_SYMBOLS:
        raise HTTPException(status_code=400, detail="unsupported symbol")
    timeframe = timeframe if timeframe in CHART_TIMEFRAMES else "M5"
    bars = max(50, min(int(bars), 5000))

    # MT5 venue bars primary; TwelveData (cloud plane) named fallback.
    candles, provenance = _chart_candles(symbol, timeframe, bars)
    if not candles:
        return {"ok": False, "error": "no_candles",
                "mt5_status": mt5_adapter.status(), "candles": [],
                "context": None, "provenance": provenance,
                "live_price": None, "patterns": None,
                "cex_status": _cex_status_compact()}
    # The parent timeframe is fetched once and shared: its patterns
    # project as zones and its liquidity/SMC-ICT landmarks interact
    # with this timeframe's in the hierarchy read.
    from intelligence.chart_patterns import higher_timeframe
    parent = higher_timeframe(timeframe)
    higher_candles, higher_prov = ([], None)
    if parent:
        higher_candles, higher_prov = _chart_candles(symbol, parent, 300)
    ctx = build_market_context(
        list(candles), symbol, timeframe,
        higher_candles=list(higher_candles), higher_timeframe=parent)
    return {
        "ok": True,
        "symbol": symbol,
        "timeframe": timeframe,
        "bars": len(candles),
        "candles": [
            {"time": c.time,
             "date": _dt.fromtimestamp(c.time).isoformat(),
             "open": round(c.open, 5), "high": round(c.high, 5),
             "low": round(c.low, 5), "close": round(c.close, 5),
             "tick_volume": int(c.tick_volume)}
            for c in candles
        ],
        "context": ctx.as_dict(),
        # Pattern overlays: current timeframe plus the higher
        # timeframe's patterns projected as zones onto this smaller
        # timeframe, inferred from candles, live_effect none.
        "patterns": _mtf_chart_patterns(
            symbol, timeframe, candles, higher_candles, higher_prov),
        "live_price": _chart_live_price(candles, provenance),
        # Where these bars came from: MT5 venue primary, TwelveData
        # fallback named in provenance (28.6 read path unchanged for
        # decisions; this is the chart's display provenance).
        "provenance": provenance,
        "mt5_status": {k: mt5_adapter.status().get(k)
                       for k in ("connected", "attach_mode", "last_error")},
        "cex_status": _cex_status_compact(),
    }


@app.get("/chart/external-evidence")
def chart_external_evidence(
    symbol: str = "XAUUSD",
    limit: int = Query(5, ge=1, le=20),
) -> Dict:
    """Recent source-reported macro and sentiment evidence; no derived signal."""
    from core.market_plane import canonical_symbol
    from research.evidence_plane import EvidencePlaneService

    symbol = canonical_symbol(symbol)
    if symbol not in CHART_SYMBOLS:
        raise HTTPException(status_code=400, detail="unsupported symbol")
    if _acting_actor() is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "an acting principal is required to read evidence"})
    sentiment_markets = {
        "BTCUSD": ["BTC", "BTCUSD"],
        "ETHUSD": ["ETH", "ETHUSD"],
        "XAUUSD": ["XAUUSD", "GOLD"],
    }.get(symbol, [symbol])
    try:
        evidence = EvidencePlaneService()
        macro_events = evidence.list_recent(
            source_kind="macro", limit=limit)
        sentiment_snapshots = evidence.list_recent(
            source_kind="sentiment", markets=sentiment_markets, limit=limit)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "external evidence could not be read",
            "error": str(exc)})
    return {
        "ok": True,
        "symbol": symbol,
        "macro_events": macro_events,
        "sentiment_snapshots": sentiment_snapshots,
        "read_only": True,
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.get("/chart/events")
def chart_events(symbol: str = "XAUUSD", timeframe: str = "M5",
                 bars: int = 300) -> Dict:
    """Structural event timeline for the Chart page (read-only narrative).

    Computed on demand from the exact bars the plane serves, so the timeline is
    reproducible and holds no authority: it explains the movement the chart
    already shows, in order (sweep -> displacement -> FVG -> retrace). The same
    provenance block as `/chart/context` travels with it so the UI can state,
    honestly, which source and how old the window was.
    """
    from core.market_plane import canonical_symbol
    from intelligence.market_timeline import build_timeline

    symbol = canonical_symbol(symbol)
    if symbol not in CHART_SYMBOLS:
        raise HTTPException(status_code=400, detail="unsupported symbol")
    timeframe = timeframe if timeframe in CHART_TIMEFRAMES else "M5"
    bars = max(50, min(int(bars), 5000))

    candles, provenance = _chart_candles(symbol, timeframe, bars)
    if not candles:
        return {"ok": False, "error": "no_candles", "symbol": symbol,
                "timeframe": timeframe, "provenance": provenance,
                "count": 0, "events": []}
    events = build_timeline(list(candles), symbol, timeframe)
    return {
        "ok": True,
        "symbol": symbol,
        "timeframe": timeframe,
        "bars": len(candles),
        "count": len(events),
        "events": events,
        "provenance": provenance,
    }


@app.get("/market/data")
def market_data(symbol: Optional[str] = None, timeframe: Optional[str] = None,
                limit: int = 300, refresh: bool = False) -> Dict:
    """Canonical market read: bars + quote + provenance for any feed.

    The 28.6 read path. `refresh` forces a pull from the owning feed (an
    explicit operator action, bypassing the shared-read throttle); without it
    this is a pure cache read that never blocks on a terminal.
    """
    from core.market_plane import market_plane

    limit = max(1, min(int(limit), 2000))
    snap = market_plane.snapshot()
    if not symbol:
        return {"ok": True, "feeds": snap["feeds"], "symbols": snap["symbols"],
                "summary": snap["summary"]}
    _ensure_mt5_feed()
    if refresh:
        # An explicit operator action: force a pull from the owning feed now,
        # bypassing the shared-read throttle.
        market_plane.refresh(symbol, timeframe or "M15", limit)
    read = market_plane.read(symbol, timeframe or "M15", limit)
    return {"ok": True, **read.as_dict()}


@app.get("/market/quote")
def market_quote(symbol: str) -> Dict:
    """Canonical quote read for one symbol, with real age and source."""
    from core.market_plane import market_plane

    read = market_plane.quote_read(symbol)
    return {
        "ok": read.quote is not None,
        "symbol": read.symbol,
        "quote": read.quote.as_dict() if read.quote else None,
        "source": read.quote_source or None,
        "age_seconds": (round(read.quote_age_seconds, 3)
                        if read.quote_age_seconds is not None else None),
        "freshness": read.freshness,
        "derived": read.derived_quote,
    }


@app.get("/market/feeds")
def market_feeds(include_account_scopes: bool = False,
                 account_scope: str = "") -> Dict:
    """Real feed/window/quote truth for the operator surface.

    `include_account_scopes=true` merges every account partition into one
    view; without it the caller sees the shared partition, which is what a
    process without account desks publishes to.
    """
    from core.market_plane import market_plane

    return {"ok": True, **market_plane.snapshot(
        account_scope=account_scope,
        include_account_scopes=include_account_scopes)}


def _cex_status_compact() -> Dict:
    """Compact CEX gateway+engine read for dashboards (no keys ever exposed).

    Every field is real data read from the live singleton; never fabricated.
    """
    from execution.cex.gateway import cex_gateway
    from operations.cex_engine import cex_live_engine
    st = cex_gateway.status()
    eng = cex_live_engine.status()
    return {
        "venue": st.get("venue"),
        "mode": st.get("mode"),
        "live_armed": bool(st.get("live_armed")),
        "locked": bool(st.get("locked")),
        "gate_live_allowed": bool(st.get("gate_live_allowed")),
        "last_error": st.get("last_error"),
        # Real engine truth: whether the watch is running and how many cycles
        # it has completed (operator's single source of "is it alive?").
        "engine_running": bool(eng.get("running")),
        "engine_cycles": int(eng.get("cycles") or 0),
        "engine_venue_locked": bool(eng.get("venue_locked")),
        "engine_last_errors": list(eng.get("errors") or [])[-3:],
    }


@app.get("/chart/strategies")
def chart_strategies(symbol: str = "XAUUSD") -> List[Dict]:
    """Registry strategies for a symbol + demonstrated regime evidence."""
    symbol = symbol.upper()
    out = []
    for e in lab_strategies():
        if e.get("asset", "").upper() != symbol:
            continue
        v = e.get("validation") or {}
        by_regime = v.get("regime_concentration") or {}
        out.append({
            "strategy_id": e["strategy_id"],
            "family": e.get("family", ""),
            "stage": e.get("stage", ""),
            "trades": v.get("samples", 0),
            "ev": v.get("expected_value", 0.0),
            "passed": bool(v.get("passed")),
            "by_regime": {str(k): float(x) for k, x in by_regime.items()},
            "history": list(e.get("history", [])),
        })
    out.sort(key=lambda s: (s["stage"], -s["trades"]))
    return out


# ---------------------------------------------------------------------------
# Real-time MT5 bridge channel (WebSocket)
# ---------------------------------------------------------------------------


from fastapi import WebSocket, WebSocketDisconnect  # noqa: E402
from operations.ws_bridge import (  # noqa: E402
    CLIENT_MSGS,
    hub,
    token_ok,
)


@app.get("/bridge/status")
def bridge_status() -> Dict:
    """Connected bridge sessions + their last ack/status (read-only)."""
    return hub.status()


@app.get("/bridge/market")
def bridge_market() -> Dict:
    """What the terminal bridge has actually published to the market plane.

    Read-only and honest: the frames the bridge has seen, what the plane
    accepted, and every rejection with its reason.
    """
    from operations.market_bridge import market_bridge

    return {"ok": True, **market_bridge.status()}


async def _ingest_ws_market(websocket: WebSocket, session, frame: Dict) -> None:
    """Validate + ingest one client ``market`` frame into the canonical plane.

    The connection is already token-gated; the frame is additionally
    rate-limited and ingested as `bridge:<session>`, which ranks below `mt5`
    and `cex`, so a terminal proxy can never overwrite a live window. Nothing
    in the payload is defaulted: a frame missing real values is reported back
    as rejected.
    """
    from core.market_plane import market_plane

    if not session.allow_market_frame():
        session.market_rejected += 1
        await websocket.send_json({
            "msg": "error", "error": "market frame rate limit exceeded"})
        return
    hub.touch(session.id)
    payload = frame.get("payload")
    if not isinstance(payload, dict) or not payload:
        session.market_rejected += 1
        await websocket.send_json({
            "msg": "error", "error": "market frame needs an object payload"})
        return
    result = market_plane.ingest_bridge_frame(
        payload, source=f"bridge:{session.id}")
    if result.get("rejected"):
        session.market_rejected += 1
        await websocket.send_json({
            "msg": "error", "error": result["rejected"], "market": result})
        return
    session.market_frames += 1
    await websocket.send_json({"msg": "market_ack", "market": result})


@app.websocket("/bridge/ws")
async def bridge_ws(websocket: WebSocket) -> None:
    """Terminal-proxy channel: real-time signals down, acks/status up."""
    if not token_ok(websocket.query_params.get("token", "")):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await websocket.accept()
    session = hub.register(loop=asyncio.get_running_loop())

    async def _sender() -> None:
        while not session.closed:
            frame = await session.queue.get()
            if frame is None:
                break
            await websocket.send_json(frame)

    sender_task = asyncio.create_task(_sender())
    try:
        await websocket.send_json({"msg": "hello", "session_id": session.id})
        while True:
            raw = await websocket.receive_text()
            try:
                frame = json.loads(raw)
            except ValueError:
                await websocket.send_json(
                    {"msg": "error", "error": "malformed frame"})
                await websocket.close(code=status.WS_1003_UNSUPPORTED_DATA)
                break
            if not isinstance(frame, dict):
                await websocket.send_json(
                    {"msg": "error", "error": "frame must be an object"})
                continue

            msg = frame.get("msg", "")
            if msg == "ping":
                await websocket.send_json({"msg": "pong"})
            elif msg == "hello":
                hub.set_role(session.id, str(frame.get("role", "terminal")))
                hub.touch(session.id)
            elif msg == "market":
                await _ingest_ws_market(websocket, session, frame)
            elif msg in CLIENT_MSGS and msg != "hello":
                hub.touch(session.id)
                hub.record(session.id, msg, frame)
            elif msg == "signal":
                log.warning(
                    f"bridge session {session.id}: attempted to send a signal "
                    "upstream (single authority is the server); rejected")
                await websocket.send_json({
                    "msg": "error",
                    "error": "servers are the single signal authority",
                })
            else:
                await websocket.send_json(
                    {"msg": "error", "error": "unknown msg"})
    except WebSocketDisconnect:
        pass
    finally:
        session.closed = True
        if sender_task:
            sender_task.cancel()
        hub.unregister(session.id)


# ---------------------------------------------------------------------------
# Challenge Account Management & Dynamic Policy Layer (34.1-34.14)
#
# Read + register only. These routes inspect the account the MT5 sync loop is
# already maintaining and report what the policy layer thinks of it. They place
# no order, and `34.15`'s execution ladder is deliberately not wired here: the
# 34.23 golden rule is that governance authorizes execution, and a challenge
# route that could execute would be the shortcut around it that 34.23 names.
# ---------------------------------------------------------------------------


def _challenge_account_id() -> str:
    """The account being graded, identified by the broker login.

    Kept as a route-level name because the account is a fact about the read, not
    about who is asking; the resolution itself lives in `challenge.live` because
    the risk governor has to reach the same account without going through here.
    """
    from challenge.live import connected_account_id

    return connected_account_id()


def _challenge_snapshot(*, observe: bool, proposed_risk: float = 0.0,
                        symbol: Optional[str] = None) -> Dict:
    """Read the live account and grade it against the registered policy.

    `observe` folds the reading into the account's baseline (advancing its
    low-water marks); without it the reading is scored against the baseline as
    it stands. Only the polling route observes, so a caller poking at the
    dashboard cannot move the reference points a decision is measured from.

    The reading, the account identity and the policy lookup all come from
    `challenge.live`, which the Risk Governor uses too. Two implementations of
    "which account, which policy" would eventually disagree, and the disagreement
    would show up as a dashboard reporting headroom the governor never applied.
    """
    from challenge.live import verdict

    return verdict(symbol=symbol, proposed_risk=proposed_risk, observe=observe)


def _guard_challenge() -> Dict:
    """`challenge_management` is REQUIRED on every mutating challenge route (34.15).

    `_guard(CAN_MANAGE_RISK)` is not a substitute. That entitlement answers "may
    this operator change risk policy"; `challenge_management` answers "is anyone
    paying for the challenge service at all". Since 2026-12-01 (unified model)
    the institutional plan includes challenge management for every user on it,
    so an institutional operator has both by plan; a non-institutional operator
    has the second only through a $9.99 product record. §34.15 makes the
    second question the one that governs execution.

    Reads stay ungated, and deliberately: a panel that cannot show WHY an account
    is unprotected is how an operator finds out about it from a halted trade.

    Bootstrap (`bootstrap: True`) passes, matching `_guard()`'s documented
    reasoning: with no principal configured there is nobody to charge and no
    service running yet, and refusing here would make a fresh install unable to
    register a policy or seed a baseline at all. The live path does NOT get that
    allowance — see `challenge.entitlement` — because the governor's question is
    whether an account that has declared itself a challenge account is paid for,
    and silence there is a halt.
    """
    from challenge.entitlement import challenge_gate

    gate = challenge_gate()
    if gate.get("active") or gate.get("bootstrap"):
        return gate
    gate_detail = (f"challenge_management entitlement required "
                   f"({gate.get('reason')}): {gate.get('detail')}")
    try:
        identity.record_audit(
            _acting_actor() or "api", "entitlement.denied", "ChallengePolicy",
            _challenge_account_id(),
            {"entitlement": "challenge_management",
             "reason": gate.get("reason"), "detail": gate.get("detail")})
    except Exception:  # noqa: BLE001
        pass
    raise HTTPException(status_code=403, detail=gate_detail)


def _challenge_program() -> str:
    """The program name, from configuration.

    Env-driven rather than inferred from the account: a broker reports a server
    and a currency, never which evaluation the trader signed up for. Guessing it
    from the balance would be the same class of assumption 34.6 forbids, and it
    would pick a policy for an account the operator never described.
    """
    from challenge.live import configured_program

    return configured_program()


@app.get("/challenge/operator-defaults")
def challenge_operator_defaults_status(account_type: str = "") -> Dict:
    """Read mutable operator-authored MT5 defaults.

    This payload is not provider terms and never grants live authority.
    Official ChallengePolicy records remain the separate, stricter authority.
    Manual choices can be managed per account type so the governed path can
    apply consistent operator defaults without treating them as provider facts.
    """
    from challenge.operator_defaults import operator_mt5_defaults

    try:
        values = operator_mt5_defaults.get(account_type or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        **values,
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.post("/challenge/operator-defaults")
def challenge_operator_defaults_update(payload: Dict) -> Dict:
    """Update mutable operator-authored MT5 defaults."""
    _guard(Entitlement.CAN_MANAGE_RISK)
    payload = payload or {}
    unknown = set(payload) - {
        "account_type",
        "profit_target",
        "daily_loss_limit",
        "minimum_trading_days",
        "max_leverage",
        "drawdown_type",
        "allowed_instruments",
        "overnight",
        "weekend",
        "source",
    }
    if unknown:
        raise HTTPException(status_code=400, detail={
            "code": "unknown_operator_default_fields",
            "fields": sorted(unknown),
        })
    try:
        from challenge.operator_defaults import operator_mt5_defaults
        values = operator_mt5_defaults.update(
            payload, account_type=payload.get("account_type"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    identity.record_audit(
        _acting_actor() or "api",
        "challenge.operator_defaults.update",
        "ChallengePolicy",
        f"mt5-defaults:{values.get('account_type', 'default')}",
        {"fields": sorted(payload), "account_type": values.get("account_type")},
    )
    return {
        "ok": True,
        **values,
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }


@app.get("/challenge/status")
def challenge_status() -> Dict:
    """The 34.22 view of the connected account: headroom, state, permission.

    Read-only and ungraded by default: it observes the account (so the
    low-water marks advance) but proposes no trade, so this reports where the
    account stands rather than approving anything.

    Also reports the commercial side (34.2), because an operator looking at this
    panel is asking two questions at once — is my account inside its rules, and
    am I paying for the thing that watches them. The second one is answered here
    rather than inferred from whether the panel works.
    """
    _guard_connected_account_owner()
    from challenge.entitlement import status as commercial_status

    return {"ok": True, "observed": True,
            "commercial": commercial_status(),
            **_challenge_snapshot(observe=True)}


@app.get("/challenge/headroom")
def challenge_headroom(proposed_risk: float = 0.0,
                       symbol: str = "") -> Dict:
    """Headroom, optionally against a proposed trade's risk.

    `proposed_risk` is a question, not an instruction: it asks whether a trade
    of that size would fit in the remaining headroom. Nothing here executes.
    """
    _guard_connected_account_owner()
    if proposed_risk and proposed_risk < 0:
        raise HTTPException(status_code=400,
                            detail="proposed_risk must not be negative")
    return {"ok": True, **_challenge_snapshot(
        observe=False,
        proposed_risk=float(proposed_risk or 0.0),
        symbol=(symbol or None))}


def _visible_program_bindings(bindings) -> List[Dict]:
    """Bindings for accounts the acting principal owns (Phase 4 isolation).

    Bindings are keyed by (account_login, server), not by account id, so the
    registry maps each binding to its account row first. A binding with no
    registry account is dropped (fail-closed): it names a login nobody owns
    on this deployment. The deployment principal sees all bindings, as with
    the audit trail -- it is the operator's view.
    """
    principal = owner_scope() or identity.principal_user_id()
    if principal is None or principal == identity.principal_user_id():
        return [dict(b) for b in (bindings or [])]
    try:
        from persistence.repositories_accounts import AccountRegistryRepository

        owned_logins = {
            (str(r.get("venue_login") or "").strip(),
             str(r.get("venue_server") or "").strip().casefold())
            for r in AccountRegistryRepository().list_all()
            if str(r.get("owner_user_id") or "") == principal}
    except Exception:  # noqa: BLE001 - an unreadable registry denies, not leaks
        owned_logins = set()
    return [dict(b) for b in (bindings or [])
            if (str(b.get("account_login") or "").strip(),
                str(b.get("server") or "").strip().casefold()) in owned_logins]


@app.get("/challenge/programs")
def challenge_programs(provider: str = "") -> Dict:
    """The provider's programme catalogue, and which one governs this account.

    A broker runs several tournaments at once and none of them name themselves on
    the terminal, so "what does this provider offer, and what is this account in?"
    is a question with no other home. The decision is returned with the sentence
    that produced it, because an account reading as unmanaged is the same silence
    whether the cause is an unbound login or a misconfigured provider.
    """
    _guard_connected_account_owner()
    from challenge.service import challenge_service as svc

    provider_name = str(provider or "").strip()
    decision = None
    try:
        from challenge.live import configured_provider, live_program_decision
        provider_name = provider_name or configured_provider()
        decision = live_program_decision()
    except Exception:  # noqa: BLE001
        pass
    return {
        "ok": True,
        "provider": provider_name,
        "catalog": svc.provider_catalog(provider_name) if provider_name else [],
        "bindings": _visible_program_bindings(svc.program_bindings()),
        "connected": decision.as_dict() if decision is not None else None,
        "window": challenge_window(),
    }


def _guard_connected_account_owner() -> None:
    """Refuse the singleton challenge reads to a tenant that does not own
    the connected account (Phase 4 tenant isolation).

    /challenge/status, /headroom, /programs and /window answer about THE
    connected account -- the process singleton, not the caller's account --
    and /status with observe=True ADVANCES that account's baseline marks, so
    an unguarded read is also a cross-tenant write to the operator's
    reference points. When no terminal is attached ("unconnected", e.g. the
    cloud backend) the payload carries no tenant data, so the read is
    allowed. A connected login with no registry row, or with several rows
    that disagree about the owner, is refused rather than guessed.
    """
    from challenge.live import connected_account_id

    login = str(connected_account_id() or "").strip()
    if not login or login == "unconnected":
        return
    from persistence.repositories_accounts import AccountRegistryRepository

    matches = [r for r in AccountRegistryRepository().list_all()
               if str(r.get("venue_login") or "").strip() == login]
    if not matches:
        raise HTTPException(status_code=404, detail="unknown account")
    if len(matches) == 1:
        _account_risk_policy_access(str(matches[0].get("account_id") or ""))
        return
    raise HTTPException(
        status_code=403,
        detail="connected account ownership could not be established: "
               "its login is registered on more than one account")


def _owned_mt5_challenge_account(account_id: str) -> tuple[str, Dict, Dict]:
    principal, access = _account_risk_policy_access(account_id)
    from persistence.repositories_accounts import AccountRegistryRepository

    account = AccountRegistryRepository().get(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="unknown account")
    if str(account.get("venue") or "").lower() != "mt5":
        raise HTTPException(status_code=409, detail={
            "code": "challenge_requires_mt5",
            "message": "challenge programs are registered to MT5 accounts",
        })
    return principal, access, account


@app.get("/accounts/{account_id}/challenge")
def account_challenge_state(account_id: str) -> Dict:
    """Read challenge terms and provenance for an account owned by the caller."""
    from challenge.service import challenge_service as svc
    from persistence.repositories_accounts import AccountRegistryRepository

    _, access, account = _owned_mt5_challenge_account(account_id)
    login = str(account.get("venue_login") or "").strip()
    server = str(account.get("venue_server") or "").strip()
    matching = [
        row for row in svc.program_bindings()
        if str(row.get("account_login") or "").strip() == login
        and str(row.get("server") or "").strip().casefold() == server.casefold()
    ]
    duplicate_login = any(
        str(row.get("account_id") or "") != account_id
        and str(row.get("venue") or "").lower() == "mt5"
        and str(row.get("venue_login") or "").strip() == login
        for row in AccountRegistryRepository().list_all()
    )
    baseline = svc.baseline_status(login)
    policy = None
    binding = matching[0] if len(matching) == 1 else None
    if binding:
        provider = str(binding.get("provider") or "").strip()
        program = str(binding.get("program") or "").strip()
        if provider and program:
            policy = svc.resolve_provider_policy(
                provider,
                program,
                server=server,
            )

    blockers: List[Dict[str, Any]] = []
    if binding is None:
        blockers.append({
            "code": "challenge_binding_missing",
            "status": "blocked",
            "detail": "no exact or broker-neutral challenge binding is in force",
        })
    if policy is None:
        blockers.append({
            "code": "challenge_policy_missing",
            "status": "blocked",
            "detail": "no in-force policy matches this binding and server",
        })
    if not baseline.get("gradeable"):
        blockers.append({
            "code": "challenge_baseline_not_gradeable",
            "status": "blocked",
            "detail": str(baseline.get("reason") or ""),
            "origin": baseline.get("origin"),
        })

    from accounts.desk import AccountDecisionDeskManager
    desk_manager = AccountDecisionDeskManager()
    eligible = desk_manager.eligible_strategies(account_id)
    if not eligible:
        bindings = (desk_manager.status(account_id).get("bindings")
                    or {})
        bound_rows = bindings.get("bindings") or []
        enabled_count = sum(
            1 for row in bound_rows
            if str(row.get("status") or "").strip().lower() == "enabled"
        )
        paper_count = sum(
            1 for row in bound_rows
            if str(row.get("registry_stage") or "").strip().lower() == "paper"
        )
        blockers.append({
            "code": "production_strategy_missing",
            "status": "blocked",
            "detail": "no enabled account binding matches a paper/production "
                       "strategy variant with a known instrument type",
            "eligible_strategies": [],
            "enabled_binding_count": enabled_count,
            "paper_stage_count": paper_count,
        })

    return {
        "ok": True,
        "account_id": account_id,
        "account_login": login,
        "server": server,
        "binding": binding,
        "binding_conflict": len(matching) > 1,
        "baseline": baseline,
        "baseline_ambiguous": duplicate_login,
        "execution_readiness": {
            "ready": not blockers,
            "status": "BLOCKED" if blockers else "LIVE",
            "blockers": blockers,
            "eligible_strategies": eligible,
            "is_authorisation": False,
        },
        "durability": svc.durability,
        "is_authorisation": False,
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.post("/accounts/{account_id}/challenge-binding")
def account_challenge_bind(account_id: str, payload: Dict) -> Dict:
    """Bind an owned MT5 account to one sourced competition enrollment."""
    from challenge.service import challenge_service as svc

    principal, access, account = _owned_mt5_challenge_account(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    _guard_challenge()
    payload = payload or {}
    allowed = {"provider", "program", "source", "replace", "reason"}
    unknown = set(payload) - allowed
    if unknown:
        raise HTTPException(status_code=400, detail={
            "code": "unknown_challenge_binding_fields",
            "fields": sorted(unknown),
        })
    provider = str(payload.get("provider") or "").strip()
    program = str(payload.get("program") or "").strip()
    source = str(payload.get("source") or "").strip()
    if not provider or not program or not source:
        raise HTTPException(status_code=400, detail={
            "code": "challenge_binding_fields_required",
            "fields": ["provider", "program", "source"],
        })
    if OPERATOR_UNVERIFIED_SOURCE_MARKER.lower() in source.lower():
        # A binding is the per-account claim that decides which policy governs
        # the account. A source that declares itself an operator's own choice
        # cannot carry that authority, any more than it can register a provider
        # rule (see `_reject_operator_unverified_sources`).
        raise HTTPException(status_code=400, detail={
            "code": "operator_unverified_binding_source",
            "message": "an operator's own choice cannot be registered as a "
                       "sourced competition enrollment",
        })
    login = str(account.get("venue_login") or "").strip()
    server = str(account.get("venue_server") or "").strip()
    matching = [
        row for row in svc.program_bindings()
        if str(row.get("account_login") or "").strip() == login
        and str(row.get("server") or "").strip().casefold() == server.casefold()
    ]
    if len(matching) > 1:
        raise HTTPException(status_code=409, detail={
            "code": "challenge_binding_conflict",
            "message": "multiple competition bindings exist for this MT5 account",
        })
    existing = matching[0] if matching else None
    replacing = bool(existing and (
        str(existing.get("provider") or "").strip() != provider
        or str(existing.get("program") or "").strip() != program
        or str(existing.get("source") or "").strip() != source
    ))
    reason = str(payload.get("reason") or "").strip()
    if replacing and (payload.get("replace") is not True or not reason):
        raise HTTPException(status_code=409, detail={
            "code": "challenge_binding_confirmation_required",
            "message": "replacing a competition binding requires replace=true "
                       "and a non-empty reason",
        })
    try:
        result = svc.bind_program(
            login, provider=provider, program=program, server=server,
            source=source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={
            "code": "invalid_challenge_binding", "message": str(exc)}) from exc
    identity.record_audit(
        principal,
        "account.challenge_binding.replace" if replacing
        else "account.challenge_binding.bind",
        "Account", account_id,
        {"previous": existing, "provider": provider, "program": program,
         "source": source, "reason": reason or None},
        account_id=account_id)
    return {
        "ok": True, **result, "account_id": account_id,
        "is_authorisation": False,
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.post("/accounts/{account_id}/challenge-binding/unbind")
def account_challenge_unbind(account_id: str, payload: Dict) -> Dict:
    """Remove an owned account's competition claim with an audit reason."""
    from challenge.service import challenge_service as svc

    principal, access, account = _owned_mt5_challenge_account(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    _guard_challenge()
    payload = payload or {}
    unknown = set(payload) - {"reason"}
    if unknown:
        raise HTTPException(status_code=400, detail={
            "code": "unknown_challenge_unbind_fields", "fields": sorted(unknown)})
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail={
            "code": "challenge_unbind_reason_required"})
    login = str(account.get("venue_login") or "").strip()
    server = str(account.get("venue_server") or "").strip()
    removed = svc.unbind_program(login, server)
    if not removed:
        raise HTTPException(status_code=404, detail={
            "code": "challenge_binding_not_found"})
    identity.record_audit(
        principal, "account.challenge_binding.unbind", "Account", account_id,
        {"reason": reason}, account_id=account_id)
    return {
        "ok": True, "account_id": account_id, "unbound": True,
        "is_authorisation": False,
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.post("/accounts/{account_id}/challenge-baseline")
def account_challenge_baseline(account_id: str, payload: Dict) -> Dict:
    """Declare one account's opening balance without permitting a login clash."""
    from challenge.service import challenge_service as svc
    from persistence.repositories_accounts import AccountRegistryRepository

    principal, access, account = _owned_mt5_challenge_account(account_id)
    _guard(Entitlement.CAN_MANAGE_RISK, owner_user_id=principal)
    _guard_challenge()
    payload = payload or {}
    allowed = {"start_equity", "source", "verified", "replace_existing", "reason"}
    unknown = set(payload) - allowed
    if unknown:
        raise HTTPException(status_code=400, detail={
            "code": "unknown_challenge_baseline_fields",
            "fields": sorted(unknown),
        })
    login = str(account.get("venue_login") or "").strip()
    ambiguous = any(
        str(row.get("account_id") or "") != account_id
        and str(row.get("venue") or "").lower() == "mt5"
        and str(row.get("venue_login") or "").strip() == login
        for row in AccountRegistryRepository().list_all()
    )
    if ambiguous:
        raise HTTPException(status_code=409, detail={
            "code": "challenge_baseline_login_ambiguous",
            "message": "the baseline store is keyed by MT5 login; this login "
                       "is registered on more than one server",
        })
    amount = payload.get("start_equity")
    source = str(payload.get("source") or "").strip()
    verified = payload.get("verified", False)
    if isinstance(amount, bool) or (
            amount is not None and not isinstance(amount, (int, float))):
        raise HTTPException(status_code=400, detail={
            "code": "invalid_challenge_baseline",
            "message": "start_equity must be a positive number",
        })
    if amount is None or not source or not isinstance(verified, bool):
        raise HTTPException(status_code=400, detail={
            "code": "challenge_baseline_fields_required",
            "message": "start_equity, source, and a boolean verified value are required",
        })
    before = svc.baseline_status(login)
    replacing = before.get("origin") == "declared"
    reason = str(payload.get("reason") or "").strip()
    if replacing and (payload.get("replace_existing") is not True or not reason):
        raise HTTPException(status_code=409, detail={
            "code": "challenge_baseline_confirmation_required",
            "message": "replacing a declared baseline requires "
                       "replace_existing=true and a non-empty reason",
        })
    try:
        result = svc.declare_baseline(
            login, float(amount), source=source, verified=verified)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail={
            "code": "invalid_challenge_baseline", "message": str(exc)}) from exc
    identity.record_audit(
        principal,
        "account.challenge_baseline.replace" if replacing
        else "account.challenge_baseline.declare",
        "Account", account_id,
        {"start_equity": result["start_equity"], "source": source,
         "verified": verified, "reason": reason or None},
        account_id=account_id)
    return {
        "ok": True, **result, "account_id": account_id,
        "is_authorisation": False,
        "isolation": {
            "caller_authenticated": access["caller_authenticated"],
            "ownership_verified": access["ownership_verified"],
        },
    }


@app.get("/challenge/window")
def challenge_window() -> Dict:
    """Whether a tournament governs the connected account, and whether it is open.

    Four questions that used to be one boolean and are indistinguishable in it:
    is this a tournament account, are its terms registered, is the window open,
    and may a new position be opened. The last one is the only one the decision
    path acts on, and the first three are the only way an operator can tell a
    finished tournament from a misconfigured one.

    The clock is part of the answer rather than an assumption behind it. A window
    is stated in the broker's time, so an unregistered offset is reported as
    `clock_known: false` and entries are refused -- not treated as open because
    the host's wall clock happened to agree.
    """
    _guard_connected_account_owner()
    from challenge.live import tournament_status

    return {"ok": True, **tournament_status().as_dict()}


@app.post("/challenge/programs/bind")
def challenge_program_bind(payload: Dict) -> Dict:
    """Closed (step 4): no independent program-binding write path.

    A competition binding is written by the unified MT5 entry at
    linking time, or governed afterwards in Competition Management
    through POST /accounts/{account_id}/challenge-binding (sourced,
    replace-with-reason, audited). This duplicate route, which bound
    a programme outside both, refuses with a named 410.
    """
    raise HTTPException(status_code=410, detail={
        "code": "challenge_program_bind_closed",
        "message": "independent program binding is closed; the unified "
                   "MT5 entry binds at linking, and Competition "
                   "Management governs the binding afterwards",
        "unified_entry": "POST /accounts/mt5/register",
        "governance_route": "POST /accounts/{account_id}/challenge-binding",
    })


@app.get("/challenge/policies")
def challenge_policies(provider: str = "", program: str = "",
                       detail: str = "") -> Dict:
    """Every registered policy version, with what is still unverified.

    The registry ships empty, so this returning nothing is the correct state for
    a deployment that has not been given provider terms yet.

    `detail=1` returns each version whole -- instruments, sources, the measured
    server offset, the provider's own effective dates. The summary is what a
    dashboard draws; the detail is what an auditor has to be able to read, and
    an audit that has to ask a second endpoint to learn which symbols were
    permitted is an audit that can be answered wrongly.
    """
    from challenge.service import challenge_service as svc

    whole = str(detail).strip().lower() in {"1", "true", "yes", "detail"}
    if provider and program:
        versions = svc._registry.versions(provider, program)
        if not whole:
            return {"ok": True, "versions": versions}
        detail_rows = [p.as_dict() for p in svc._registry.all_policies()
                       if p.provider == provider and p.program == program]
        return {"ok": True, "versions": versions, "detail": detail_rows}
    if whole:
        return {"ok": True, **svc.as_dict(),
                "detail": [p.as_dict() for p in svc._registry.all_policies()]}
    return {"ok": True, **svc.as_dict()}


#: The dashboard stamps every field it prefilled from operator defaults with
#: this marker and forces those fields back to `unknown` before POST. A direct
#: API caller must not be able to register the same text as a sourced provider
#: rule: that would make the UI's honesty check a purely cosmetic one.
OPERATOR_UNVERIFIED_SOURCE_MARKER = "[operator:unverified]"


def _reject_operator_unverified_sources(payload: Any, *, field: str = "") -> None:
    """Refuse any provenance that says outright it is an operator's own choice.

    Walks only fields that *claim* provenance (`source` / `*_source`), including
    nested `{value, source}` rule objects, so notes and free text remain free.
    The marker is a protocol literal shared with the dashboard; it carries no
    claim about what a valid provider source must look like, which would be an
    invented rule. It only refuses a source that already declares itself
    unverified.
    """
    if isinstance(payload, dict):
        for key, value in payload.items():
            path = f"{field}.{key}" if field else str(key)
            if (key == "source" or str(key).endswith("_source")) and isinstance(value, str):
                if OPERATOR_UNVERIFIED_SOURCE_MARKER.lower() in value.lower():
                    raise HTTPException(
                        status_code=400,
                        detail=f"'{path}' carries the operator-unverified marker; "
                               "an operator's own choice cannot be registered as a "
                               "sourced provider rule")
            _reject_operator_unverified_sources(value, field=path)
    elif isinstance(payload, (list, tuple)):
        for index, value in enumerate(payload):
            _reject_operator_unverified_sources(value, field=f"{field}[{index}]")


@app.post("/challenge/policies")
def challenge_policy_register(payload: Dict) -> Dict:
    """Register one policy version, from terms the operator supplied.

    Every numeric rule arrives as an explicit `{value, source}` pair. A bare
    number is rejected rather than accepted with a blank source, because a rule
    with no document behind it is a guess wearing a decimal point -- and 34.6's
    requirement is that rules come from authoritative documentation.
    """
    from challenge.service import challenge_service as svc
    from challenge.policy import (ChallengePolicy, DrawdownType, InstrumentPolicy,
                                 NewsPolicy, Restriction, RuleValue)

    _guard(Entitlement.CAN_MANAGE_RISK)
    _guard_challenge()
    _reject_operator_unverified_sources(payload)
    provider = str(payload.get("provider", "") or "").strip()
    program = str(payload.get("program", "") or "").strip()
    version = str(payload.get("policy_version", "") or "").strip()
    raw_account_type = payload.get("account_type")
    account_type = (str(raw_account_type).strip().lower()
                    if raw_account_type not in (None, "") else None)
    if not provider or not program or not version:
        raise HTTPException(
            status_code=400,
            detail="provider, program and policy_version are required; an "
                   "unversioned policy cannot be audited against the account "
                   "that ran it")

    def rule(name: str) -> RuleValue:
        raw = payload.get(name)
        if raw is None:
            return RuleValue.unknown("not supplied")
        if not isinstance(raw, dict):
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' must be an object with 'value' and 'source'; "
                       "a bare number carries no provenance and cannot be "
                       "verified")
        status = str(raw.get("status") or "").strip().lower()
        source = str(raw.get("source", "") or "").strip()
        note = str(raw.get("note", "") or "").strip() or None
        if status == "unknown":
            if "value" in raw:
                raise HTTPException(
                    status_code=400,
                    detail=f"'{name}' cannot contain a value when status is unknown")
            return RuleValue.unknown(note or "not verified")
        if status == "not_applicable":
            if "value" in raw:
                raise HTTPException(
                    status_code=400,
                    detail=f"'{name}' cannot contain a value when not applicable")
            if not source:
                raise HTTPException(
                    status_code=400,
                    detail=f"'{name}' needs a source establishing that the rule "
                           "does not apply")
            return RuleValue.not_applicable(source=source, note=note)
        if status not in {"", "known"}:
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' status must be known, unknown, or not_applicable")
        if "value" not in raw:
            return RuleValue.unknown(note or "no value")
        if not source:
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' needs a 'source' naming the provider document "
                       "the rule came from; 34.6 requires authoritative terms")
        try:
            value = float(raw["value"])
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' value must be a finite number") from exc
        if not math.isfinite(value):
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' value must be a finite number")
        return RuleValue.known(value, source=source,
                               verified_at=raw.get("verified_at"), note=note)

    def measured(name: str) -> Optional[float]:
        """A number about the *venue*, carrying provenance like a term does.

        Clock observations and additional numeric terms carry their source so
        the registry never presents an unsupported number as a verified fact.
        """
        raw = payload.get(name)
        if raw is None:
            return None
        if not isinstance(raw, dict) or "value" not in raw:
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' must be an object with 'value' and 'source'; a "
                       "bare number carries no provenance and cannot be verified")
        source = str(raw.get("source", "") or "").strip()
        if not source:
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' needs a 'source' naming where the number came "
                       "from (the provider document, or the terminal's own clock)")
        try:
            value = float(raw["value"])
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' value must be a finite number") from exc
        if not math.isfinite(value):
            raise HTTPException(
                status_code=400,
                detail=f"'{name}' value must be a finite number")
        return value

    def measured_source(name: str) -> Optional[str]:
        raw = payload.get(name)
        if not isinstance(raw, dict):
                       return None
        return str(raw.get("source", "") or "").strip() or None

    def weekend_schedules() -> Dict[str, Dict[str, Any]]:
        """Per-symbol weekend boundaries, as read from MT5.

        These are observations rather than terms, so the provenance is the
        terminal that reported them -- which is the only source that can
        contradict them later. Each value must carry an observed close, since a
        close window with no close cannot be placed at all and every symbol then
        reads as shut.
        """
        raw = payload.get("symbol_schedules")
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise HTTPException(
                status_code=400,
                detail="'symbol_schedules' must be an object keyed by symbol")
        out: Dict[str, Dict[str, Any]] = {}
        for symbol, entry in raw.items():
            if not isinstance(entry, dict):
                raise HTTPException(
                    status_code=400,
                    detail=f"symbol_schedules[{symbol}] must be an object with "
                           "'observed_close' and 'observed_at'")
            try:
                observed_close = float(entry["observed_close"])
                observed_at = float(entry["observed_at"])
                next_open = entry.get("next_open")
                next_open_val = None if next_open is None else float(next_open)
            except (KeyError, TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"symbol_schedules[{symbol}] needs numeric "
                           f"'observed_close' and 'observed_at': {exc}") from exc
            out[str(symbol).upper()] = {
                "observed_close": observed_close,
                "observed_at": observed_at,
                "next_open": next_open_val,
                "source": str(entry.get("source", "") or "").strip() or None,
            }
        return out

    instruments_raw = payload.get("instruments") or {}
    # Sentinel for "the caller did not pass this field at all", which is
    # different from passing it as null -- one means fall back to the top-level
    # key, the other means an explicit "unknown".
    _UNSET = object()
    news_raw = payload.get("news") or {}

    # Nested wins, flat key second, absent means UNKNOWN. Resolving this here
    # rather than inside `restriction` is what makes the documented fallback
    # real: passing `instruments_raw.get("default")` unconditionally handed it
    # None whenever the nested key was absent, and None is an explicit "unknown",
    # so the top-level `instruments_default` was unreachable.
    if "default" in instruments_raw:
        instrument_default_raw = instruments_raw["default"]
    elif "instruments_default" in payload:
        instrument_default_raw = payload["instruments_default"]
    else:
        instrument_default_raw = _UNSET

    # A weekend multiplier above 1 would raise risk inside the very window that
    # exists to lower it, and it would do so on the days positions are held
    # longest. Refused here rather than clamped: a value that needs clamping is
    # a value the operator did not mean.
    weekend_multiplier = measured("weekend_risk_multiplier")
    if weekend_multiplier is not None and not 0.0 < weekend_multiplier <= 1.0:
        raise HTTPException(
            status_code=400,
            detail=f"'weekend_risk_multiplier' must be in (0, 1]; got "
                   f"{weekend_multiplier}. A value above 1 raises risk during the "
                   "window that lowers it")
    consistency_rule = measured("consistency_rule")
    max_lot = measured("max_lot")
    weekend_lead = measured("weekend_close_lead_minutes")
    if weekend_lead is not None and weekend_lead < 0.0:
        raise HTTPException(
            status_code=400,
            detail=f"'weekend_close_lead_minutes' cannot be negative; got {weekend_lead}")

    def restriction(name: str, default: Restriction,
                     raw: Any = _UNSET) -> Restriction:
        value = payload.get(name) if raw is _UNSET else raw
        if value is None:
            return default
        try:
            if isinstance(value, dict) and "value" in value:
                val = str(value["value"]).strip()
            else:
                val = str(value).strip() if value is not None else ""
            return Restriction(val)
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail=f"invalid field '{name}' must be one of "
                       + ", ".join(r.value for r in Restriction))

    window_offset = measured("window_utc_offset_hours")
    server_offset = measured("server_utc_offset_hours")
    for field_name, offset in (
        ("window_utc_offset_hours", window_offset),
        ("server_utc_offset_hours", server_offset),
    ):
        if offset is not None and abs(offset) > 14:
            raise HTTPException(
                status_code=400,
                detail=f"'{field_name}' must be between -14 and 14 hours")
    effective_from = payload.get("effective_from")
    effective_until = payload.get("effective_until")
    account_size_raw = payload.get("account_size")
    try:
        account_size = float(account_size_raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail="'account_size' must be a positive number with a source") from exc
    if not math.isfinite(account_size) or account_size <= 0:
        raise HTTPException(
            status_code=400,
            detail="'account_size' must be a positive finite number")
    account_size_source = str(payload.get("account_size_source") or "").strip()
    if not account_size_source:
        raise HTTPException(
            status_code=400,
            detail="'account_size_source' is required")
    server_name = str(payload.get("server") or "").strip()
    server_source = str(payload.get("server_source") or "").strip()
    if server_name and not server_source:
        raise HTTPException(
            status_code=400,
            detail="'server_source' is required when the policy is server-scoped")
    effective_window_source = str(
        payload.get("effective_window_source") or "").strip()
    if (effective_from or effective_until) and not effective_window_source:
        raise HTTPException(
            status_code=400,
            detail="'effective_window_source' is required for policy dates")
    has_timed_window = any(
        isinstance(value, str) and "T" in value
        for value in (effective_from, effective_until)
    )
    if has_timed_window and window_offset is None:
        raise HTTPException(
            status_code=400,
            detail="'window_utc_offset_hours' is required for a timed policy "
                   "window; legacy date-only policies retain broker-clock fallback")

    drawdown_raw = payload.get("drawdown_type")
    drawdown_type = None
    drawdown_type_source = str(
        payload.get("drawdown_type_source")
        or (drawdown_raw.get("source") if isinstance(drawdown_raw, dict) else "")
        or "").strip()
    if drawdown_raw is not None:
        if isinstance(drawdown_raw, dict):
            drawdown_raw = drawdown_raw.get("value")
        try:
            drawdown_type = DrawdownType(str(drawdown_raw).strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"invalid field 'drawdown_type': {exc}") from exc
        if not drawdown_type_source:
            raise HTTPException(
                status_code=400,
                detail="'drawdown_type_source' is required")

    instrument_default = restriction(
        "instruments.default", Restriction.UNKNOWN,
        raw=instrument_default_raw)
    instrument_source = str(instruments_raw.get("source") or "").strip()
    if not instrument_source and isinstance(instrument_default_raw, dict):
        # The legacy flat spelling carries its provenance on the value itself
        # (`instruments_default: {value, source}`); demanding a second nested
        # source would make the documented fallback unusable for the policies
        # already registered that way.
        instrument_source = str(
            instrument_default_raw.get("source") or "").strip()
    instrument_lists = (
        instruments_raw.get("denied_symbols") or
        instruments_raw.get("allowed_symbols") or []
    )
    if ((instrument_default != Restriction.UNKNOWN or instrument_lists)
            and not instrument_source):
        raise HTTPException(
            status_code=400,
            detail="'instruments.source' is required for sourced restrictions")
    news_mode = restriction("news_mode", Restriction.UNKNOWN,
                            raw=news_raw.get("mode", _UNSET))
    news_source = str(news_raw.get("source") or "").strip()
    if news_mode != Restriction.UNKNOWN and not news_source:
        raise HTTPException(
            status_code=400,
            detail="'news.source' is required for a known news restriction")
    overnight = restriction("overnight", Restriction.UNKNOWN)
    overnight_source = str(payload.get("overnight_source") or "").strip()
    if overnight != Restriction.UNKNOWN and not overnight_source:
        raise HTTPException(
            status_code=400,
            detail="'overnight_source' is required for a known restriction")
    weekend = restriction("weekend", Restriction.UNKNOWN)
    weekend_source = str(payload.get("weekend_source") or "").strip()
    if weekend != Restriction.UNKNOWN and not weekend_source:
        raise HTTPException(
            status_code=400,
            detail="'weekend_source' is required for a known restriction")

    policy = ChallengePolicy(
        provider=provider, program=program, policy_version=version,
        account_type=account_type,
        account_size=account_size,
        account_size_source=account_size_source,
        server=server_name or None,
        server_source=server_source or None,
        effective_from=effective_from,
        effective_until=effective_until,
        effective_window_source=effective_window_source or None,
        profit_target=rule("profit_target"),
        daily_loss_limit=rule("daily_loss_limit"),
        max_drawdown=rule("max_drawdown"),
        minimum_trading_days=rule("minimum_trading_days"),
        max_leverage=rule("max_leverage"),
        drawdown_type=drawdown_type,
        drawdown_type_source=drawdown_type_source or None,
        consistency_rule=consistency_rule,
        consistency_rule_source=measured_source("consistency_rule"),
        instruments=InstrumentPolicy(
            denied_symbols=list(instruments_raw.get("denied_symbols", []) or []),
            allowed_symbols=list(
                instruments_raw.get("allowed_symbols", []) or []),
            # Read from the nested object first. The three instrument fields
            # belong together, and `default` was read from a top-level
            # `instruments_default` while its two siblings were read from
            # `instruments` -- so a caller who wrote the obvious nested payload
            # got a silently UNKNOWN default and no error. The flat key stays
            # readable for the policies already registered that way.
            default=instrument_default,
            source=instrument_source or None),
        news=NewsPolicy(
            mode=news_mode,
            minutes_before=news_raw.get("minutes_before"),
            minutes_after=news_raw.get("minutes_after"),
            source=news_source or None),
        overnight=overnight,
        overnight_source=overnight_source or None,
        weekend=weekend,
        weekend_source=weekend_source or None,
        max_lot=max_lot,
        max_lot_source=measured_source("max_lot"),
        notes=payload.get("notes"),
        # A stopout with no source cannot be source-confirmed, and the
        # confirmation is what lets the engine treat it as a real limit rather
        # than as an engine-internal floor wearing a broker's number.
        margin_level_stop_out=measured("margin_level_stop_out"),
        margin_level_stop_out_source=(
            str((payload.get("margin_level_stop_out") or {}).get("source", "") or "").strip()
            or None),
        internal_margin_floor=measured("internal_margin_floor"),
        internal_margin_floor_source=(
            str((payload.get("internal_margin_floor") or {}).get("source", "") or "").strip()
            or None),
        server_utc_offset_hours=server_offset,
        server_utc_offset_source=measured_source("server_utc_offset_hours"),
        window_utc_offset_hours=window_offset,
        window_utc_offset_source=measured_source("window_utc_offset_hours"),
        weekend_close_lead_minutes=weekend_lead,
        weekend_close_lead_source=measured_source(
            "weekend_close_lead_minutes"),
        weekend_risk_multiplier=weekend_multiplier,
        weekend_risk_multiplier_source=measured_source(
            "weekend_risk_multiplier"),
        symbol_schedules=weekend_schedules(),
        custom_rules=dict(payload.get("custom_rules") or {}),
    )
    try:
        result = svc.register_policy(policy)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"validation error: {exc}")
    try:
        identity.record_audit(
            _acting_actor() or "api", "challenge.policy.registered", "ChallengePolicy",
            result["key"], {"version": version, "provider": provider,
                            "program": program,
                            "is_fully_specified": result["is_fully_specified"],
                            "is_fully_resolved": result["is_fully_resolved"],
                            "missing_rules": result["missing_rules"]})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **result}


@app.get("/challenge/accounts/{account_id}/baseline")
def challenge_baseline_read(account_id: str) -> Dict:
    """Read one owned MT5 account's baseline: where it came from, and whether it grades.

    Ownership is enforced: a baseline is challenge-account control-plane data, and
    reading another principal's account would leak its provenance and grading state.
    Absence of a baseline remains a normal state (reported as such) once ownership
    is established.
    """
    from challenge.service import challenge_service as svc

    _guard_challenge()
    _, _, account = _owned_mt5_challenge_account(account_id)
    resolved_id = str(account.get("account_id") or account_id)
    login_key = str(account.get("venue_login") or "").strip()
    status = svc.baseline_status(login_key or resolved_id)
    return {"ok": True, "account_id": resolved_id, "baseline": status,
            "durability": svc.durability}


@app.post("/challenge/accounts/{account_id}/baseline")
def challenge_baseline_declare(account_id: str, payload: Dict) -> Dict:
    """Declare an owned MT5 account's opening balance, from the provider's terms.

    Ownership is enforced before any mutation: a caller must not be able to write
    a baseline claim against an account they do not own.
    """
    from challenge.service import challenge_service as svc

    _guard(Entitlement.CAN_MANAGE_RISK)
    _guard_challenge()
    principal, _, account = _owned_mt5_challenge_account(account_id)
    resolved_id = str(account.get("account_id") or account_id)
    login_key = str(account.get("venue_login") or "").strip()
    baseline_key = login_key or resolved_id
    login_key = str(account.get("venue_login") or "").strip()
    baseline_key = login_key or resolved_id

    amount = payload.get("start_equity")
    source = str(payload.get("source", "") or "").strip()
    if amount is None:
        raise HTTPException(
            status_code=400,
            detail="start_equity is required; it must be the balance the "
                   "challenge opened with, taken from the provider's terms")
    if not source:
        raise HTTPException(
            status_code=400,
            detail="source is required; an opening balance with no document "
                   "behind it is the same guess this endpoint exists to prevent")
    verified = bool(payload.get("verified", False))
    try:
        result = svc.declare_baseline(baseline_key, float(amount), source=source,
                                      verified=verified)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not result["gradeable"]:
        return {"ok": True, "graded": False, **result,
                "warning": "recorded as ASSERTED, not verified: the account will "
                           "not be graded until this is re-entered with "
                           "verified=true against a document actually in hand",
                "baseline": svc.baseline_status(baseline_key),
                "account_id": resolved_id}
    try:
        identity.record_audit(
            principal, "challenge.baseline.declared",
            "ChallengeBaseline", resolved_id,
            {"start_equity": result["start_equity"], "source": result["source"],
             "verified": True, "replaced": result["replaced"]},
            account_id=resolved_id)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "graded": True, **result,
            "baseline": svc.baseline_status(baseline_key),
            "account_id": resolved_id}


@app.post("/challenge/accounts/{account_id}/baseline/withdraw")
def challenge_baseline_withdraw(account_id: str, payload: Dict) -> Dict:
    """Take back a declared opening balance for an owned MT5 account, with a reason."""
    from challenge.service import challenge_service as svc

    _guard(Entitlement.CAN_MANAGE_RISK)
    _guard_challenge()
    principal, _, account = _owned_mt5_challenge_account(account_id)
    resolved_id = str(account.get("account_id") or account_id)
    login_key = str(account.get("venue_login") or "").strip()
    baseline_key = login_key or resolved_id

    reason = str(payload.get("reason", "") or "").strip()
    if not reason:
        raise HTTPException(
            status_code=400,
            detail="reason is required; withdrawing a declared baseline is "
                   "itself a governance event and is audited as one")
    try:
        result = svc.withdraw_baseline(baseline_key, reason=reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not result.get("withdrawn"):
        raise HTTPException(status_code=404, detail=result.get("reason"))
    try:
        identity.record_audit(
            principal, "challenge.baseline.withdrawn",
            "ChallengeBaseline", resolved_id,
            {"was_origin": result["was_origin"],
             "was_start_equity": result["was_start_equity"],
             "reason": result["reason"]},
            account_id=resolved_id)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **result, "baseline": svc.baseline_status(baseline_key),
            "account_id": resolved_id}


@app.post("/challenge/accounts/{account_id}/state")
def challenge_transition(account_id: str, payload: Dict) -> Dict:
    """Move one owned MT5 account's state, or refuse with the machine's own reason."""
    from challenge.service import challenge_service as svc
    from challenge.state_machine import ChallengeState

    _guard(Entitlement.CAN_MANAGE_RISK)
    _guard_challenge()
    principal, _, account = _owned_mt5_challenge_account(account_id)
    resolved_id = str(account.get("account_id") or account_id)

    target = str(payload.get("state", "") or "")
    reason = str(payload.get("reason", "") or "")
    try:
        wanted = ChallengeState(target)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="state must be one of "
                   + ", ".join(s.value for s in ChallengeState))
    actor = principal or _acting_actor() or "operator"
    result = svc.transition(resolved_id, wanted, reason=reason, actor=actor)
    if not result.get("applied"):
        raise HTTPException(status_code=409, detail=result.get("reason"))
    try:
        identity.record_audit(
            actor, "challenge.state.changed", "ChallengeAccount",
            resolved_id, {"to": target, "reason": reason},
            account_id=resolved_id)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **result, "account_id": resolved_id}


@app.post("/challenge/accounts/{account_id}/recover")
def challenge_recover(account_id: str, payload: Dict) -> Dict:
    """Resume a halted owned MT5 account -- the only path out of HALTED (34.10).

    Requires `authorized_by` by name. Ownership of the account is enforced in
    addition to risk/challenge entitlement, so recovery cannot target an account
    the caller does not own.
    """
    from challenge.service import challenge_service as svc

    _guard(Entitlement.CAN_MANAGE_RISK)
    _guard_challenge()
    principal, _, account = _owned_mt5_challenge_account(account_id)
    resolved_id = str(account.get("account_id") or account_id)

    reason = str(payload.get("reason", "") or "")
    authorized_by = str(payload.get("authorized_by", "") or "").strip()
    if not authorized_by:
        raise HTTPException(
            status_code=400,
            detail="authorized_by is required and must name a person; an "
                   "unattributed recovery is the silent resume 34.10 forbids")
    result = svc.recover(resolved_id, reason=reason, authorized_by=authorized_by,
                         conditions_met=payload.get("conditions_met"))
    if not result.get("applied"):
        raise HTTPException(status_code=409, detail=result.get("reason"))
    try:
        identity.record_audit(
            authorized_by, "challenge.state.recovered", "ChallengeAccount",
            resolved_id, {"reason": reason,
                          "conditions_met": payload.get("conditions_met") or {}},
            account_id=resolved_id)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **result, "account_id": resolved_id}


# ---------------------------------------------------------------------------
# Execution truth (UX-16, M11.17): intent -> order -> acknowledgement -> fill
# -> position -> close -> real PnL, with latency / slippage / fill ratio /
# rejection / venue / broker / ticket / strategy / decision id -- the Execution
# Truth Plane (spec section 7, line 118). A read-only overlay over the one
# canonical state plus the filled experience ledger; it never fabricates a row
# and every figure derives from a store the server can show for itself.
# ---------------------------------------------------------------------------



# -- Device read proxy (read-only) -------------------------------------------
# The unified dashboard's Execution Center reads per-account device truth
# through these routes. They serve the durable trade tables this backend
# owns (orders / deals / positions / round_trips) for the caller's own
# account only. When persistence is not enabled on this deployment the
# device data is genuinely unreachable here, so the routes answer 503
# instead of inventing rows -- the surface renders that as device
# unreachable, never as zeros.

def _device_account_context(account_id: str) -> Dict:
    _account_risk_policy_access(account_id)
    from persistence.db import persistence_enabled  # noqa: PLC0415

    if not persistence_enabled():
        raise HTTPException(
            status_code=503,
            detail="device trade persistence is not enabled on this deployment")
    login = ""
    venue = ""
    try:
        from persistence.db import make_live_session  # noqa: PLC0415
        from persistence.models_accounts import AccountRecord  # noqa: PLC0415

        session = make_live_session()
        try:
            row = session.get(AccountRecord, account_id)
            if row is not None:
                login = str(row.venue_login or "")
                venue = str(row.venue or "")
        finally:
            session.close()
    except Exception:  # noqa: BLE001
        pass  # identity labels stay empty rather than guessed
    return {
        "ok": True,
        "source": "device-persistence",
        "account_id": account_id,
        "account_login": login,
        "venue": venue,
        "as_of": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def _iso_ts(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        return time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(value)))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _complete_total(values: List[Optional[float]]) -> Optional[float]:
    if not values or any(v is None for v in values):
        return None
    return round(sum(float(v) for v in values), 2)


def _device_round_trip_totals(trips: List[Dict]) -> Dict:
    return {
        "round_trips": len(trips),
        "total_realized_db": _complete_total(
            [t.get("net_pnl") for t in trips]),
        "total_realized_true": _complete_total(
            [t.get("net_pnl") for t in trips]),
        "swap_total": _complete_total([t.get("swap") for t in trips]),
        "fees_total": _complete_total([t.get("fees") for t in trips]),
    }


def _mirror_account_trips(account_id: str, limit: int) -> Optional[Dict]:
    """Sanitized device-mirrored trips for the cloud table, or None.

    Keyed by the opaque hash of the canonical venue identity
    (venue, login, server) resolved from this deployment's account
    record -- never by account_id, whose device and cloud values
    are different opaque uuids for the same account (that mismatch
    rendered the cloud table empty behind a full mirror). Alias
    only in payload; freshness named; display only, the cloud
    never governs from it. An unresolved identity returns None:
    no guessed key, no other account's rows.
    """
    from operations.mirror import account_mirror_key
    from persistence.db import make_live_session, persistence_enabled
    from persistence.models_accounts import AccountRecord
    from persistence.repositories import MirrorRepository

    if not persistence_enabled():
        return None
    session = make_live_session()
    try:
        record = session.get(AccountRecord, account_id)
        if record is None:
            return None
        try:
            account_key = account_mirror_key(
                record.venue, record.venue_login, record.venue_server)
        except ValueError:
            return None
        entry = MirrorRepository(session).get_latest_account_trips(
            account_key)
    finally:
        session.close()
    if entry is None:
        return None
    payload = entry.get("payload") or {}
    # The window is chronological; the table asks for the newest
    # ``limit`` trips, so slice from the end, never the start.
    window = list(payload.get("trips") or [])
    trips = window[-max(1, min(int(limit), 500)):]
    age = max(0.0, time.time() - float(entry["received_at"]))
    return {
        "source": "device-mirror",
        "account_alias": payload.get("account_alias") or "",
        "mirror_state": "fresh" if age <= 900 else "stale",
        "mirror_received_at": entry["received_at"],
        "round_trips": trips,
        "totals": payload.get("totals") or {},
        "abstentions": 0,
    }


@app.get("/device/accounts/{account_id}/round-trips")
def device_account_round_trips(account_id: str, limit: int = 50) -> Dict:
    from persistence.repositories_trades import RoundTripRepository  # noqa: PLC0415

    context = _device_account_context(account_id)
    repo = RoundTripRepository()
    rows = repo.list_round_trips(
        account_id, limit=max(1, min(int(limit), 500)), latest=True)
    if not rows:
        mirrored = _mirror_account_trips(account_id, limit)
        if mirrored is not None:
            return {**context, **mirrored}
    total = repo.count_round_trips(account_id)
    trips = []
    for index, row in enumerate(
            rows, start=max(1, total - len(rows) + 1)):
        net = row.get("net_pnl")
        trips.append({
            "trip_number": index,
            "round_trip_id": row.get("round_trip_id"),
            "symbol": row.get("symbol"),
            "side": row.get("side"),
            "strategy_id": row.get("strategy_id") or None,
            # Per-trade execution attribution (site completion): a trip
            # carrying a strategy was executed by the account engine and
            # managed by the governed desk; a trip without one is named
            # manual_or_unattributed -- never silently claimed as system.
            "executor": ("system_engine" if row.get("strategy_id")
                         else "manual_or_unattributed"),
            "management": ("governed_desk" if row.get("strategy_id")
                           else "manual_or_unattributed"),
            "quantity": row.get("quantity"),
            "entry_price": row.get("entry_price"),
            "exit_price": row.get("exit_price"),
            "gross_pnl": row.get("gross_pnl"),
            "fees": row.get("fees"),
            "swap": row.get("swap"),
            "net_db": net,
            "net_true": net,
            "net_mismatch": False,
            "deals_matched": None,
            "exit_deal_id": None,
            "exit_deal_ref": row.get("exit_deal_id"),
            "opened_at": _iso_ts(row.get("opened_at")),
            "closed_at": _iso_ts(row.get("closed_at")),
            "duration_seconds": row.get("duration_seconds"),
            "outcome": row.get("outcome") or "",
            "status": row.get("status") or "",
        })
    return {
        **context,
        "round_trips": trips,
        "totals": _device_round_trip_totals(rows),
        "abstentions": 0,
    }


@app.get("/device/accounts/{account_id}/orders")
def device_account_orders(account_id: str, limit: int = 50) -> Dict:
    from persistence.repositories_trades import TradeOrderRepository  # noqa: PLC0415

    context = _device_account_context(account_id)
    rows = TradeOrderRepository().list_orders(
        account_id, limit=max(1, min(int(limit), 500)))
    orders = [{
        "order_id": row.get("order_id"),
        "symbol": row.get("symbol"),
        "side": row.get("side"),
        "order_type": row.get("order_type"),
        "status": row.get("status"),
        "requested_qty": row.get("requested_qty"),
        "filled_qty": row.get("filled_qty"),
        "limit_price": row.get("limit_price"),
        "stop_price": row.get("stop_price"),
        "avg_fill_price": row.get("avg_fill_price"),
        "fee_amount": row.get("fee_amount"),
        "strategy_id": row.get("strategy_id") or None,
        "candidate_id": row.get("candidate_id") or None,
        "risk_decision_id": row.get("risk_decision_id") or None,
        "venue_order_ref": row.get("venue_order_ref"),
        "submitted_at": _iso_ts(row.get("submitted_at")),
        "filled_at": _iso_ts(row.get("filled_at")),
        "created_at": _iso_ts(row.get("created_at")),
    } for row in rows]
    return {**context, "orders": orders, "count": len(orders)}


@app.get("/device/accounts/{account_id}/positions")
def device_account_positions(account_id: str) -> Dict:
    from persistence.repositories_trades import TradePositionRepository  # noqa: PLC0415

    context = _device_account_context(account_id)
    rows = TradePositionRepository().list_positions(account_id, limit=500)
    positions = [{
        "position_id": row.get("position_id"),
        "symbol": row.get("symbol"),
        "side": row.get("side"),
        "volume": row.get("volume"),
        "entry_price": row.get("entry_price"),
        "current_price": row.get("current_price"),
        "sl": row.get("sl"),
        "tp": row.get("tp"),
        "status": row.get("status"),
        "strategy_id": row.get("strategy_id") or None,
        "unrealized_pnl": row.get("unrealized_pnl"),
        "realized_pnl": row.get("realized_pnl"),
        "swap": row.get("swap"),
        "opened_at": _iso_ts(row.get("opened_at")),
    } for row in rows]
    open_count = sum(
        1 for p in positions
        if str(p.get("status") or "").lower() == "open")
    return {**context, "positions": positions, "open_count": open_count}


@app.get("/device/accounts/{account_id}/truth")
def device_account_truth(account_id: str) -> Dict:
    from persistence.repositories_trades import (  # noqa: PLC0415
        RoundTripRepository, TradeDealRepository, TradeOrderRepository,
        TradePositionRepository)

    context = _device_account_context(account_id)
    as_of = context["as_of"]
    orders = TradeOrderRepository().list_orders(account_id, limit=5000)
    deals = TradeDealRepository().list_deals(account_id, limit=5000)
    positions = TradePositionRepository().list_positions(
        account_id, limit=5000)
    trips = RoundTripRepository().list_round_trips(account_id, limit=5000)
    by_status: Dict[str, int] = {}
    for order in orders:
        key = str(order.get("status") or "unknown")
        by_status[key] = by_status.get(key, 0) + 1
    exits = [d for d in deals
             if str(d.get("deal_kind") or "") in ("exit", "out_by", "inout")]
    totals = _device_round_trip_totals(trips)

    def link(count: int, source: str, **extra: Any) -> Dict:
        return {"count": count, "source": source, "as_of": as_of, **extra}

    return {
        **context,
        "links": {
            "intention": link(len(orders), "orders"),
            "order": link(len(orders), "orders", by_status=by_status),
            "fill": link(len(deals), "deals"),
            "position": link(
                len(positions), "positions",
                open=sum(1 for p in positions
                         if str(p.get("status") or "").lower() == "open")),
            "close": link(len(exits), "deals:exit"),
            "real_pnl": link(
                len(trips), "round_trips",
                total_realized_db=totals["total_realized_db"],
                total_realized_true=totals["total_realized_true"]),
        },
        "totals": totals,
    }


@app.get("/device/accounts/{account_id}/health")
def device_account_health(account_id: str) -> Dict:
    context = _device_account_context(account_id)
    as_of = context["as_of"]
    worker: Optional[Dict] = None
    try:
        from operations.live_engine import managed_account_row  # noqa: PLC0415

        managed = managed_account_row(account_id)
        if managed is not None:
            worker = {
                "running": None,
                "connected": None,
                "source": "managed-account-registry",
                "as_of": as_of,
                "error": None,
            }
    except Exception:  # noqa: BLE001
        worker = None
    return {
        **context,
        "health": {
            "engine": None,
            "reconciliation": None,
            "worker": worker,
        },
        "note": ("engine and reconciliation liveness are reported by the "
                 "runtime surfaces; this route never invents them"),
    }

@app.get("/device/accounts/{account_id}/scorecards")
def device_account_scorecards(account_id: str, limit: int = 50) -> Dict:
    """Read-only per-execution scorecards for one account (design §2-§3).

    One account only -- totals are never combined. Cards recorded
    under the account id and under its venue login are the same
    account's cards (paper desk vs recommendation register keys),
    merged and declared in ``scorecard_keys``. Alerts are visibility
    only; December-clearance accounts are monitor-only. With the
    flag off the state is named, never rendered as zero cards.
    """
    from persistence.db import make_live_session  # noqa: PLC0415
    from operations.per_execution_learning import (  # noqa: PLC0415
        PerExecutionLearning, pattern_alerts,
        per_execution_enabled_by_env)
    from operations.per_execution_wiring import (  # noqa: PLC0415
        is_december_protected)

    context = _device_account_context(account_id)
    login = str(context.get("account_login") or "")
    keys = [account_id] + ([login] if login and login != account_id
                           else [])
    december = is_december_protected(login or account_id)
    base = {
        **context,
        "scorecard_keys": keys,
        "december_monitor_only": december,
        "authority": "visibility_only",
        "live_effect": "none",
        "note": ("scorecards measure execution; alerts are visibility "
                 "only and governance alone decides"),
    }
    if not per_execution_enabled_by_env():
        return {
            **base,
            "enabled": False,
            "state": "per_execution_learning_disabled",
            "scorecards": [],
            "safety_alerts": [],
            "pattern": {
                "account_id": account_id,
                "trades_in_window": 0,
                "sample_state": "insufficient_sample",
                "alerts": [],
                "alerts_suppressed_by_cap": 0,
                "live_effect": "none",
            },
        }
    session = make_live_session()
    try:
        store = PerExecutionLearning(session)
        merged: Dict[str, Dict] = {}
        for key in keys:
            for card in store.cards_for_account(
                    key, limit=max(1, min(int(limit), 500))):
                merged.setdefault(card["scorecard_id"], card)
    finally:
        session.close()
    cards = sorted(merged.values(),
                   key=lambda c: float(c.get("created_at") or 0),
                   reverse=True)
    safety: List[Dict] = []
    seen = set()
    for card in cards:
        for alert in card.get("alerts") or []:
            marker = (str(alert.get("code") or ""),
                      str(card.get("trade_ref") or ""))
            if marker in seen:
                continue
            seen.add(marker)
            safety.append({
                **alert,
                "trade_ref": card.get("trade_ref"),
                "symbol": card.get("symbol"),
                "created_at": card.get("created_at"),
            })
    chronological = list(reversed(cards))
    # pattern_alerts refuses multi-account input by design; the two
    # keys are one account, so present it under one id.
    pattern_input = [
        {**c, "account_id": account_id} for c in chronological]
    return {
        **base,
        "enabled": True,
        "state": "december_monitor_only" if december else "active",
        "scorecards": cards,
        "safety_alerts": safety,
        "pattern": pattern_alerts(pattern_input),
    }


@app.get("/ops/agentic/shadow")
def agentic_shadow(limit: int = 100) -> Dict:
    """Read-only Agentic AI shadow surface (design adopted 2026-12-16).

    Six teams with written bounded authority, the documented audit
    log, and the owner's waiting queue -- display only. The shadow
    phase observes and records; it trades nothing, governs nothing
    (the cloud never governs), and a decision is the owner's tap
    alone. With the flag off the state is named, never an empty
    team map pretending to be a measurement.
    """
    from operations.agentic_employment import (  # noqa: PLC0415
        employment_snapshot)
    from operations.agentic_team import (  # noqa: PLC0415
        AgenticTeam, agentic_enabled_by_env, team_registry)

    if not agentic_enabled_by_env():
        return {
            "ok": True,
            "enabled": False,
            "state": "agentic_team_disabled",
            "authority": "bounded_written",
            "live_effect": "none",
            "teams": team_registry(),
            "employment": employment_snapshot(),
            "messages": [],
            "waiting_queue": [],
            "note": ("the shadow flag is off on this deployment; "
                     "no message is recorded and no team acts"),
        }
    from persistence.db import make_live_session  # noqa: PLC0415

    session = make_live_session()
    try:
        snapshot = AgenticTeam(session).snapshot(
            limit=max(1, min(int(limit), 500)))
    finally:
        session.close()
    return {"ok": True, **snapshot}


@app.get("/models/okx-10usdt")
def okx_10usdt_unified_model() -> Dict:
    """Unified 10-USDT OKX model, access by each user's plan.

    Mohamed's direction (2026-12-20, corrected): one unified model
    integrated into the site for all OKX users, with access according
    to each user's plan entitlements -- plans are not equal.  The
    caller's plan and effective entitlements scope which model
    features are enabled; locked features are named, never hidden.
    Shadow surface only on every plan: no order, clearance, live
    consent or execution, learning propose-only.  Each user operates
    only their own personal OKX account and sees only their own
    summary, so no shared-data licence gate applies.
    """
    from operations.okx_10usdt_model import (  # noqa: PLC0415
        okx_10usdt_model_snapshot)

    actor = _acting_actor()
    user = identity.get_user(actor) if actor else None
    entitlements = (
        sorted(e.value for e in identity.effective_entitlements(actor))
        if actor and user else [])
    return okx_10usdt_model_snapshot(
        plan=user.plan.value if user else None,
        entitlements=entitlements,
        subscription_status=(
            user.subscription_status.value if user else None))


@app.get("/ops/edge-breadth")
def edge_breadth_operator(limit: int = 100) -> Dict:
    """Read-only edge-breadth operator surface (2026-12-16).

    Persisted simulation proposals, display only: a proposal
    promotes nothing and opens no clearance -- the live-stream
    simulation gate stays mandatory, then governance decides.
    With the flag off the state is named, never zero proposals.
    """
    from operations.edge_breadth import (  # noqa: PLC0415
        edge_breadth_enabled_by_env)
    from operations.operator_surface import (  # noqa: PLC0415
        edge_breadth_snapshot)

    if not edge_breadth_enabled_by_env():
        return edge_breadth_snapshot(None, limit=limit)
    from persistence.db import make_live_session  # noqa: PLC0415

    session = make_live_session()
    try:
        return edge_breadth_snapshot(session, limit=limit)
    finally:
        session.close()


@app.get("/ops/device-identity")
def device_identity_operator(limit: int = 100) -> Dict:
    """Read-only device-identity operator surface (2026-12-16).

    Provisioned owners, the sync queue and the audit log by alias
    only -- never a cloud identity id, email or account login,
    and never a credential, consent or clearance. The cloud
    never governs; with the flag off the state is named.
    """
    from accounts.device_identity_provisioning import (  # noqa: PLC0415
        device_identity_provisioning_enabled_by_env)
    from operations.operator_surface import (  # noqa: PLC0415
        device_identity_snapshot)

    if not device_identity_provisioning_enabled_by_env():
        return device_identity_snapshot(None, limit=limit)
    from persistence.db import make_live_session  # noqa: PLC0415

    session = make_live_session()
    try:
        return device_identity_snapshot(session, limit=limit)
    finally:
        session.close()


@app.get("/ops/governance/board")
def governance_board(limit: int = 100) -> Dict:
    """Governance approval board (adopted 2026-12-18).

    Every proposal awaiting governance -- edge-breadth simulation
    proposals and evidence-triggered generation proposals -- with
    its recorded evidence, mandatory live-stream simulation gate
    state, standing risk frame and decision audit. Read-only here;
    decisions are recorded through the guarded POST below and a
    recorded approval promotes nothing, opens no clearance,
    grants no live consent and executes nothing.
    """
    from operations.governance_board import (  # noqa: PLC0415
        board_snapshot)
    from persistence.db import make_live_session  # noqa: PLC0415

    session = make_live_session()
    try:
        return board_snapshot(session, limit=limit)
    finally:
        session.close()


@app.post("/ops/governance/decisions")
def governance_decision_record(
        payload: Optional[Dict] = None) -> Dict:
    """Record one governance decision (register only).

    Approve / reject / defer with a written reason, guarded by the
    risk-management entitlement. Approval is refused by name
    unless the proposal carries passed live-stream simulation
    gate evidence. The record itself promotes nothing, opens no
    clearance, grants no live consent and executes nothing.
    """
    guard = _guard(Entitlement.CAN_MANAGE_RISK)
    from operations.governance_board import (  # noqa: PLC0415
        GovernanceBoardError, record_decision)
    from persistence.db import make_live_session  # noqa: PLC0415

    body = dict(payload or {})
    actor = guard.get("actor")
    decided_by = ""
    if actor:
        user = identity.get_user(actor)
        decided_by = (
            getattr(user, "display_name", "") or "owner")
    session = make_live_session()
    try:
        try:
            recorded = record_decision(
                session,
                source=str(body.get("source") or ""),
                proposal_id=str(body.get("proposal_id") or ""),
                decision=str(body.get("decision") or ""),
                reason=str(body.get("reason") or ""),
                decided_by=decided_by)
        except GovernanceBoardError as exc:
            raise HTTPException(
                status_code=409, detail=exc.code) from exc
    finally:
        session.close()
    return {"ok": True, "decision": recorded,
            "live_effect": "none"}


@app.get("/ops/execution-telemetry")
def execution_telemetry_operator(limit: int = 100) -> Dict:
    """Read-only execution telemetry operator surface (2026-12-18).

    Spread / slippage / fill / latency measurements from the
    sanitized telemetry store, grouped per account alias and
    never combined across accounts. Measurement only: no record
    changes execution, risk, clearance, consent or strategy
    state. With TRADERAIG_EXECUTION_TELEMETRY off the disabled
    state is named and the store is not read.
    """
    from operations.execution_telemetry_store import (  # noqa: PLC0415
        execution_telemetry_snapshot)
    from operations.execution_telemetry_wiring import (  # noqa: PLC0415
        telemetry_enabled_by_env)

    if not telemetry_enabled_by_env():
        return execution_telemetry_snapshot(None, limit=limit)
    from persistence.db import make_live_session  # noqa: PLC0415

    session = make_live_session()
    try:
        return execution_telemetry_snapshot(session, limit=limit)
    finally:
        session.close()


@app.post("/ops/agentic/shadow/messages")
def agentic_shadow_record(payload: Optional[Dict] = None) -> Dict:
    """Record one documented shadow message/task (audit log only).

    Guarded like other operator writes. Forbidden requested
    actions, self-recorded decisions, missing evidence references,
    multi-account messages, and execution-touching proposals for
    December-protected accounts are refused by name (409 with the
    named code). Nothing recorded here trades or governs.
    """
    _guard(Entitlement.CAN_MANAGE_RISK)
    from operations.agentic_team import (  # noqa: PLC0415
        AgenticError, AgenticTeam)
    from operations.per_execution_wiring import (  # noqa: PLC0415
        is_december_protected)
    from persistence.db import make_live_session  # noqa: PLC0415

    body = dict(payload or {})
    account_id = str(body.get("account_id") or "").strip()
    if account_id and "december_protected" not in body:
        body["december_protected"] = is_december_protected(account_id)
    session = make_live_session()
    try:
        try:
            recorded = AgenticTeam(session).record(body)
        except AgenticError as exc:
            raise HTTPException(
                status_code=409, detail=exc.code) from exc
    finally:
        session.close()
    return {"ok": True, "message": recorded, "live_effect": "none"}


@app.get("/execution/truth")
def execution_truth() -> Dict:
    """Read-only Execution Truth plane (spec section 7 line 118)."""
    from core.contracts import OrderStatus  # noqa: PLC0415

    s = _caller_state()
    orders = [o.as_dict() for o in sorted(
        s.orders.values(), key=lambda o: o.created_at, reverse=True)]
    positions = [p.as_dict() for p in s.open_positions()]
    account = s.account.as_dict()

    counts: Dict[str, int] = {}
    filled, rejected, partial = 0, 0, 0
    total_volume = 0.0
    slippages: List[float] = []
    for o in orders:
        st_raw = o.get("status")
        st = str(getattr(st_raw, "value", None) or st_raw or "")
        counts[st] = counts.get(st, 0) + 1
        total_volume += float(o.get("volume") or 0.0)
        if st == OrderStatus.FILLED.value:
            filled += 1
            slippages.append(float(o.get("slippage") or 0.0))
        elif st == OrderStatus.REJECTED.value:
            rejected += 1
        elif st == OrderStatus.PARTIAL.value:
            partial += 1

    terminal = filled + partial + rejected
    fill_ratio = (filled / terminal) if terminal else 0.0

    venues = sorted({str(o.get("venue") or "") for o in orders}
                    | {str(account.get("broker") or "")})
    venues = [v for v in venues if v]

    open_realized = sum(float(p.get("realized_pnl") or 0.0) for p in positions)
    open_unrealized = sum(
        float(p.get("unrealized_pnl") or 0.0) for p in positions)

    # The Execution Truth learning surface. Two scopes, never conflated:
    #   - `learning`: REAL fills on the connected account -- MT5-source AND
    #     attributed to its login. Paper/CEX fills have no `source` and used to
    #     default into the "live" bucket; ledger rows written while another
    #     account was attached are not evidence about this one. Read from the
    #     complete persisted history, not the recent in-memory window.
    #   - `learning_all_sources`: the wider ledger for audit, labeled with the
    #     window it actually covers. A missing/unreadable ledger is null,
    #     never a zero -- an empty store is visible.
    learning: Optional[Dict[str, Any]] = None
    learning_all: Optional[Dict[str, Any]] = None
    login = str(account.get("login") or "")
    if login == "0":
        login = ""

    def real_block(rows: List[Any]) -> Dict[str, Any]:
        # A close is a deal (`mt5:<ticket>`), not an execution attempt
        # (`exec:<candidate>:<ms>`), which carries pnl 0 at order time.
        deals = [r for r in rows if str(r.record_id).startswith("mt5:")]
        attributed = attributed_to_account(deals, login)
        # An entry deal is a fill, not a closed position: counting it as a
        # close inflates `positions_closed` and files a zero-pnl "trade" the
        # account never closed. Deals written before the entry flag was
        # recorded have no key and are counted as closes -- the older rows
        # are not reclassified by guessing.
        closed = [r for r in attributed
                  if (r.actual_result or {}).get("deal_entry", 1) != 0]
        block = execution_learning(closed, source="mt5")
        block["fill_count"] = len(attributed)
        block["basis"] = (block["basis"]
                          + "; closed deals only (an entry deal is a fill)")
        block["attributed_to_account"] = login or None
        block["unattributed_records"] = len(deals) - len(attributed)
        return block

    try:
        ledger.load_from_db()  # lazy: refill from persistence after a restart
        from learning.learning_split import (  # noqa: PLC0415
            attributed_to_account, execution_learning)

        memory = list(ledger.all())
        learning_all = execution_learning(memory)
        learning_all["window"] = (
            "in-memory ledger window (most recent persisted rows)")
        learning = real_block([
            r for r in memory if (r.actual_result or {}).get("source") == "mt5"])
        try:
            from persistence.db import (  # noqa: PLC0415
                make_live_session, persistence_enabled)
            from persistence.repositories import (  # noqa: PLC0415
                ExperienceRepository)
            if persistence_enabled():
                session = make_live_session()
                try:
                    rows = ExperienceRepository(session).list_by_actual_source("mt5")
                finally:
                    session.close()
                if rows:
                    learning = real_block(rows)
        except Exception:  # noqa: BLE001
            pass  # the memory view stands in; it is labeled as that window
    except Exception:  # noqa: BLE001
        learning = learning_all = None

    lc = learning_all or {}
    lc_count = int(lc.get("count") or 0)
    real = learning or {}
    real_count = int(real.get("count") or 0)
    metrics = {
        "avg_slippage": (round(sum(slippages) / len(slippages), 4)
                         if slippages
                         else (float(real.get("avg_slippage") or 0.0)
                               if real_count else None)),
        "avg_latency_ms": (float(real.get("avg_delay_ms") or 0.0)
                           if real_count else None),
        "fees": (float(real.get("avg_fees") or 0.0) if real_count else None),
        "realized_pnl": (float(real.get("net_pnl") or 0.0)
                         if real_count else None),
        "unrealized_pnl": round(open_unrealized, 4),
        "total_volume": round(total_volume, 4),
    }
    lifecycle = {
        "intents": len(orders),
        "pending": counts.get(OrderStatus.PENDING.value, 0),
        "submitted": counts.get(OrderStatus.SUBMITTED.value, 0),
        "filled": filled,
        "partial": partial,
        "rejected": rejected,
        "cancelled": counts.get(OrderStatus.CANCELLED.value, 0),
        "expired": counts.get(OrderStatus.EXPIRED.value, 0),
        "fill_ratio": round(fill_ratio, 4),
        "rejections": rejected,
        "positions_open": len(positions),
        "positions_closed": (None if not real_count else real_count),
        "positions_closed_all_sources": (None if not lc_count else lc_count),
        "open_realized_pnl": round(open_realized, 4),
    }

    return {
        "generated_at": time.time(),
        "read_only": True,
        "is_authorisation": False,
        "source": "overlay",
        "account": account,
        "orders": orders,
        "positions": positions,
        "venues": venues,
        "lifecycle": lifecycle,
        "metrics": metrics,
        "learning": learning,
        "learning_all_sources": learning_all,
    }


@app.get("/execution/reconciliation")
def execution_reconciliation(limit: int = 50) -> Dict:
    """Read-only reconciliation surface: account plane vs internal intent.

    Reports the divergences the ReconciliationEngine actually recorded when a
    live/paper loop verified canonical positions against the venue (external
    close, volume/entry tampering, positions the venue holds that intent does
    not, and vice versa). It is a ledger read, not a verdict: ``attempted == 0``
    means no reconciliation has run yet -- not that the account is clean. Never
    places an order and is not a trade authority.
    """
    from operations.live_engine import live_engine, paper_engine  # noqa: PLC0415

    engine = None
    if paper_engine.status().get("running"):
        engine = paper_engine
    elif live_engine.status().get("running"):
        engine = live_engine

    if engine is not None:
        reconciler = getattr(engine, "_reconciliation", None)
        summary = (
            reconciler.summary(recent=max(1, limit))
            if reconciler is not None
            else {"attempted": 0, "last_ok": None, "last_at": None,
                  "mismatch_count": 0, "mismatches": []}
        )
    else:
        from core.pipeline import recon_engine  # noqa: PLC0415
        summary = recon_engine.summary(recent=max(1, limit))
    summary.update({
        "source": "overlay",
        "checked": "canonical positions vs venue-reported positions",
        "note": ("" if summary["attempted"] else
                 "no reconciliation pass has run yet -- reads as 'not yet "
                 "checked', not 'clean'"),
    })
    return summary


@app.get("/execution/venue-score")
def execution_venue_score() -> Dict:
    """Read-only venue scorecard (S5 Execution Network).

    An evidence-only, advisory score over the canonical orders' venue
    attribution (fill ratio / slippage / rejection), surface the MT5 rail and
    the configured CEX venue even with no evidence, and never invent a score
    from too little history. It places no order and grants no authority.
    """
    from execution.venue_score import VenueScorecard
    return VenueScorecard().scorecard()


@app.get("/execution/truth-by-venue")
def execution_truth_by_venue() -> Dict:
    """Read-only per-venue execution truth (Phase C Execution Intelligence).

    Measures 27.9/28.12 directly: for every terminal order that actually
    filled, the intended price (`OrderState.price`) is compared against the
    actual fill (`filled_price`), reported as adverse slippage in price units
    and R multiples, broken down by venue. A venue with no measured fills is
    reported `measured: False` with `slippage: null` -- never a zero that
    reads as perfect. The MT5 rail and the configured CEX venue are always
    surfaced. Places no order and grants no authority.
    """
    from execution.execution_truth import ExecutionTruthReport
    return ExecutionTruthReport().report()


# ---------------------------------------------------------------------------
# Commercial offers (Phase G, S3): operator-authored campaigns a client redeems
# ---------------------------------------------------------------------------
#
# The partner identity (`providers/`) and the referral attribution
# (`accounts/referral_attribution.py`) already exist; this is the missing
# campaign layer. The split of authority is the whole design:
#
# * the *admin* routes -- create/update/status an offer -- are gated by the
#   acting principal's entitlement (`_guard`) and are reachable by the service
#   token (`SERVICE_TOKEN_PREFIXES`), because offer administration is an
#   operator act a watchdog must be able to drive;
# * the *client* routes -- see your eligible offers, redeem one, list your
#   redemptions -- resolve the caller from `owner_scope()` and never from a body
#   or path id, so a caller can only ever act for itself.
#
# Nothing here is a trade authority: a grant is a product entitlement or a
# subscription plan, and every payload names the Risk Governor (rule 34.18 /
# 741-745).


def _offer_service():
    from offers.eligibility import OfferService
    return OfferService()


@app.post("/offers/{offer_id}/referral-link")
def create_offer_referral_link(offer_id: str) -> Dict:
    """Generate a provider referral link for the signed-in user.

    Clicks and webhook events never grant; operator review is required.
    """
    try:
        from governance.attribution import attribution_service
        from operations.api import owner_scope

        actor = owner_scope()
        if not actor:
            raise HTTPException(status_code=401, detail="authentication required")
        res = attribution_service.create_referral_link(actor, offer_id)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "link_failed"))
        return {"ok": True, **res}
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        log.exception("offer referral link generation failed")
        raise HTTPException(status_code=500, detail="link_failed")


@app.get("/offers/attributions/me")
def my_offer_attributions() -> Dict:
    try:
        from governance.attribution import attribution_service
        from operations.api import owner_scope

        actor = owner_scope()
        if not actor:
            raise HTTPException(status_code=401, detail="authentication required")
        return attribution_service.my_attributions(actor)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        log.exception("offer attributions list failed")
        raise HTTPException(status_code=500, detail="attributions_failed")


@app.put("/offers/attributions/{attribution_id}/reminder-consent")
def set_offer_reminder_consent(
        attribution_id: str, payload: Optional[Dict] = None) -> Dict:
    """Set or revoke consent for one delayed referral reminder."""
    from operations.api import owner_scope

    actor = owner_scope()
    if not actor:
        raise HTTPException(status_code=401, detail="authentication required")
    enabled = (payload or {}).get("enabled")
    if not isinstance(enabled, bool):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_consent",
            "detail": "enabled must be a boolean"})
    try:
        from governance.attribution import attribution_service

        result = attribution_service.set_reminder_consent(
            actor, attribution_id, enabled=enabled)
    except Exception:  # noqa: BLE001
        log.exception("referral reminder consent could not be saved")
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "consent_store_unavailable",
            "detail": "the reminder preference could not be saved"})
    if not result.get("ok"):
        reason = result.get("error", "consent_refused")
        status_code = 404 if reason == "attribution_not_found" else (
            503 if reason == "identity_store_unavailable" else 409)
        return JSONResponse(status_code=status_code, content={
            "ok": False, "reason": reason,
            "detail": "the referral reminder preference was not changed"})
    identity.record_audit(
        actor, "offer.reminder.consent", "OfferAttribution",
        attribution_id, {"enabled": enabled})
    return result


@app.post("/offers/{offer_id}/verification-request")
def request_offer_verification(offer_id: str) -> Dict:
    """Ask the operator to verify the provider account against its official record."""
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to request verification"})
    try:
        from governance.attribution import attribution_service

        result = attribution_service.request_manual_review(actor, offer_id)
    except Exception:  # noqa: BLE001
        log.exception("manual offer verification request failed")
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the verification request could not be recorded"})
    if not result.get("ok"):
        reason = result.get("error", "verification_request_refused")
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": reason,
            "detail": "the offer is not ready for manual verification"})
    identity.record_audit(actor, "offer.verification.request",
                          "OfferAttribution",
                          result["attribution"]["attribution_id"],
                          {"offer_id": offer_id})
    return result


@app.get("/offers/attributions/review")
def pending_offer_verifications() -> Dict:
    """Operator-only queue of provider accounts awaiting manual verification."""
    _guard(Entitlement.API_ACCESS)
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to review verifications"})
    try:
        from governance.attribution import attribution_service

        return attribution_service.pending_manual_reviews()
    except Exception:  # noqa: BLE001
        log.exception("pending offer verifications could not be read")
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "pending verifications could not be read"})


@app.post("/offers/attributions/{attribution_id}/review")
def review_offer_attribution(attribution_id: str,
                             payload: Optional[Dict] = None) -> Dict:
    """Approve or decline a referral after checking the provider's official account."""
    _guard(Entitlement.API_ACCESS)
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to review an attribution"})
    payload = payload or {}
    approved = payload.get("approved")
    if not isinstance(approved, bool):
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_decision",
            "detail": "approved must be a boolean"})
    note = str(payload.get("note") or "").strip()
    try:
        from governance.attribution import attribution_service

        result = attribution_service.review_manual_attribution(
            attribution_id, approved=approved, actor=actor, note=note)
    except Exception:  # noqa: BLE001
        log.exception("manual offer attribution review failed")
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "review_failed",
            "detail": "the review could not be completed"})
    if not result.get("ok"):
        reason = result.get("error", "review_refused")
        status_code = 404 if reason == "attribution_not_found" else 409
        return JSONResponse(status_code=status_code, content={
            "ok": False, "reason": reason,
            "detail": "the attribution is not eligible for this review"})
    identity.record_audit(
        actor, "offer.attribution.review", "OfferAttribution",
        attribution_id, {"approved": approved, "note": note})
    return result


@app.get("/offers")
def list_offers(status: str = "", provider_id: str = "") -> Dict:
    """The operator's offer catalogue (admin read).

    Read-only and global reference data, so it needs no session when enforcement
    is off and is a plain read otherwise -- like `/providers`. The client-facing
    view that filters by eligibility is `GET /offers/available`.
    """
    try:
        offers = _offer_service().list_all(status=status, provider_id=provider_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the offer catalogue could not be read", "error": str(exc)})
    return {"ok": True, "offers": offers, "count": len(offers),
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


@app.get("/offers/available")
def available_offers() -> Dict:
    """The offers the *acting caller* is eligible for, and the ineligible ones.

    The caller is the acting principal (never a path or body field), so this can
    only ever answer for the caller. An ineligible offer is listed with the rule
    that excluded the caller -- never another user's data.
    """
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to resolve eligibility for"})
    try:
        view = _offer_service().available_for(actor)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "offers could not be read", "error": str(exc)})
    return {"ok": True, **view}


@app.get("/me/redemptions")
def my_redemptions() -> Dict:
    """The acting caller's own redemptions. Ownership is the acting principal."""
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to list redemptions for"})
    try:
        view = _offer_service().redemptions_for(actor)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "redemptions could not be read", "error": str(exc)})
    return {"ok": True, **view}


@app.post("/offers")
def create_offer(payload: Dict) -> Dict:
    """Create an offer (operator act). Gated by entitlement and the acting actor.

    A missing principal is 409, a bad body is 400, an unreachable store is 503.
    The act is written to the audit ledger as `offer.create`.
    """
    _guard(Entitlement.API_ACCESS)
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to create an offer"})
    payload = payload or {}
    try:
        result = _offer_service().create(
            title=str(payload.get("title") or ""),
            provider_id=str(payload.get("provider_id") or ""),
            grant_kind=str(payload.get("grant_kind") or ""),
            grant_ref=str(payload.get("grant_ref") or ""),
            referral_code=str(payload.get("referral_code") or ""),
            conditions=payload.get("conditions") or {},
            starts_at=float(payload.get("starts_at") or 0.0),
            ends_at=float(payload.get("ends_at") or 0.0),
            max_redemptions=int(payload.get("max_redemptions") or 0),
            actor=actor, note=str(payload.get("note") or ""))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_offer", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the offer could not be written", "error": str(exc)})
    identity.record_audit(actor, "offer.create", "CommercialOffer",
                          result["offer"]["offer_id"],
                          {"provider_id": result["offer"]["provider_id"],
                           "grant_kind": result["offer"]["grant_kind"]})
    return {"ok": True, **result}


@app.put("/offers/{offer_id}")
def update_offer(offer_id: str, payload: Dict) -> Dict:
    """Correct an offer (operator act). Unknown offer is 404."""
    _guard(Entitlement.API_ACCESS)
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to edit an offer"})
    payload = payload or {}
    fields = {k: payload[k] for k in (
        "title", "referral_code", "grant_kind", "grant_ref", "conditions",
        "starts_at", "ends_at", "max_redemptions", "note",
        "provider_id") if k in payload}
    try:
        result = _offer_service().update(offer_id, **fields)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_offer", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the offer could not be edited", "error": str(exc)})
    if result is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "offer_id": offer_id, "reason": "unknown_offer",
            "detail": "no such offer in the offer registry"})
    identity.record_audit(actor, "offer.update", "CommercialOffer", offer_id,
                          {"fields": sorted(fields)})
    return {"ok": True, **result}


@app.post("/offers/{offer_id}/status")
def set_offer_status(offer_id: str, payload: Dict) -> Dict:
    """Activate/pause/retire an offer (operator act). Unknown offer is 404."""
    _guard(Entitlement.API_ACCESS)
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to change an offer status"})
    payload = payload or {}
    status = str(payload.get("status") or "")
    try:
        result = _offer_service().set_status(offer_id, status)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={
            "ok": False, "reason": "invalid_status", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the offer status could not be changed", "error": str(exc)})
    if result is None:
        return JSONResponse(status_code=404, content={
            "ok": False, "offer_id": offer_id, "reason": "unknown_offer",
            "detail": "no such offer in the offer registry"})
    identity.record_audit(actor, "offer.status", "CommercialOffer", offer_id,
                          {"status": status})
    return {"ok": True, **result}


@app.post("/offers/{offer_id}/redeem")
def redeem_offer(offer_id: str) -> Dict:
    """Redeem one offer for the acting caller (client act).

    Ownership is the acting principal: the user is `owner_scope()`, never a body
    field, so a caller redeems only for itself. Idempotent (`pending` redemption
    is written before any grant) and fail-closed (a verification requirement
    grants nothing). Never a trade authority.
    """
    actor = _acting_actor()
    if actor is None:
        return JSONResponse(status_code=409, content={
            "ok": False, "reason": "no_principal",
            "detail": "no acting principal exists to redeem an offer"})
    try:
        result = _offer_service().redeem(actor, offer_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={
            "ok": False, "reason": "store_unavailable",
            "detail": "the redemption could not be processed", "error": str(exc)})
    identity.record_audit(actor, "offer.redeem", "CommercialOffer", offer_id,
                          {"status": result.get("status"),
                           "reason": result.get("reason")})
    return {"ok": True, **result}


@app.post("/webhooks/referrals/skro")
async def webhook_skro_referrals(request: Request) -> Dict:
    from governance.attribution.webhooks import handle_skro_webhook

    return await handle_skro_webhook(request)
