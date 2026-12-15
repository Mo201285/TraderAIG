"""Orchestrated MT5 registration for the website form.

``POST /accounts/mt5/register`` is one call from the browser carrying only
``{login, password, account_type, ...}`` where ``account_type`` is
``monthly`` / ``wednesday`` (the For Traders competitions) or
``ordinary`` (a general MT5 account at any broker/server). This module
performs the whole registration on the server, reusing the same
services `scripts/register_competition.py` and the individual API
routes use, in the same order:

    competition: policy (from the server-side template) -> registry
    upsert (plain kind first, never "challenge" before binding) ->
    vault credential enrolment with the MT5 identity probe -> program
    binding with a sourced source string -> challenge state ACTIVE
    (only when not already ACTIVE) -> the Host's managed list
    (`competitions.json`) -> audit of every step.

    ordinary: registry upsert -> vault credential enrolment with the
    MT5 identity probe -> profile + empty clearance provisioning
    (step 3, both types) -> audit. No competition policy, no program
    binding, no challenge state, and no Host managed-list entry: the
    account is monitoring-only and no worker is started for it (the
    Host alone starts workers, from its managed list).

For a competition the browser never supplies the server, the provider,
the program, the policy version, or the size: the server derives them
from the competition type and the server-side templates, so a caller
cannot steer a registration at a policy it chose. For an ordinary
account the browser supplies the server only -- chosen from the
known-servers list or written free-text -- and the server verifies it
through the same identity probe before the credentials are stored; an
unknown server is never accepted silently: it is either probe-verified
or stored under the explicit ``stored_unverified_probe_disabled``
state. Provider, program, policy and size are still never accepted
from the browser: the provider is derived from the known-servers list
(empty, honestly unknown, for a free-text server) and an ordinary
account has no program, policy, or size at all.

WHAT THIS NEVER DOES
    It never grants live consent, never binds or promotes a strategy,
    never starts an engine, a runtime, or a worker, and never prints,
    logs, or returns the password. Audit rows and error details carry
    field names only.

The baseline is deliberately NOT declared here: it is left to
terminal capture, exactly as the operator script does, and the
response flags it "pending_terminal_capture".
"""
from __future__ import annotations

import calendar
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from challenge.competition_policies import (
    COMPETITION_TYPES,
    build_policy,
    competition_type_info,
)

PROVIDER_FOR_TRADERS = "For Traders"
SERVER_FOR_TRADERS = "FTTrading-Server"
WEDNESDAY_PROGRAM = "Wednesday Clash"
VENUE = "mt5"

#: The unified form's account types: the two For Traders competitions
#: plus a general ("ordinary") MT5 account at any broker/server.
ACCOUNT_TYPES = (*COMPETITION_TYPES, "ordinary")
ORDINARY_ACCOUNT_TYPE = "ordinary"

#: MT5 servers this deployment already knows, server -> provider. The
#: form offers these as the known-servers list; the provider is
#: derived from this table server-side, never typed by the browser.
#: Only servers with a sourced record in this codebase are listed --
#: a guessed broker server would be a claim nobody verified. A server
#: outside this list is still registrable as free text, but only
#: through the identity-probe verification path (or the explicit
#: stored-unverified state when the probe is disabled).
KNOWN_MT5_SERVERS: Dict[str, str] = {
    SERVER_FOR_TRADERS: PROVIDER_FOR_TRADERS,
    # The FundedNext evaluator's cleared file records this server
    # (operations/account_profile.py); the terminal may report it
    # with a space ("FundedNext-Server 3"), which the probe compares
    # case-insensitively but not space-insensitively, so the spaced
    # spelling stays a free-text server verified by the probe.
    "FundedNext-Server3": "FundedNext",
}

#: A free-text server name: letters, digits, space, dot, underscore,
#: hyphen. Anything else (quotes, slashes, control characters) is
#: refused before it can reach a terminal, a file, or a log line.
_SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]*$")


def known_mt5_servers() -> List[Dict[str, str]]:
    """The known-servers list the form offers (server + provider)."""
    return [{"server": server, "provider": provider}
            for server, provider in sorted(KNOWN_MT5_SERVERS.items())]


def resolve_ordinary_server(server: Any) -> Dict[str, Any]:
    """Validate an ordinary account's server and classify it.

    Returns ``{resolved, server, status, known, provider}`` where
    ``status`` is ``known`` (on the known-servers list, canonical
    casing, provider derived) or ``free_text`` (not on the list;
    provider honestly empty until the probe verifies the identity).
    Raises ``ValueError`` for a missing or malformed name.
    """
    raw = str(server or "").strip()
    if not raw:
        raise ValueError(
            "an ordinary MT5 account needs a server: choose a known "
            "server or write the broker's server name")
    if len(raw) > 128 or not _SERVER_NAME_RE.match(raw):
        raise ValueError(
            "the MT5 server name is not a usable server name "
            "(letters, digits, space, dot, underscore, hyphen only)")
    for known, provider in KNOWN_MT5_SERVERS.items():
        if raw.casefold() == known.casefold():
            return {"resolved": True, "server": known, "status": "known",
                    "known": True, "provider": provider}
    return {"resolved": True, "server": raw, "status": "free_text",
            "known": False, "provider": ""}

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_COMPETITIONS_FILE = REPO_ROOT / "competitions.json"

def program_for(competition_type: str, effective_from: str) -> str:
    """The program a competition type registers under.

    Monthly programs are named for their month ("December Clash");
    Wednesday is a fixed program name. Derived server-side from the
    window, never taken from the caller.
    """
    key = str(competition_type or "").strip().lower()
    if key == "wednesday":
        return WEDNESDAY_PROGRAM
    moment = _parse_iso(effective_from, "effective_from")
    return f"{calendar.month_name[moment.month]} Clash"


#: Wednesday events already registered under a month version, before
#: the per-event version existed. Their stored rows keep
#: "2026-11-v1" / "2026-12-v1", so a re-run of either event must
#: compute the same version and hit "already registered" instead of
#: minting a duplicate row with identical terms. No migration of the
#: stored rows is needed: the version is computed only at
#: registration (the single caller below) and resolution never looks
#: a policy up by version -- the registry resolves on
#: provider/program/server/size/window, and the version enters the
#: policy key only as the uniqueness dimension. Every later
#: Wednesday gets a date-based version, so Dec 2 and Dec 9 never
#: share a key.
WEDNESDAY_LEGACY_VERSIONS: Dict[str, str] = {
    "2026-11-25": "2026-11-v1",
    "2026-12-02": "2026-12-v1",
}


def policy_version_for(
        effective_from: str,
        competition_type: Optional[str] = None) -> str:
    """The policy version for a registration window.

    Monthly: "YYYY-MM-v1" from the start month.
    Wednesday: "YYYY-MM-DD-v1" from the full start date, except the
    two already-registered events in `WEDNESDAY_LEGACY_VERSIONS`,
    which keep their stored month version. The policy key
    (challenge/policy.py:593) carries no window, so a month version
    would collide across Wednesday events: Dec 2 and Dec 9 would
    share "2026-12-v1" and the Dec 9 account would be bound to the
    Dec 2 policy window.
    """
    moment = _parse_iso(effective_from, "effective_from")
    key = str(competition_type or "").strip().lower()
    if key == "wednesday":
        legacy = WEDNESDAY_LEGACY_VERSIONS.get(
            moment.strftime("%Y-%m-%d"))
        if legacy is not None:
            return legacy
        return (f"{moment.year:04d}-{moment.month:02d}-"
                f"{moment.day:02d}-v1")
    return f"{moment.year:04d}-{moment.month:02d}-v1"


def _parse_iso(value: Any, field: str) -> datetime:
    raw = str(value or "").strip()
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        raise ValueError(
            f"{field} must be an ISO date/time, got {raw!r}") from None
    if moment.tzinfo is not None:
        # As in challenge/registry.py: windows may carry their
        # zone explicitly now; normalize to naive UTC so the
        # until>from comparison and the month/day reads never
        # mix aware and naive.
        moment = moment.astimezone(timezone.utc).replace(
            tzinfo=None)
    return moment


def _make_audit(audit: Optional[Callable[..., None]],
                owner_user_id: str) -> Callable[..., None]:
    """The audit sink: injected in tests, the identity singleton live.

    Audit never breaks registration, and details carry field names
    only -- never a credential value.
    """
    def _audit(action: str, entity: str, entity_id: str,
               details: Dict[str, Any]) -> None:
        if audit is not None:
            audit(action, entity, entity_id, details)
            return
        from governance.identity import identity

        try:
            identity.record_audit(
                owner_user_id, action, entity, entity_id, details)
        except Exception:  # noqa: BLE001 - audit never breaks registration
            pass

    return _audit


def _enroll_credentials(*, account: Dict[str, Any], login: str,
                        password: str, server: str, creds: Any,
                        report: Dict[str, Any],
                        audit: Callable[..., None],
                        account_id: str,
                        extra_audit: Dict[str, Any],
                        registry: Any = None) -> None:
    """Probe-verify, then store, one MT5 credential set.

    The identity probe is the verification path for every server,
    known or free-text: a probe failure or identity mismatch raises
    before anything is stored (fail closed), and a probe disabled by
    configuration stores the credentials under the explicit
    ``stored_unverified_probe_disabled`` state instead of pretending
    they were verified. Either outcome is persisted as the account's
    declared verification state (step 2): ``verified`` with the
    terminal fingerprint, or ``stored_unverified`` -- which blocks
    live consent and worker start until a device re-verification.
    The password is handed to the vault only; it never appears in
    the report or the audit row.
    """
    from accounts import verification as verification_state
    from accounts.live_authorization import (
        LiveAuthorizationError,
        verify_mt5_credentials,
    )

    verified = True
    identity: Dict[str, Any] = {}
    credential_values = {"login": login, "password": password,
                         "server": server}
    try:
        identity = verify_mt5_credentials(account, credential_values)
    except LiveAuthorizationError as exc:
        if exc.code != "mt5_identity_probe_disabled":
            raise
        # The probe is switched off by configuration: store the
        # credentials unverified (the onboarding scan's degraded
        # mode, applied to enrolment) instead of refusing with a
        # 503 that reads as a server fault and deadlocks setup.
        # The declared state below is what makes that honest: the
        # account is badged unverified and blocked from consent and
        # worker start until re-verified.
        verified = False
    cred_result = creds.set_credentials(VENUE, account_id,
                                        credential_values)
    record = (
        verification_state.verified_record(
            terminal_identity=str(identity.get("terminal_identity") or ""),
            environment=identity.get("account_environment"))
        if verified else verification_state.stored_unverified_record(
            verification_state.REASON_PROBE_DISABLED))
    persisted = verification_state.persist(registry, account_id, record)
    report["credentials"] = {**cred_result, "stored": True}
    report["verification"] = (
        "verified" if verified else "stored_unverified_probe_disabled")
    report["verification_state"] = {**record, "persisted": persisted}
    audit("account.credentials.set", "Account", account_id,
          {"venue": VENUE,
           "fields": list(report["credentials"].get("fields") or []),
           "verified": verified,
           "stored": bool(report["credentials"].get("stored")),
           **extra_audit})


def _provision_profile_and_clearance(
    *, login: str, server: str, account_type: str, plan: str,
    session_start: Optional[str], session_end: Optional[str],
    limits_provider: Optional[Dict[str, Any]],
    profiles_path: Optional[Path], clearance_dir: Optional[Path],
    report: Dict[str, Any], audit: Callable[..., None],
    account_id: str) -> None:
    """Step 3: profile from the plan template + empty clearance file.

    Idempotent (a re-POST completes a missing half, never overwrites
    operator profile edits or adopted clearance entries) and
    monitoring-only: it grants no consent and binds no strategy.
    """
    from accounts.provisioning import ensure_profile_and_clearance

    provisioning = ensure_profile_and_clearance(
        login=login, server=server, account_type=account_type,
        plan=plan, session_start=session_start,
        session_end=session_end, limits_provider=limits_provider,
        profiles_path=profiles_path, clearance_dir=clearance_dir)
    report["provisioning"] = provisioning
    audit("account.profile.provisioned", "Account", account_id,
          {"profile_name": provisioning["profile_name"],
           "profile_action": provisioning["profile"]["action"],
           "clearance_action": provisioning["clearance"]["action"],
           "plan": provisioning["plan"],
           "plan_template": provisioning["plan_template"]})


def _provider_limits_from_policy(policy: Any) -> Optional[Dict[str, Any]]:
    """Provider limits for the profile, only from KNOWN policy rules.

    Unknown rules stay unknown (null limits_provider, recorded as an
    unknown by the profile validator) -- never invented numbers.
    """
    limits: Dict[str, Any] = {}
    daily = getattr(policy, "daily_loss_limit", None)
    if daily is not None and getattr(daily, "value", None) is not None:
        limits["daily_pct"] = float(daily.value) * 100.0
    overall = getattr(policy, "max_drawdown", None)
    if overall is not None and getattr(overall, "value", None) is not None:
        limits["overall_pct"] = float(overall.value) * 100.0
    return limits or None


def _register_ordinary_mt5_account(
    *, login: str, password: str, server: Any, owner_user_id: str,
    registry: Any, creds: Any,
    audit: Optional[Callable[..., None]],
    dry_run: bool, plan: str = "",
    profiles_path: Optional[Path] = None,
    clearance_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Register a general MT5 account: registry row + credentials.

    Monitoring-only by construction: no competition policy, no
    program binding, no challenge state, no Host managed-list entry
    (so no worker starts), no live consent. The server is the one
    field the browser chooses -- from the known-servers list or
    free-text -- and it is verified server-side through the identity
    probe in `_enroll_credentials` before the credentials are stored.
    """
    from accounts.registry import AccountRegistry

    server_outcome = resolve_ordinary_server(server)
    server_name = str(server_outcome["server"])
    provider = str(server_outcome["provider"])
    report: Dict[str, Any] = {
        "program": "",
        "account_type": ORDINARY_ACCOUNT_TYPE,
        "competition_type": ORDINARY_ACCOUNT_TYPE,
        "provider": provider,
        "login": login,
        "server": server_outcome,
        "policy_version": None,
        "account_size": None,
        "policy": None,
        "symbols": [],
        "binding": {"bound": False, "program": "", "in_force": False},
        "challenge_state": {"applied": False,
                            "state": "not_applicable"},
        "managed_list": {"action": "not_added", "enabled": False},
        "monitoring_only": True,
        "is_authorisation": False,
        "baseline": {"status": "pending_terminal_capture"},
        "dry_run": dry_run,
    }
    if dry_run:
        report["would"] = {
            "create_account": f"{login}@{server_name}",
            "enroll_credentials": "login, password, server",
            "verify_server": server_outcome["status"],
            "bind_program": None,
            "challenge_state": None,
            "managed_list": None,
            "provision_profile_and_clearance": True,
        }
        return report

    _audit = _make_audit(audit, owner_user_id)

    # 1. Account row (upsert on the venue identity). No program: an
    #    ordinary account belongs to no competition program, and the
    #    row must not claim one.
    account = AccountRegistry(registry).register(
        venue=VENUE, venue_login=login, venue_server=server_name,
        owner_user_id=owner_user_id, provider=provider, program="",
        binding_source=(
            "accounts/mt5/register: ordinary MT5 registration, "
            f"server_status={server_outcome['status']}"),
        display_name=f"MT5 {login}@{server_name}")
    account_id = str(account.get("account_id") or "")
    report["account_id"] = account_id
    report["account"] = account
    _audit("account.register", "Account", account_id,
           {"venue": VENUE, "owner_user_id": owner_user_id,
            "account_type": ORDINARY_ACCOUNT_TYPE,
            "provider": provider, "program": "",
            "server_status": server_outcome["status"]})

    # 2. Credentials, probe-verified (or explicitly unverified).
    _enroll_credentials(
        account=account, login=login, password=password,
        server=server_name, creds=creds, report=report, audit=_audit,
        account_id=account_id,
        extra_audit={"account_type": ORDINARY_ACCOUNT_TYPE,
                     "server_status": server_outcome["status"]},
        registry=registry)

    # 3. Profile (plan template) + empty clearance file (step 3).
    _provision_profile_and_clearance(
        login=login, server=server_name,
        account_type=ORDINARY_ACCOUNT_TYPE, plan=plan,
        session_start=None, session_end=None, limits_provider=None,
        profiles_path=profiles_path, clearance_dir=clearance_dir,
        report=report, audit=_audit, account_id=account_id)

    report["ok"] = True
    return report


def register_mt5_account(
    *, login: str, password: str,
    competition_type: Optional[str] = None,
    account_type: Optional[str] = None, server: Optional[str] = None,
    effective_from: Optional[str] = None,
    effective_until: Optional[str] = None,
    owner_user_id: str, challenge: Any = None, registry: Any = None,
    creds: Any = None, competitions_file: Optional[Path] = None,
    audit: Optional[Callable[..., None]] = None,
    dry_run: bool = False, plan: str = "",
    profiles_path: Optional[Path] = None,
    clearance_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Perform one orchestrated MT5 registration. Returns the report.

    ``account_type`` is the unified form's type (``monthly`` /
    ``wednesday`` / ``ordinary``); ``competition_type`` is the older
    spelling of the same choice and stays accepted, including
    ``ordinary``. When both are given they must agree. ``server`` is
    the ordinary account's chosen server and is refused for the
    competition types, whose server is derived server-side.

    The password is held only long enough to hand it to the vault; it
    never appears in the returned report, in an audit row, or in an
    error. ``challenge`` / ``registry`` / ``creds`` are seams for the
    tests: the production path constructs the real services when they
    are omitted. With ``dry_run`` nothing is written; the report says
    what would happen.
    """
    from accounts.registry import AccountRegistry, CredentialService
    from challenge.service import challenge_service as _challenge_service
    from challenge.state_machine import ChallengeState
    from persistence.repositories_accounts import AccountRegistryRepository

    challenge = challenge if challenge is not None else _challenge_service
    repo = registry if registry is not None else AccountRegistryRepository()
    creds = creds if creds is not None else CredentialService()

    # One type choice, two spellings: `account_type` is the unified
    # form's field, `competition_type` the older one. Two different
    # explicit choices are a contradiction and are refused, never
    # silently merged; neither given keeps the monthly default.
    key = str(competition_type or "").strip().lower()
    chosen = str(account_type or "").strip().lower()
    if chosen and key and chosen != key:
        raise ValueError(
            "account_type and competition_type disagree "
            f"({chosen!r} vs {key!r}); send one account type")
    key = chosen or key or "monthly"
    if key not in ACCOUNT_TYPES:
        raise ValueError(
            f"unknown account type {key!r}; known types "
            f"are {sorted(ACCOUNT_TYPES)}")
    login = str(login or "").strip()
    if not login:
        raise ValueError("an MT5 login is required")
    if not str(password or ""):
        raise ValueError("an MT5 password is required")
    if key == ORDINARY_ACCOUNT_TYPE:
        if effective_from or effective_until:
            raise ValueError(
                "an ordinary MT5 account has no competition window; "
                "effective_from/effective_until are not accepted")
        return _register_ordinary_mt5_account(
            login=login, password=password, server=server,
            owner_user_id=owner_user_id, registry=repo, creds=creds,
            audit=audit, dry_run=dry_run, plan=plan,
            profiles_path=profiles_path, clearance_dir=clearance_dir)
    if str(server or "").strip():
        raise ValueError(
            "the competition server is derived server-side and is "
            "not accepted from the caller")
    if not effective_from:
        raise ValueError("effective_from is required (the competition window)")
    _parse_iso(effective_from, "effective_from")
    if effective_until:
        _parse_iso(effective_until, "effective_until")
        if _parse_iso(effective_until, "effective_until") <= _parse_iso(
                effective_from, "effective_from"):
            raise ValueError("effective_until must be after effective_from")
    else:
        # Monthly and Wednesday are dated competitions: a window with no
        # end is not a window.
        raise ValueError(
            "effective_until is required (the competition window)")

    program = program_for(key, str(effective_from))
    provider = PROVIDER_FOR_TRADERS
    policy_version = policy_version_for(str(effective_from), key)

    # The server is fixed for For Traders.
    server: str = SERVER_FOR_TRADERS
    server_outcome: Dict[str, Any] = {"resolved": True, "server": server,
                                      "status": "resolved"}

    # Build the policy FIRST: a bad policy fails before anything is
    # written, and the dry-run reports exactly what is missing.
    policy = build_policy(
        challenge, competition_type=key, program=program,
        policy_version=policy_version, account_size=None,
        effective_from=str(effective_from),
        effective_until=str(effective_until), server=server)
    info = competition_type_info(key)

    report: Dict[str, Any] = {
        "program": program,
        "account_type": key,
        "competition_type": key,
        "provider": provider,
        "login": login,
        "server": server_outcome,
        "policy_version": policy_version,
        "account_size": float(policy.account_size),
        "policy_fully_specified": policy.is_fully_specified,
        "policy_fully_resolved": policy.is_fully_resolved,
        "policy_missing_rules": policy.missing_rules(),
        "symbols": info["symbols"],
        "monitoring_only": True,
        "is_authorisation": False,
        "baseline": {"status": "pending_terminal_capture"},
        "dry_run": dry_run,
    }
    if dry_run:
        report["would"] = {
            "register_policy": policy.key,
            "create_account": f"{login}@{server}",
            "enroll_credentials": "login, password, server",
            "bind_program": f"{login} -> {program}",
            "challenge_state": "active",
            "managed_list": "append to competitions.json",
            "provision_profile_and_clearance": True,
        }
        return report

    _audit = _make_audit(audit, owner_user_id)

    # -- apply ---------------------------------------------------------
    # 1. Policy. A version that already exists is a re-run, not an
    #    error: skip it and report that it was already registered.
    try:
        policy_result = challenge.register_policy(policy)
        report["policy"] = policy_result
    except ValueError as exc:
        if "already registered" in str(exc):
            report["policy"] = {
                "registered": False, "already_registered": True,
                "key": policy.key, "policy_version": policy_version,
                "is_fully_specified": policy.is_fully_specified,
                "missing_rules": policy.missing_rules(),
            }
        else:
            raise
    _audit("account.mt5.register.policy", "ChallengePolicy", policy.key,
           {"provider": provider, "program": program,
            "policy_version": policy_version,
            "already_registered": bool(
                report["policy"].get("already_registered"))})

    # 2. Account row (upsert on the venue identity, plain kind first:
    #    never "challenge" before the binding exists).
    account = AccountRegistry(repo).register(
        venue=VENUE, venue_login=login, venue_server=server or "",
        owner_user_id=owner_user_id, provider=provider, program=program,
        binding_source=(
            f"accounts/mt5/register: {program} registration, "
            f"competition_type={key}"),
        display_name=f"{program} {login}")
    account_id = str(account.get("account_id") or "")
    report["account_id"] = account_id
    report["account"] = account
    _audit("account.register", "Account", account_id,
           {"venue": VENUE, "owner_user_id": owner_user_id,
            "provider": provider, "program": program,
            "server_status": server_outcome["status"]})

    # 3. Credentials. The vault reports the fields written, never the
    #    values; the password is never printed here or anywhere.
    _enroll_credentials(
        account=account, login=login, password=password,
        server=server, creds=creds, report=report, audit=_audit,
        account_id=account_id,
        extra_audit={"account_type": key}, registry=repo)

    # 3b. Profile (plan template, provider limits from the policy's
    #     known rules only) + empty clearance file (step 3).
    _provision_profile_and_clearance(
        login=login, server=server, account_type=key, plan=plan,
        session_start=str(effective_from),
        session_end=str(effective_until),
        limits_provider=_provider_limits_from_policy(policy),
        profiles_path=profiles_path, clearance_dir=clearance_dir,
        report=report, audit=_audit, account_id=account_id)

    # 4. Program binding (source is required: a binding is a claim).
    binding = challenge.bind_program(
        login, provider=provider, program=program, server=server or "",
        source=(f"accounts/mt5/register: {program} registration for "
                f"login {login}"))
    report["binding"] = {"bound": binding.get("bound"),
                         "program": binding.get("program"),
                         "in_force": binding.get("in_force")}
    _audit("account.challenge_binding.bind", "Account", account_id,
           {"provider": provider, "program": program,
            "source": "accounts/mt5/register"})

    # 5. Challenge state. ACTIVE -> ACTIVE is refused by the machine,
    #    so only transition when the account is not already ACTIVE.
    machine = challenge.machine(account_id)
    current = machine.state
    report["challenge_state_before"] = str(current.value)
    if current == ChallengeState.ACTIVE:
        report["challenge_state"] = {
            "applied": False, "already_active": True, "state": "active"}
    else:
        transition = challenge.transition(
            account_id, ChallengeState.ACTIVE,
            reason=(f"{program} registration: account onboarded for "
                    f"{provider}/{program}"),
            actor="accounts/mt5/register")
        report["challenge_state"] = transition
    _audit("challenge.state.changed", "ChallengeAccount", account_id,
           {"to": "active",
            "applied": bool(report["challenge_state"].get("applied")),
            "already_active": bool(
                report["challenge_state"].get("already_active"))})

    # 6. The Host's managed list, so the next Host cycle supervises
    #    this account's worker (monitoring for a Forex-only account;
    #    the engine stays the backend's own decision). A
    #    stored_unverified account is listed held down: no worker
    #    starts until a device re-verification flips the state (the
    #    Host also refuses the entry on the verification field
    #    itself, so a hand-edited enabled flag cannot bypass it).
    from scripts.register_competition import (
        _load_managed_list,
        _upsert_managed_entry,
    )

    verification_status = str(
        (report.get("verification_state") or {}).get("status") or "")
    worker_enabled = verification_status != "stored_unverified"
    competitions_path = (Path(competitions_file)
                         if competitions_file is not None
                         else DEFAULT_COMPETITIONS_FILE)
    managed = _load_managed_list(competitions_path)
    entry = {
        "account_id": account_id,
        "login": login,
        "server": server or "",
        "program": program,
        "competition_type": key,
        "terminal_path": "",
        "enabled": worker_enabled,
        "verification": verification_status,
    }
    action = _upsert_managed_entry(managed, entry, competitions_path)
    report["managed_list"] = {"file": str(competitions_path),
                              "action": action,
                              "account_id": account_id,
                              "enabled": worker_enabled,
                              "verification": verification_status}
    _audit("account.mt5.register.managed_list", "Account", account_id,
           {"file": str(competitions_path), "action": action,
            "enabled": worker_enabled,
            "verification": verification_status})

    report["ok"] = True
    return report
