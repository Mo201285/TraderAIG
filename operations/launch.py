"""Launch readiness: the honest, evidence-only go-live gate (S12 capstone).

Answers one question -- *is this deployment safe to accept live orders right
now?* -- from the real configuration, never from a promise. It **never enables
anything**: every live gate stays a human decision, and the route refuses to say
``ready`` while a hard precondition is unmet.

Hard preconditions (all must hold or ``ready`` is False):

1. ``auth_enforced`` -- authentication must be enforced; otherwise any caller
   that reaches the port acts as the acting principal.
2. ``live_rail_armed`` -- at least one live venue rail is genuinely armed:
   MT5 (terminal path + login + server + explicit ``MT5_LIVE_TRADING`` consent)
   **or** CEX (``live_allowed`` + ``mode=live`` + the configured venue's keys).
3. ``live_gates_consistent`` -- no *half-armed* live gate: a ``*_LIVE_ALLOWED``
   flag enabled without its key/venue closed is a misconfiguration, not a
   launch.
4. When MT5 live consent is enabled, runtime evidence must prove account
   ownership/entitlement, risk policy, strategy eligibility, challenge terms
   when applicable, explicit per-account live consent, a matching connected
   terminal, and recent reconciliation.

Advisory signals (reported, never blocking): CEX readiness, payments
readiness, and the number of registered accounts.

Secrets are never read into the payload: only their *presence* is reported, so
the surface cannot leak keys by construction.
"""

from __future__ import annotations

import math
import os
import time
from typing import Any, Dict, List, Optional

# Every payload denies being a trade authority.
TRADE_AUTHORITY = "risk/governor.py"
IS_AUTHORISATION = False

HARD = "hard"
ADVISORY = "advisory"
MT5_RECONCILIATION_MAX_AGE_SECONDS = 120


def mt5_live_enabled() -> bool:
    """Whether the operator explicitly armed the MT5 order rail."""
    return str(os.getenv("MT5_LIVE_TRADING", "")).strip().lower() in (
        "1", "true", "yes", "on")


def _check(identifier: str, label: str, ok: bool, detail: str) -> Dict[str, Any]:
    return {"id": identifier, "label": label, "ok": bool(ok),
            "severity": HARD, "detail": detail}


def collect_mt5_runtime_checks(*, settings=None, engine=None, accounts=None,
                               identity_service=None, challenge=None,
                               reconciliation=None, canonical_state=None,
                               worker_probe=None,
                               enforcement: Optional[bool] = None,
                               risk_policy=None,
                               eligible_strategies: Optional[List[str]] = None,
                               include_operational: bool = True,
                               evaluation_store=None,
                               login: Optional[Any] = None,
                               server: Optional[Any] = None,
                               now: Optional[float] = None) -> List[Dict[str, Any]]:
    """Measure MT5 launch evidence from the running deployment.

    Dependencies are imported lazily so the pure ``assess`` function remains
    usable without a database, terminal, or API process. Failures are named in
    the returned checks and never treated as missing-but-healthy evidence.
    """
    if settings is None:
        from core.config import settings
    if engine is None:
        from operations.live_engine import live_engine as engine
    if accounts is None:
        from persistence.repositories_accounts import AccountRegistryRepository

        accounts = AccountRegistryRepository()
    if identity_service is None:
        from governance.identity import Entitlement, identity

        identity_service = identity
    else:
        from governance.identity import Entitlement
    if challenge is None:
        from challenge.service import challenge_service as challenge
    if reconciliation is None:
        from core.pipeline import recon_engine as reconciliation
    if canonical_state is None:
        from core.state import state as canonical_state
    if enforcement is None:
        from governance.auth import auth

        enforcement = auth.enforcement_enabled()
    if eligible_strategies is None:
        from operations.live_engine import promotion_cleared_strategies

        eligible_strategies = promotion_cleared_strategies()

    checks: List[Dict[str, Any]] = []
    live_consent = mt5_live_enabled()
    checks.append(_check(
        "mt5_live_consent", "MT5 live rail explicitly armed",
        live_consent,
        "MT5_LIVE_TRADING is explicitly enabled"
        if live_consent else "MT5_LIVE_TRADING is off"))
    checks.append(_check(
        "mt5_auth_enforced", "Authentication enforced",
        bool(enforcement),
        "authentication is enforced" if enforcement else
        "authentication is off; live start is refused"))

    # A per-account caller (a worker engine) grades its own account:
    # the override wins when given, else the configured account. This
    # is the only use of `settings` in this function, so the override
    # fully de-configures the static checks.
    if login is None or not str(login).strip():
        login = str(getattr(settings.mt5, "login", 0) or "").strip()
    else:
        login = str(login).strip()
    if server is None or not str(server).strip():
        server = str(getattr(settings.mt5, "server", "") or "").strip()
    else:
        server = str(server).strip()
    account = None
    account_error = ""
    try:
        account = accounts.get_by_identity("mt5", login, server)
    except Exception as exc:  # noqa: BLE001 - a registry outage must refuse launch
        account_error = type(exc).__name__
    account_ready = bool(
        account and str(account.get("status") or "").lower() == "active"
        and str(account.get("owner_user_id") or "").strip())
    checks.append(_check(
        "mt5_account_registered", "Active MT5 account registered",
        account_ready,
        "an active account with an owner matches the configured login and server"
        if account_ready else (
            f"account registry lookup failed ({account_error})"
            if account_error else
            "no active, owned account matches the configured login and server")))

    authorization_ready = False
    authorization_detail = "explicit per-account live authorization is required"
    # The consented environment (verified by the MT5 probe at grant time);
    # empty unless the authorization above is verified. It feeds the §5.6
    # real-account evaluation gate below.
    account_environment = ""
    try:
        from accounts.live_authorization import account_live_authorizations

        authorization = account_live_authorizations.configured_status(
            login=login, server=server)
        authorization_ready = authorization.get("authorized") is True
        if authorization_ready:
            account_environment = str(
                authorization.get("account_environment") or "").strip().lower()
        if not authorization_ready:
            authorization_detail = str(
                authorization.get("reason") or authorization_detail)
    except Exception as exc:  # noqa: BLE001 - unverifiable consent refuses launch
        authorization_detail = (
            "account live authorization could not be verified "
            f"({type(exc).__name__})")
    checks.append(_check(
        "mt5_account_live_authorization", "Account live consent is recorded",
        bool(account_ready and authorization_ready),
        "explicit consent is bound to the active registered account"
        if account_ready and authorization_ready else authorization_detail))

    owner = None
    owner_id = str((account or {}).get("owner_user_id") or "")
    if owner_id:
        try:
            owner = identity_service.get_user(owner_id)
        except Exception as exc:  # noqa: BLE001
            account_error = type(exc).__name__
    owner_can_trade = False
    if owner is not None:
        try:
            owner_can_trade = bool(
                identity_service.can(owner_id, Entitlement.CAN_TRADE))
        except Exception:
            owner_can_trade = False
    checks.append(_check(
        "mt5_owner_can_trade", "Account owner may trade",
        bool(account_ready and owner is not None and owner_can_trade),
        "the registered owner has the trade entitlement"
        if account_ready and owner is not None and owner_can_trade else
        "the registered owner is missing or lacks the trade entitlement"))

    policy = risk_policy if risk_policy is not None \
        else getattr(owner, "risk_policy", None)
    risk_ready = False
    try:
        risk_values = (
            float(policy.max_risk_per_trade),
            float(policy.max_daily_loss),
            float(policy.max_drawdown),
            float(policy.max_open_positions),
            float(policy.max_leverage),
        )
        risk_ready = (
            all(math.isfinite(value) and value > 0 for value in risk_values)
            and policy.require_stop_loss is True)
    except (AttributeError, TypeError, ValueError):
        risk_ready = False
    checks.append(_check(
        "mt5_risk_policy_valid", "Owner risk policy is enforceable",
        risk_ready,
        "positive finite limits and mandatory stop loss are configured"
        if risk_ready else
        "risk policy is absent, invalid, or does not require a stop loss"))

    provider = str((account or {}).get("provider") or "").strip()
    program = str((account or {}).get("program") or "").strip()
    binding_source = str((account or {}).get("binding_source") or "").strip()
    binding = None
    baseline = None
    if account:
        try:
            binding = next(
                (record for record in challenge.program_bindings()
                 if str(record.get("account_login") or "").strip() == login
                 and str(record.get("server") or "").strip() == server),
                None)
        except Exception:
            binding = None
    challenge_account = bool(
        provider or program
        or binding_source == "onboarding:challenge_binding"
        or binding is not None)
    if challenge_account and account:
        try:
            baseline = challenge.baseline_status(login)
        except Exception:
            baseline = None
    binding_ready = (not challenge_account or bool(
        binding and binding.get("source")
        and binding.get("provider") == provider
        and binding.get("program") == program))
    checks.append(_check(
        "mt5_challenge_binding", "Challenge account binding matches",
        binding_ready,
        "account provider/program match a sourced login-and-server binding"
        if challenge_account and binding_ready else
        "not a challenge-classified account" if not challenge_account else
        "a matching sourced challenge binding is missing"))

    challenge_policy = None
    if challenge_account and binding_ready and binding:
        try:
            account_size = (baseline or {}).get("start_equity")
            challenge_policy = challenge.policy_for(
                provider, program,
                account_size=(float(account_size)
                              if account_size is not None else None),
                server=server)
        except Exception:
            challenge_policy = None
    # Missing tournament fields are governance-managed advisory state, not a
    # separate launch veto. A policy that exists for the exact provider,
    # program and server is the authority for terms that are known; unknown
    # fields remain visible rather than halting the account before the risk
    # governor can apply the known rules.
    policy_ready = (not challenge_account or bool(challenge_policy is not None))
    checks.append(_check(
        "mt5_challenge_policy", "Challenge policy applies",
        policy_ready,
        "the currently applicable policy is present; unresolved fields are "
        "governance-managed"
        if challenge_account and policy_ready else
        "not a challenge-classified account" if not challenge_account else
        "no policy applies to the bound provider, program, and server"))

    baseline_ready = True
    if challenge_account:
        baseline_ready = bool((baseline or {}).get("gradeable") is True)
    checks.append(_check(
        "mt5_challenge_baseline", "Challenge baseline is trusted",
        baseline_ready,
        "a gradeable challenge baseline exists"
        if challenge_account and baseline_ready else
        "not a challenge-classified account" if not challenge_account else
        "a declared, trusted opening-equity baseline is required"))

    strategy_ready = bool(eligible_strategies)
    checks.append(_check(
        "mt5_strategy_eligible", "A governed strategy is order-eligible",
        strategy_ready,
        "at least one strategy is in paper or production"
        if strategy_ready else
        "no strategy has reached the paper or production stage"))

    # Bundle §5.6: a real account with an open evaluation halt never
    # starts. This is a static check, so both the route's static checks
    # and LiveEngine.start()'s re-validation see it. Demo and contest
    # accounts are unaffected. The environment test mirrors
    # risk.evaluation.is_real_environment; the store is imported lazily
    # so a deployment whose code predates risk/evaluation.py fails
    # CLOSED for real accounts instead of crashing.
    evaluation_ok = True
    evaluation_detail = "not a real account — no evaluation gate"
    if account_environment == "real":
        account_id = str((account or {}).get("account_id") or "")
        evaluation_ok = False
        evaluation_detail = "evaluation status could not be verified"
        if account_id:
            try:
                store = evaluation_store
                if store is None:
                    from risk.evaluation import EvaluationHaltStore

                    store = EvaluationHaltStore()
                halt = store.get_open_halt(account_id)
            except ImportError:
                evaluation_detail = (
                    "evaluation status cannot be verified on this deployment")
            except Exception:  # noqa: BLE001 - unverifiable halt refuses start
                pass
            else:
                if halt is None:
                    evaluation_ok = True
                    evaluation_detail = "no open real-account evaluation"
                else:
                    halt_id = halt.get("halt_id") if isinstance(halt, dict) else ""
                    evaluation_detail = (
                        "an open real-account evaluation halt blocks live start"
                        + (f" (halt {halt_id})" if halt_id else ""))
    checks.append(_check(
        "mt5_evaluation_open", "No open real-account evaluation",
        evaluation_ok, evaluation_detail))

    if include_operational:
        # The terminal session belongs to the account's worker when one is
        # recorded; the backend's own adapter is the rail only in a
        # single-process deployment. A recorded worker that cannot prove
        # itself fails these checks closed -- measuring the local adapter
        # instead would grade a different session than the one that trades.
        connected = False
        account_matches = False
        trade_allowed = False
        session_identity: Optional[Dict[str, Any]] = None
        operational_error = ""
        worker = None
        account_id = str((account or {}).get("account_id") or "").strip()
        if account_id:
            probe = worker_probe
            if probe is None:
                from operations.worker_reconciliation import (
                    probe_worker_session as probe,
                )
            try:
                worker = probe(account_id, login=login, server=server)
            except Exception as exc:  # noqa: BLE001 - probe failure is evidence
                operational_error = type(exc).__name__
        if worker is not None:
            connected = worker.get("connected") is True
            account_matches = worker.get("account_matches") is True
            trade_allowed = worker.get("trade_allowed") is True
            session_identity = worker.get("identity")
        elif not operational_error:
            try:
                adapter = engine._adapter
                status = adapter.status()
                connected = status.get("connected") is True
                trade_allowed = status.get("trade_allowed") is True
                account_state = canonical_state.get_account()
                account_matches = (
                    str(getattr(account_state, "login", "")).strip() == login
                    and str(getattr(account_state, "server", "")).strip()
                    == server)
                live_identity = getattr(engine._adapter, "live_identity", None)
                session_identity = (
                    live_identity() if callable(live_identity) else None)
            except Exception as exc:  # noqa: BLE001 - unverifiable state refuses
                operational_error = type(exc).__name__
        if worker is not None:
            connected_detail = (
                "worker terminal is connected to the registered account "
                "and permits trading"
                if connected and account_matches and trade_allowed else
                str(worker.get("detail")
                    or "worker terminal session is not proven"))
        elif operational_error:
            connected_detail = (
                f"terminal/account state unavailable ({operational_error})")
        else:
            connected_detail = (
                "terminal is connected to the registered account and "
                "permits trading"
                if connected and account_matches and trade_allowed else
                "terminal is disconnected, account identity differs, or "
                "trading is disabled")
        checks.append(_check(
            "mt5_account_connected", "Connected terminal matches account",
            bool(connected and account_matches and trade_allowed),
            connected_detail))

        session_authorized = False
        session_authorization_detail = (
            "connected MT5 session identity could not be verified")
        try:
            from accounts.live_authorization import account_live_authorizations

            session_authorization = (
                account_live_authorizations.session_status(session_identity))
            session_authorized = (
                session_authorization.get("authorized") is True)
            if not session_authorized:
                session_authorization_detail = str(
                    session_authorization.get("reason")
                    or session_authorization_detail)
        except Exception as exc:  # noqa: BLE001 - session proof fails closed
            session_authorization_detail = (
                "connected MT5 session authorization could not be verified "
                f"({type(exc).__name__})")
        checks.append(_check(
            "mt5_session_live_authorized",
            "Connected MT5 session matches saved consent",
            bool(connected and session_authorized),
            "connected MT5 identity and environment match saved consent"
            if connected and session_authorized
            else session_authorization_detail))

        recon_ready = False
        recon_error = ""
        try:
            recon = reconciliation.summary(recent=1)
            last_at = recon.get("last_at")
            age = (float(now if now is not None else time.time())
                   - float(last_at)) if last_at is not None else float("inf")
            recon_ready = bool(
                recon.get("attempted", 0) > 0
                and recon.get("last_ok") is True
                and 0 <= age <= MT5_RECONCILIATION_MAX_AGE_SECONDS)
        except Exception as exc:  # noqa: BLE001
            recon_error = type(exc).__name__
        checks.append(_check(
            "mt5_reconciliation_fresh", "Recent MT5 reconciliation succeeded",
            recon_ready,
            "latest reconciliation passed within 120 seconds"
            if recon_ready else (
                f"reconciliation evidence unavailable ({recon_error})"
                if recon_error else
                "a successful reconciliation within 120 seconds is required")))
    return checks


# -- per-rail readiness helpers -------------------------------------------


def _cex_venue_keys_ready(cfg) -> bool:
    """The configured CEX venue's live keys are present (presence only)."""
    venue = str(getattr(cfg, "venue", "") or "").strip()
    api_key = str(getattr(cfg, f"{venue}_api_key", "") or "").strip()
    api_secret = str(getattr(cfg, f"{venue}_api_secret", "") or "").strip()
    if venue == "okx":
        passphrase = str(getattr(cfg, "okx_passphrase", "") or "").strip()
        return bool(api_key and api_secret and passphrase)
    return bool(api_key and api_secret)


def _payment_provider_key_ready(cfg) -> bool:
    """The configured payment provider's live key is present (presence only)."""
    provider = str(getattr(cfg, "provider", "") or "").strip().lower()
    if provider == "sandbox":
        return True
    if provider == "stripe":
        return bool(str(getattr(cfg, "stripe_secret_key", "") or "").strip())
    if provider == "pi":
        return bool(str(getattr(cfg, "pi_api_key", "") or "").strip())
    return False


def mt5_armed(cfg) -> bool:
    """The MT5 rail is fully declared: terminal + login + server."""
    terminal = str(getattr(cfg, "terminal_path", "") or "").strip()
    server = str(getattr(cfg, "server", "") or "").strip()
    try:
        login = int(getattr(cfg, "login", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        return False
    return bool(terminal and server and login > 0)


def cex_armed(cfg) -> bool:
    """The CEX rail is fully armed: live gate on, mode live, keys present."""
    return (bool(getattr(cfg, "live_allowed", False))
            and str(getattr(cfg, "mode", "") or "").strip() == "live"
            and _cex_venue_keys_ready(cfg))


def payments_armed(cfg) -> bool:
    """The payments rail is fully armed: live gate on, mode live, key present."""
    return (bool(getattr(cfg, "live_allowed", False))
            and str(getattr(cfg, "mode", "") or "").strip() == "live"
            and _payment_provider_key_ready(cfg))


# -- the gate --------------------------------------------------------------


def assess(settings, *, enforcement: bool,
           registered_accounts: Optional[int] = None,
           mt5_live_allowed: Optional[bool] = None,
           mt5_runtime_checks: Optional[List[Dict[str, Any]]] = None
           ) -> Dict[str, Any]:
    """Build the readiness report from the real configuration.

    ``settings`` is the live ``core.config.Settings``; ``enforcement`` is the
    real auth-enforcement state at call time; ``registered_accounts`` is a
    best-effort count (None means the registry could not be read, and the check
    is omitted rather than assumed).
    """
    checks: List[Dict[str, Any]] = []

    def add(identifier: str, label: str, ok: bool, severity: str,
            detail: str) -> None:
        checks.append({"id": identifier, "label": label, "ok": bool(ok),
                       "severity": severity, "detail": detail})

    if mt5_live_allowed is None:
        mt5_live_allowed = mt5_live_enabled()
    add("auth_enforced", "Authentication enforced", enforcement, HARD,
        "TRADERAIG_AUTH is on" if enforcement else (
            "TRADERAIG_AUTH is off -- any caller that reaches the port acts "
            "as the acting principal"))

    mt5_configured = mt5_armed(settings.mt5)
    mt5 = mt5_configured and bool(mt5_live_allowed)
    cex = cex_armed(settings.cex)
    if mt5:
        rail_detail = "MT5 rail armed (terminal + login + server + live consent)"
    elif cex:
        rail_detail = "CEX rail armed (live gate on, mode=live, keys present)"
    else:
        rail_detail = (
            "no live rail armed: MT5 needs terminal+login+server and "
            "MT5_LIVE_TRADING; CEX needs "
            "live_allowed + mode=live + the configured venue's keys present")
    add("live_rail_armed", "A live venue rail is armed", mt5 or cex, HARD,
        rail_detail)

    mt5_consistent = (not mt5_live_allowed) or mt5_configured
    cex_consistent = (not settings.cex.live_allowed) or cex
    pay_key_ready = _payment_provider_key_ready(settings.payments)
    pay_consistent = ((not settings.payments.live_allowed)
                      or (settings.payments.mode == "live" and pay_key_ready))
    add("live_gates_consistent", "No half-armed live gate",
        mt5_consistent and cex_consistent and pay_consistent, HARD,
        "every *LIVE_ALLOWED flag is either off or fully closed"
        if (mt5_consistent and cex_consistent and pay_consistent) else (
            "a live gate is enabled without its required configuration: MT5 "
            "live consent, CEX "
            "live_allowed or payments live_allowed is on while the rail is "
            "not armed"))

    add("mt5_ready", "MT5 rail ready", mt5, ADVISORY,
        "terminal + login + server + explicit live consent present" if mt5 else
        "not armed (terminal/login/server missing or MT5_LIVE_TRADING is off)")
    add("cex_ready", "CEX rail ready", cex, ADVISORY,
        "live_allowed + mode=live + venue keys present" if cex else
        "not armed (live gate off, or mode/keys unmet)")
    add("payments_ready", "Payments live ready",
        payments_armed(settings.payments), ADVISORY,
        "live_allowed + mode=live + provider key present"
        if payments_armed(settings.payments) else
        "locked to sandbox/stub (live gate off or key missing)")
    if mt5_live_allowed:
        if mt5_runtime_checks is None:
            checks.append(_check(
                "mt5_runtime_evidence", "MT5 runtime evidence collected",
                False, "runtime checks were not collected; live readiness fails closed"))
        else:
            checks.extend(mt5_runtime_checks)
    if registered_accounts is not None:
        add("registered_accounts", "Accounts registered",
            registered_accounts > 0, ADVISORY,
            f"{registered_accounts} account record(s) in the registry")

    blocking = [c["id"] for c in checks
                if c["severity"] == HARD and not c["ok"]]
    ready = not blocking
    return {
        "ready": ready,
        "blocking": blocking,
        "checks": checks,
        "note": (
            "a readiness gate reports measured preconditions; it never "
            "enables a live gate -- flipping live stays an operator decision"),
        "is_authorisation": IS_AUTHORISATION,
        "trade_authority": TRADE_AUTHORITY,
    }


__all__ = [
    "ADVISORY",
    "HARD",
    "IS_AUTHORISATION",
    "assess",
    "cex_armed",
    "collect_mt5_runtime_checks",
    "mt5_armed",
    "mt5_live_enabled",
    "payments_armed",
    "TRADE_AUTHORITY",
]
