"""Orchestrated MT5 registration for the website form.

``POST /accounts/mt5/register`` is one call from the browser carrying only
``{login, password, competition_type, effective_from, effective_until}``.
This module performs the whole registration on the server, reusing the
same services `scripts/register_competition.py` and the individual API
routes use, in the same order:

    policy (from the server-side template) -> registry upsert (plain
    kind first, never "challenge" before binding) -> vault credential
    enrolment with the MT5 identity probe -> program binding with a
    sourced source string -> challenge state ACTIVE (only when not
    already ACTIVE) -> the Host's managed list (`competitions.json`)
    -> audit of every step.

The browser never supplies the server, the provider, the program, the
policy version, or the size: the server derives them from the
competition type and the server-side templates, so a caller cannot
steer a registration at a policy it chose.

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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from challenge.competition_policies import (
    COMPETITION_TYPES,
    build_policy,
    competition_type_info,
)

PROVIDER_FOR_TRADERS = "For Traders"
SERVER_FOR_TRADERS = "FTTrading-Server"
WEDNESDAY_PROGRAM = "Wednesday Clash"
VENUE = "mt5"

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


def register_mt5_account(
    *, login: str, password: str, competition_type: str = "monthly",
    effective_from: Optional[str] = None,
    effective_until: Optional[str] = None,
    owner_user_id: str, challenge: Any = None, registry: Any = None,
    creds: Any = None, competitions_file: Optional[Path] = None,
    audit: Optional[Callable[..., None]] = None,
    dry_run: bool = False) -> Dict[str, Any]:
    """Perform one orchestrated MT5 registration. Returns the report.

    The password is held only long enough to hand it to the vault; it
    never appears in the returned report, in an audit row, or in an
    error. ``challenge`` / ``registry`` / ``creds`` are seams for the
    tests: the production path constructs the real services when they
    are omitted. With ``dry_run`` nothing is written; the report says
    what would happen.
    """
    from accounts.live_authorization import (
        LiveAuthorizationError,
        verify_mt5_credentials,
    )
    from accounts.registry import AccountRegistry, CredentialService
    from challenge.service import challenge_service as _challenge_service
    from challenge.state_machine import ChallengeState
    from persistence.repositories_accounts import AccountRegistryRepository

    challenge = challenge if challenge is not None else _challenge_service
    repo = registry if registry is not None else AccountRegistryRepository()
    creds = creds if creds is not None else CredentialService()

    key = str(competition_type or "").strip().lower() or "monthly"
    if key not in COMPETITION_TYPES:
        raise ValueError(
            f"unknown competition type {competition_type!r}; known types "
            f"are {sorted(COMPETITION_TYPES)}")
    login = str(login or "").strip()
    if not login:
        raise ValueError("an MT5 login is required")
    if not str(password or ""):
        raise ValueError("an MT5 password is required")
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
        }
        return report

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
    verified: Optional[bool] = None
    credential_values = {"login": login, "password": password,
                         "server": server}
    verified = True
    try:
        verify_mt5_credentials(account, credential_values)
    except LiveAuthorizationError as exc:
        if exc.code != "mt5_identity_probe_disabled":
            raise
        # The probe is switched off by configuration: store the
        # credentials unverified (the onboarding scan's degraded
        # mode, applied to enrolment) instead of refusing with a
        # 503 that reads as a server fault and deadlocks setup.
        verified = False
    cred_result = creds.set_credentials(
        VENUE, account_id, credential_values)
    report["credentials"] = {**cred_result, "stored": True}
    report["verification"] = (
        "verified" if verified else "stored_unverified_probe_disabled")
    _audit("account.credentials.set", "Account", account_id,
           {"venue": VENUE,
            "fields": list(report["credentials"].get("fields") or []),
            "verified": verified,
            "stored": bool(report["credentials"].get("stored"))})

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
    #    the engine stays the backend's own decision).
    from scripts.register_competition import (
        _load_managed_list,
        _upsert_managed_entry,
    )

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
        "enabled": True,
    }
    action = _upsert_managed_entry(managed, entry, competitions_path)
    report["managed_list"] = {"file": str(competitions_path),
                              "action": action,
                              "account_id": account_id,
                              "enabled": True}
    _audit("account.mt5.register.managed_list", "Account", account_id,
           {"file": str(competitions_path), "action": action,
            "enabled": True})

    report["ok"] = True
    return report
