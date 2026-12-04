"""Register a competition account: account row, credentials, policy,
program binding, challenge state, and the Host's managed list.

WHAT THIS IS
    The operator tool for the competition auto-registration bundle:
    when a new competition starts (a new month, a new Wednesday
    Clash, a new 24/7 cycle, a The5ers round), only the MT5 login
    and password change. This script
    takes those two plus the competition's data and performs the
    whole registration in one idempotent pass, so the operator never
    re-types the same policy numbers by hand.

    It is review-first, in the same pattern as
    operator_challenge_bundle.py: a dry-run is the default, and
    ``--apply`` is what writes. Re-running with the same login does
    not duplicate rows: the account registry upserts on the venue
    identity, credentials overwrite, the policy registration skips
    gracefully when the version already exists, the binding replaces,
    and the challenge-state transition is applied only when the
    machine is not already ACTIVE.

WHAT IT NEVER DOES
    It never grants live consent and never promotes a strategy.
    Registration is terms and bookkeeping, not authorisation: a
    Forex-only Wednesday Clash account registered here stays in
    monitoring until a Forex strategy is promoted through
    governance, and a monthly account trades only through the
    governed launch gate. Live consent remains a separate operator
    action, and the engine remains the backend's own decision.

    It never prints, logs, or stores the password. The password is
    read from stdin (piped or typed at a prompt) and held only long
    enough to hand it to the credential vault.

USAGE
    # Dry-run (default): build the policy and report what would happen.
    python -m scripts.register_competition \
        --program "December Clash" --login 1705779 \
        --competition-type monthly --account-size 100000 \
        --effective-from 2026-12-01T12:00+00:00 \
        --effective-until 2026-12-31T21:00+00:00 \
        --policy-version 2026-12-v1 < password.txt

    # Apply: register everything, then append the account to
    # competitions.json (the Host's managed list) so the Host picks
    # it up on its next cycle.
    python -m scripts.register_competition --apply ... < password.txt

    # Wednesday Clash (Forex-only, 24h; size from the published card --
    # $10,000 for the Nov 25 event, $100,000 for Dec 2):
    python -m scripts.register_competition --apply \
        --program "Wednesday Clash" --login 1705779 \
        --competition-type wednesday --account-size 10000 \
        --effective-from 2026-11-25T12:00 \
        --effective-until 2026-11-26T12:00 \
        --policy-version 2026-11-v1 < password.txt

    # The5ers (funded program, Forex-only, monitoring-only; the
    # window is open-ended, so no --effective-until; the provider
    # and server default to The5ers / FivePercentOnline-Experience):
    python -m scripts.register_competition --apply \
        --program "The5ers" --login 12652979 \
        --competition-type the5ers \
        --effective-from 2026-12-02T14:00 \
        --policy-version 2026-12-v1 < password.txt

    # 24/7 Clash cycle 1 (weekly; the policy version derives from
    # the cycle start date, so consecutive cycles never collide):
    python -m scripts.register_competition --apply \
        --program "24/7 Clash" --login <login-from-the-hub> \
        --competition-type 24/7 \
        --effective-from 2026-12-07T02:01 \
        --effective-until 2026-12-14T02:01 < password.txt

    The password is read from stdin. When stdin is a terminal the
    script prompts for it (no echo); when it is piped, the first
    line is the password. Nothing about the password is ever printed.
"""
from __future__ import annotations

import argparse
import getpass
import io
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_COMPETITIONS_FILE = REPO_ROOT / "competitions.json"

PROVIDER = "For Traders"
SERVER = "FTTrading-Server"
VENUE = "mt5"

#: The5ers MT5 server, as verified from the Hub registration of login
#: 12652979 (2026-12-03): exactly one server resolves for the
#: 'The5ers' hint. The policy builder stays broker-neutral (server
#: None); the server matters for the account row, the credentials,
#: and the program binding -- not for the policy.
THE5ERS_SERVER = "FivePercentOnline-Experience"


def _read_password() -> str:
    """The MT5 terminal password, from stdin, never echoed.

    Piped input: the first line. A terminal: a no-echo prompt.
    The value is held only long enough to hand it to the vault.
    """
    if sys.stdin.isatty():
        return getpass.getpass("MT5 terminal password: ")
    line = sys.stdin.readline()
    return (line or "").rstrip("\r\n")


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Register a competition account (dry-run by default).")
    parser.add_argument("--program", required=True,
                        help="the competition program, e.g. 'December Clash'")
    parser.add_argument("--login", required=True,
                        help="the MT5 login for the competition account")
    parser.add_argument("--server", default=None,
                        help="the MT5 server (default: per "
                             "competition type -- FTTrading-Server, "
                             "except The5ers: "
                             "FivePercentOnline-Experience)")
    parser.add_argument("--provider", default=None,
                        help="the provider running the competition "
                             "(default: per competition type -- For "
                             "Traders, except The5ers: The5ers)")
    parser.add_argument("--account-size", type=float, default=None,
                        help="explicit opening-balance override; when "
                             "omitted, monthly resolves from the November "
                             "template and Wednesday requires the size "
                             "from the published tournament card")
    parser.add_argument("--competition-type", default="monthly",
                        choices=_competition_type_choices(),
                        help="monthly (Forex + indices + crypto + "
                             "metal) | wednesday (Forex-only) | 24/7 "
                             "(weekly cycle, same terms as monthly) | "
                             "the5ers (funded program, Forex-only, "
                             "monitoring-only)")
    parser.add_argument("--effective-from", default=None,
                        help="the competition window start (ISO)")
    parser.add_argument("--effective-until", default=None,
                        help="the competition window end (ISO)")
    parser.add_argument("--policy-version", default=None,
                        help="the policy version, e.g. '2026-12-v1'")
    parser.add_argument("--terminal-path", default="",
                        help="the account's dedicated terminal path "
                             "(empty: the env default)")
    parser.add_argument("--owner", default=None,
                        help="the owner user id (default: the principal)")
    parser.add_argument("--competitions-file", default=None,
                        help="the managed-list file (default: "
                             "competitions.json in the repo root)")
    parser.add_argument("--apply", action="store_true",
                        help="write; without it, dry-run only")
    return parser.parse_args(argv)


def _competition_type_choices() -> tuple:
    """The competition types the policy module knows, in its order.

    The choices come from challenge.competition_policies, so the
    script can never drift from the policy builders again: the
    policy module has known four types since the 24/7 build,
    while this script still accepted only two.
    """
    from challenge.competition_policies import COMPETITION_TYPES

    return tuple(COMPETITION_TYPES)


def _resolve_provider_server(
        args: argparse.Namespace) -> tuple[str, str]:
    """The provider and server for this registration.

    An explicit --provider / --server always wins; otherwise the
    competition type decides. The For Traders types share one
    server; The5ers is a different provider on a different server
    -- the script used to default both to For Traders for every
    type, so a The5ers registration silently recorded the wrong
    server unless the operator remembered both flags.
    """
    from challenge.competition_policies import (
        COMPETITION_TYPES,
        THE5ERS_PROVIDER,
    )

    key = str(args.competition_type or "").strip().lower()
    if key not in COMPETITION_TYPES:
        raise SystemExit(
            f"unknown competition type {args.competition_type!r}; known "
            f"types are {sorted(COMPETITION_TYPES)}")
    if key == "the5ers":
        default_provider, default_server = (
            THE5ERS_PROVIDER, THE5ERS_SERVER)
    else:
        default_provider, default_server = PROVIDER, SERVER
    provider = str(args.provider or "").strip() or default_provider
    server = str(args.server or "").strip() or default_server
    return provider, server


def _resolve_policy_version(args: argparse.Namespace) -> str:
    """The policy version: an explicit --policy-version wins.

    Otherwise it derives from the window start: monthly and
    Wednesday take the month ("2026-12-v1"); a 24/7 cycle takes the
    cycle start DATE ("2026-12-07-v1") because the policy key
    carries no window (challenge/policy.py:593) and a monthly-shaped
    version would collide across cycles. The5ers with no window
    needs an explicit version: its window is open-ended, so no date
    can be derived from nothing.
    """
    if args.policy_version:
        return str(args.policy_version)
    start = str(args.effective_from or "").strip()
    if not start:
        raise SystemExit("--policy-version is required when "
                         "--effective-from is not given")
    if str(args.competition_type or "").strip().lower() == "24/7":
        if len(start) < 10:
            raise SystemExit("--effective-from must carry a date "
                             "(YYYY-MM-DD) for a 24/7 cycle version")
        return f"{start[:10]}-v1"
    return f"{start[:7]}-v1"


def _resolve_owner(explicit: Optional[str]) -> str:
    """The account's owner: the explicit id, or the principal.

    The identity map is memory-cached, so it is rehydrated first --
    a fresh process starts with an empty user map and would
    otherwise report no principal at all.
    """
    if explicit:
        return str(explicit).strip()
    from governance import identity as identity_mod

    identity_mod.identity.rehydrate()
    owner = identity_mod.identity.principal_user_id()
    if not owner:
        raise SystemExit(
            "no principal user resolves (IDENTITY_PRIMARY_EMAIL matches "
            "no user); pass --owner with the owner user id")
    return owner


def _load_managed_list(path: Path) -> Dict[str, Any]:
    """The managed list, or an empty one when the file is absent."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return {"version": 1, "accounts": []}
    if not isinstance(data, dict):
        raise SystemExit(f"{path} is not a JSON object")
    if not isinstance(data.get("accounts"), list):
        data["accounts"] = []
    return data


def _upsert_managed_entry(data: Dict[str, Any], entry: Dict[str, Any],
                          path: Path) -> str:
    """Add or replace one entry in the managed list, and save it.

    Returns "added" or "updated". The Host reads this file every
    cycle, so a registration here is picked up without a restart.
    """
    accounts = data["accounts"]
    for i, existing in enumerate(accounts):
        if not isinstance(existing, dict):
            continue
        if str(existing.get("account_id") or "") == entry["account_id"]:
            accounts[i] = entry
            action = "updated"
            break
    else:
        accounts.append(entry)
        action = "added"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)
    return action


def register(args: argparse.Namespace, password: str, *,
             challenge: Any = None, repo: Any = None,
             creds: Any = None) -> Dict[str, Any]:
    """Perform one registration. Returns the report (no password).

    ``challenge`` / ``repo`` / ``creds`` are seams for the tests:
    the production path constructs the real services (the app's
    durable store and the DPAPI vault) when they are omitted.
    """
    from accounts.registry import CredentialService
    from challenge.competition_policies import (
        build_policy,
        competition_type_info,
    )
    from challenge.service import challenge_service as _challenge_service
    from challenge.state_machine import ChallengeState
    from persistence.repositories_accounts import AccountRegistryRepository

    challenge = challenge if challenge is not None else _challenge_service
    repo = repo if repo is not None else AccountRegistryRepository()
    creds = creds if creds is not None else CredentialService()

    info = competition_type_info(args.competition_type)
    key = str(args.competition_type or "").strip().lower()
    provider, server = _resolve_provider_server(args)
    # The size is dynamic per competition, never a hardcoded default:
    # --account-size is an explicit override; otherwise the monthly
    # builder takes the November template's size and the Wednesday
    # builder requires the size from the published tournament card
    # (it refuses rather than defaulting).
    account_size = (float(args.account_size)
                    if args.account_size is not None else None)
    policy_version = _resolve_policy_version(args)
    if not args.effective_from:
        raise SystemExit("--effective-from is required (the "
                         "competition window start)")
    if not args.effective_until and key != "the5ers":
        raise SystemExit("--effective-until is required (the "
                         "competition window end); only the5ers is "
                         "open-ended")

    # Build the policy FIRST: a bad policy fails before anything is
    # written, and the dry-run reports exactly what is missing.
    policy = build_policy(
        challenge, competition_type=args.competition_type,
        program=args.program, policy_version=policy_version,
        account_size=account_size, effective_from=args.effective_from,
        effective_until=args.effective_until, server=server)

    # one_position_only_required is report-only: the The5ers account
    # needs the one-position guard (Phase C gate 3), but this script
    # never writes a risk policy -- the operator applies the flag
    # through the risk-policy path after registration.
    report: Dict[str, Any] = {
        "program": args.program,
        "competition_type": args.competition_type,
        "login": args.login,
        "server": server,
        "provider": provider,
        "one_position_only_required": key == "the5ers",
        "account_size": float(policy.account_size),
        "policy_version": policy_version,
        "policy_fully_specified": policy.is_fully_specified,
        "policy_fully_resolved": policy.is_fully_resolved,
        "policy_missing_rules": policy.missing_rules(),
        "symbols": info["symbols"],
        "dry_run": not args.apply,
    }
    if not args.apply:
        report["would"] = {
            "register_policy": policy.key,
            "create_account": f"{args.login}@{server}",
            "enroll_credentials": "login, password, server",
            "bind_program": f"{args.login} -> {args.program}",
            "challenge_state": "active",
            "managed_list": "append to competitions.json",
        }
        if key == "the5ers":
            report["would"]["risk_policy_flag"] = (
                "one_position_only=true (Phase C gate 3; applied "
                "separately via the risk-policy path, never by "
                "this script)")
        return report

    # The owner is only needed when a row is actually created.
    owner = _resolve_owner(args.owner)
    report["owner_user_id"] = owner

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

    # 2. Account row (upsert on the venue identity).
    row = repo.register(
        venue=VENUE, venue_login=str(args.login), venue_server=server,
        owner_user_id=owner, provider=provider, program=args.program,
        binding_source=(
            f"register_competition.py: {args.program} registration, "
            f"competition_type={args.competition_type}"),
        display_name=f"{provider} {args.login} - {args.program}")
    account_id = str(row.get("account_id") or "")
    report["account_id"] = account_id

    # 3. Credentials. The vault reports the fields written, never
    #    the values; the password is never printed here or anywhere.
    cred_result = creds.set_credentials(
        VENUE, account_id,
        {"login": str(args.login), "password": password,
         "server": server})
    report["credentials"] = cred_result

    # 4. Program binding (source is required: a binding is a claim).
    binding = challenge.bind_program(
        args.login, provider=provider, program=args.program,
        server=server,
        source=(
            f"register_competition.py: {args.program} registration for "
            f"login {args.login}"))
    report["binding"] = {"bound": binding.get("bound"),
                         "program": binding.get("program"),
                         "in_force": binding.get("in_force")}

    # 5. Challenge state. ACTIVE -> ACTIVE is refused by the machine,
    #    so only transition when the account is not already ACTIVE.
    machine = challenge.machine(account_id)
    current = machine.state
    report["challenge_state_before"] = str(current.value)
    if current == ChallengeState.ACTIVE:
        report["challenge_state"] = {
            "applied": False, "already_active": True,
            "state": "active"}
    else:
        transition = challenge.transition(
            account_id, ChallengeState.ACTIVE,
            reason=(f"{args.program} registration: account onboarded "
                    f"for {provider}/{args.program}"),
            actor="register_competition")
        report["challenge_state"] = transition

    # 6. The Host's managed list, so the next Host cycle supervises
    #    this account's worker (monitoring for a Forex-only account;
    #    the engine stays the backend's own decision).
    competitions_path = (Path(args.competitions_file)
                         if args.competitions_file
                         else DEFAULT_COMPETITIONS_FILE)
    managed = _load_managed_list(competitions_path)
    entry = {
        "account_id": account_id,
        "login": str(args.login),
        "server": server,
        "program": args.program,
        "competition_type": args.competition_type,
        "terminal_path": str(args.terminal_path or ""),
        "enabled": True,
    }
    action = _upsert_managed_entry(managed, entry, competitions_path)
    report["managed_list"] = {"file": str(competitions_path),
                              "action": action,
                              "account_id": account_id}
    return report


def main(argv: Optional[List[str]] = None) -> int:
    # Reconfigure stdout for the Windows console (cp1252) only when
    # run as a CLI. Doing it at import time would replace the
    # importing process's stdout -- including pytest's capture.
    if sys.stdout is not None:
        try:
            sys.stdout = io.TextIOWrapper(
                sys.stdout.buffer, encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = _parse_args(argv)
    password = _read_password()
    if not password:
        print("REFUSING: no password was given on stdin; nothing "
              "registered.")
        return 1
    try:
        report = register(args, password)
    except SystemExit as exc:
        print(f"REFUSING: {exc}")
        return 1
    except ValueError as exc:
        print(f"REFUSING: {exc}")
        return 1

    print(f"program            : {report['program']} "
          f"({report['competition_type']})")
    print(f"login              : {report['login']}@{report['server']}")
    print(f"account size       : {report['account_size']:g}")
    print(f"symbols            : "
          f"{', '.join(report['symbols']) or '(none allow-listed)'}")
    print(f"policy             : {report['policy_version']} "
          f"fully_specified={report['policy_fully_specified']} "
          f"fully_resolved={report['policy_fully_resolved']}")
    print(f"policy missing     : {report['policy_missing_rules'] or 'none'}")
    if report.get("one_position_only_required"):
        print("one-position guard : REQUIRED (Phase C gate 3) -- apply "
              "via the risk-policy path; this script never sets it")
    if report["dry_run"]:
        print("DRY-RUN: nothing written. Re-run with --apply to "
              "register.")
        for key, value in report["would"].items():
            print(f"  would {key}: {value}")
        return 0
    policy = report.get("policy") or {}
    if policy.get("already_registered"):
        print("policy             : already registered (re-run)")
    else:
        print(f"policy             : registered "
              f"{policy.get('policy_version')}")
    print(f"account_id         : {report['account_id']}")
    print(f"credentials        : "
          f"{', '.join(report['credentials'].get('fields', []))} "
          f"(complete={report['credentials'].get('complete')})")
    print(f"binding            : {report['binding'].get('program')} "
          f"in_force={report['binding'].get('in_force')}")
    state = report.get("challenge_state") or {}
    if state.get("already_active"):
        print("challenge state    : already active (re-run)")
    else:
        print(f"challenge state    : {state.get('state')} "
              f"(applied={state.get('applied')})")
    managed = report.get("managed_list") or {}
    print(f"managed list       : {managed.get('action')} "
          f"in {managed.get('file')}")
    print("Registered. The Host picks the account up on its next "
          "cycle. Live consent and strategy promotion remain separate "
          "operator actions; this registration grants neither.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
