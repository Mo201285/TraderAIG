"""Profile + clearance provisioning at MT5 linking (unification step 3).

Design §6 steps 4-5: linking an account creates, in the same step,

- the **account profile** in the one registry file
  (``config/account_profiles.json``), from the plan template: the
  standing owner limits (1% per trade / 3% daily / 10% trailing DD --
  the caps every plan shares; a profile may be stricter, never
  looser), the default sizing base, advisory execution and a
  monitoring-only session. No separate manual setup outside the form.
- an **empty clearance file** (``config/clearance/<slug>.json``) in
  the unified clearance schema, ``cleared: []`` -- "no strategy
  cleared yet". Clearance adoption stays a later governance decision,
  but the file exists from day one, so no recommendation and no
  execution can bypass it and no account is file-less.

Idempotent and never destructive: an existing profile is kept as the
operator left it (only a missing ``cleared_file`` pointer is filled),
and an existing clearance file is never overwritten -- governance may
have adopted entries into it. A profile name already bound to a
different login/server is a collision and refuses loudly.

The legacy migration (design §7) tags pre-step-2 rows with the
explicit ``unknown`` verification state (never silently verified,
never retroactively blocked -- only ``stored_unverified`` blocks) and
fills any missing profile/clearance, one audited pass, dry-run first.

Monitoring-only is preserved: provisioning grants no live consent,
binds no strategy, and starts no worker.

Source-of-truth note (2026-12-23 repair): an empty
``config/clearance/<slug>.json`` means only "no clearance adopted
through this provisioning path yet". It is NOT the December/CEX
clearance source and must never be read as one: effective clearance
is the lab-registry stage minus active ``config/governance_blocks``
blocks (``operations.live_engine.promotion_cleared_strategies``),
mirrored for the record in ``files/december-competition/
cleared_strategies.json`` and the CEX file, indexed read-only by
``operations/clearance_index.py``. ``account_strategy_bindings``
(empty) is a permission seam, likewise not a clearance source.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
#: `TRADERAIG_ACCOUNT_PROFILES_PATH` overrides the registry location
#: (same knob shape as `TRADERAIG_DB_PATH`, read at call time) so tests
#: provisioning through the unified entry never write the live
#: `config/` registry; the clearance dir follows as its sibling.
DEFAULT_PROFILES_PATH = REPO_ROOT / "config" / "account_profiles.json"
DEFAULT_CLEARANCE_DIR = REPO_ROOT / "config" / "clearance"

#: The plan template every linked account starts from. The standing
#: owner limits are plan-independent caps (operations/account_profile
#: OWNER_LIMITS); the plan name is recorded in the report/audit, not
#: invented into the profile schema, which has no plan field.
PLAN_TEMPLATE = "standing_owner_limits"

_SLUG_RE = re.compile(r"[^a-z0-9]+")


class ProvisioningError(ValueError):
    """Provisioning refused; the message names why. Registration
    surfaces it as a 400 and a re-POST completes the missing half
    (every step here is idempotent)."""


def _slug(value: Any) -> str:
    return _SLUG_RE.sub("-", str(value or "").strip().lower()).strip("-")


def profile_name_for(login: str, server: str) -> str:
    """The registry key for a linked MT5 account: login + server, so
    the same login at two brokers is two profiles, never one."""
    return f"mt5-{_slug(login)}-{_slug(server)}"


def clearance_filename_for(login: str, server: str) -> str:
    return f"{profile_name_for(login, server)}.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def _load_profiles_document(path: Path) -> Dict[str, Any]:
    """The registry document, or a fresh one when the file is absent.

    A corrupt or wrong-version file refuses: provisioning must never
    silently replace the operator's profile registry.
    """
    if not path.exists():
        return {"version": 1, "profiles": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProvisioningError(
            f"profile registry {path} is unreadable/corrupt: {exc}"
        ) from exc
    if not isinstance(data, dict) or data.get("version") != 1 \
            or not isinstance(data.get("profiles"), dict):
        raise ProvisioningError(
            f"profile registry {path} is not a version-1 "
            "{'profiles': {...}} document; refusing to rewrite it")
    return data


def _empty_clearance(login: str, server: str) -> Dict[str, Any]:
    """The day-one clearance document: schema-valid, clears nothing."""
    return {
        "account": str(login),
        "venue": "mt5",
        "server": str(server),
        "cleared": [],
        "updated_at": _now_iso(),
    }


def _profile_entry(*, login: str, server: str, cleared_file: str,
                   session_start: str,
                   session_end: Optional[str],
                   limits_provider: Optional[Dict[str, Any]],
                   ) -> Dict[str, Any]:
    from operations.account_profile import (
        DEFAULT_SIZING_BASE,
        OWNER_LIMITS,
    )

    return {
        "venue": "mt5",
        "server": str(server),
        "login": str(login),
        "symbols_offered": None,
        # Advisory + monitoring-only: linking never arms execution.
        # Auto execution is a later governed step (consent + clearance).
        "execution_mode": "advisory",
        "limits_provider": limits_provider,
        "limits_owner": dict(OWNER_LIMITS),
        "sizing_base": dict(DEFAULT_SIZING_BASE),
        "cleared_file": cleared_file,
        "session": {"mode": "monitoring-only",
                    "start": session_start, "end": session_end},
        "competition_id": None,
        "exchange": None,
        "mode": None,
        "credentials_ref": None,
        "market_type": None,
        "symbols": None,
        "fees": None,
        "contract": None,
    }


def ensure_profile_and_clearance(
    *, login: str, server: str, account_type: str = "",
    plan: str = "",
    session_start: Optional[str] = None,
    session_end: Optional[str] = None,
    limits_provider: Optional[Dict[str, Any]] = None,
    profiles_path: Optional[Path] = None,
    clearance_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Create (or complete) the profile + empty clearance for one
    linked MT5 account. Returns the provisioning report.

    Existing profile/clearance content is preserved; only the missing
    half is created and a missing ``cleared_file`` pointer is filled.
    The constructed profile must pass the profile validator before
    the registry file is written.
    """
    login = str(login or "").strip()
    server = str(server or "").strip()
    if not login or not server:
        raise ProvisioningError(
            "provisioning needs the account login and server")
    profiles_file = (Path(profiles_path) if profiles_path is not None
                     else Path(os.getenv(
                         "TRADERAIG_ACCOUNT_PROFILES_PATH") or
                         DEFAULT_PROFILES_PATH))
    clearance_root = (Path(clearance_dir) if clearance_dir is not None
                      else profiles_file.parent / "clearance")
    name = profile_name_for(login, server)
    clearance_path = clearance_root / clearance_filename_for(login, server)
    # The profile points at the clearance file relative to the
    # registry file's directory -- the resolution the profile
    # validator and the evaluator already use.
    try:
        cleared_ref = str(
            clearance_path.resolve().relative_to(
                profiles_file.parent.resolve()))
    except ValueError:
        cleared_ref = str(clearance_path)

    report: Dict[str, Any] = {
        "profile_name": name,
        "profiles_file": str(profiles_file),
        "clearance_file": str(clearance_path),
        "cleared_file_ref": cleared_ref,
        "plan": str(plan or ""),
        "plan_template": PLAN_TEMPLATE,
        "account_type": str(account_type or ""),
        "monitoring_only": True,
        "is_authorisation": False,
    }

    # 1. Clearance file: create empty, never overwrite an existing
    #    one (governance may have adopted entries into it). An
    #    existing file that fails the unified schema refuses loudly
    #    instead of being silently replaced.
    if clearance_path.exists():
        from operations.recommendation_schema import load_clearance_file

        try:
            document, _notes = load_clearance_file(clearance_path)
        except Exception as exc:  # ClearanceFileError, named in text
            raise ProvisioningError(
                f"existing clearance file {clearance_path} is not "
                f"usable: {exc}") from exc
        if str(document.get("account") or "") != login \
                or str(document.get("server") or "") != server:
            raise ProvisioningError(
                f"clearance file {clearance_path} belongs to "
                f"{document.get('account')!r}@"
                f"{document.get('server')!r}, not {login!r}@{server!r}")
        report["clearance"] = {
            "action": "existing",
            "cleared_count": len(document.get("cleared") or []),
        }
    else:
        _atomic_write_json(clearance_path,
                           _empty_clearance(login, server))
        report["clearance"] = {"action": "created_empty",
                               "cleared_count": 0}

    # 2. Profile entry in the one registry file.
    document = _load_profiles_document(profiles_file)
    profiles = document["profiles"]
    existing = profiles.get(name)
    if existing is not None:
        if not isinstance(existing, dict):
            raise ProvisioningError(
                f"profile {name!r} in {profiles_file} is not an object")
        if str(existing.get("login") or "") != login \
                or str(existing.get("server") or "") != server:
            raise ProvisioningError(
                f"profile {name!r} already belongs to "
                f"{existing.get('login')!r}@"
                f"{existing.get('server')!r}, not {login!r}@{server!r}")
        if not str(existing.get("cleared_file") or "").strip():
            existing["cleared_file"] = cleared_ref
            _atomic_write_json(profiles_file, document)
            report["profile"] = {"action": "completed_cleared_file"}
        else:
            report["profile"] = {"action": "existing"}
        return report

    entry = _profile_entry(
        login=login, server=server, cleared_file=cleared_ref,
        session_start=str(session_start or _now_iso()),
        session_end=session_end, limits_provider=limits_provider)
    # The constructed profile must validate before it is written:
    # a profile the loop would refuse is a provisioning bug, named
    # here instead of discovered at evaluation time.
    from operations.account_profile import AccountProfile

    result = AccountProfile.from_dict(entry, name).validate(
        base_dir=profiles_file.parent)
    if not result.ok:
        raise ProvisioningError(
            "constructed profile failed validation: "
            + "; ".join(f"{r.code}: {r.message}" for r in result.reasons))
    profiles[name] = entry
    _atomic_write_json(profiles_file, document)
    report["profile"] = {"action": "created",
                         "validation_unknowns": list(result.unknowns)}
    return report


def migrate_legacy_accounts(
    repo: Any, *, profiles_path: Optional[Path] = None,
    clearance_dir: Optional[Path] = None,
    audit: Optional[Callable[..., None]] = None,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """One audited migration pass over the existing MT5 accounts.

    Per account (design §7): a row with no declared verification
    state is tagged ``unknown`` (explicit, never verified, never
    blocked), and a missing profile/clearance is completed. Existing
    profiles, clearance entries and declared states are untouched.
    ``dry_run`` (the default) reports what would happen and writes
    nothing. One account's failure is reported, not fatal to the pass.
    """
    from accounts import verification as verification_state

    rows = repo.list_all() if hasattr(repo, "list_all") else []
    report: Dict[str, Any] = {"dry_run": dry_run, "accounts": [],
                              "tagged_unknown": 0, "provisioned": 0,
                              "errors": 0}
    for row in rows:
        if not isinstance(row, dict) or row.get("venue") != "mt5":
            continue
        login = str(row.get("venue_login") or "")
        server = str(row.get("venue_server") or "")
        account_id = str(row.get("account_id") or "")
        entry: Dict[str, Any] = {"account_id": account_id,
                                 "login": login, "server": server}
        report["accounts"].append(entry)
        if not login or not server:
            entry["error"] = "missing login/server; left untouched"
            report["errors"] += 1
            continue
        try:
            status = verification_state.status_of(row)
            entry["verification_before"] = status or "legacy_undeclared"
            if not status:
                entry["verification_action"] = "tag_unknown"
                if not dry_run:
                    record = {
                        "schema": 1,
                        "status": "unknown",
                        "reason": "legacy_pre_verification_state",
                        "verified_at": None,
                        "terminal_identity": "",
                        "account_environment": None,
                        "declared_at": _now_iso(),
                    }
                    entry["verification_persisted"] = \
                        verification_state.persist(
                            repo, account_id, record)
                report["tagged_unknown"] += 1
            else:
                entry["verification_action"] = "kept"
            if dry_run:
                entry["provisioning"] = {
                    "action": "would_ensure_profile_and_clearance",
                    "profile_name": profile_name_for(login, server)}
            else:
                entry["provisioning"] = ensure_profile_and_clearance(
                    login=login, server=server,
                    account_type="legacy_migration",
                    profiles_path=profiles_path,
                    clearance_dir=clearance_dir)
                report["provisioned"] += 1
            if audit is not None and not dry_run:
                audit("account.legacy_migration", "Account", account_id,
                      {"login": login, "server": server,
                       "verification_action":
                           entry["verification_action"],
                       "profile_action": (
                           (entry.get("provisioning") or {})
                           .get("profile") or {}).get("action"),
                       "clearance_action": (
                           (entry.get("provisioning") or {})
                           .get("clearance") or {}).get("action")})
        except Exception as exc:  # noqa: BLE001 - reported per account
            entry["error"] = f"{type(exc).__name__}: {exc}"
            report["errors"] += 1
    return report
