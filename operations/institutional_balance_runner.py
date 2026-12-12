"""All-accounts runner for the institutional-balance shadow layer.

This is the weekly measurement driver for
``operations.institutional_balance``.  It discovers every account scope
from three layers -- the durable account registry, the account-profile
registry, and adopted clearance-file scopes -- deduplicates them by
scope key, reads each account's risk inputs through a read-only adapter
chosen by connection/venue type, and runs one shadow/propose-only pass
per account.  A future registration therefore enters the measurement by
construction; there is no hardcoded account list to update.

Nothing here can change a live size, place or modify an order, grant
consent, move a registry stage, or edit clearance.  The allocator's
bounded authority remains inactive on every plan; owner plan and
entitlements are read only so the attachment can state eligibility
accurately.  Unknown equity/drawdown/daily-loss values stay unknown
(``None``) and fail closed with named reasons -- never zero-filled.

Future scheduled-task invocation (the .bat itself is created under a
separate scheduling decision, not by this module)::

    cd /d C:\\projac\\TraderAIG
    .venv\\Scripts\\python.exe ^
        -m operations.institutional_balance_runner ^
        --root C:\\projac\\TraderAIG ^
        --artifact-root logs\\institutional_balance_shadow ^
        >> logs\\institutional_balance_shadow_task.log 2>&1

Output is one JSON verdict line per discovered account plus one JSON
summary line.  Exit code is 0 when discovery completed and every scope
produced a verdict (expected fail-closed verdicts included), and 2 only
for a global discovery/input failure or an artifact/proposal write
failure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple)

from operations.institutional_balance import (
    attachment_for_account,
    normalize_venue,
    record_decay_lessons as _record_decay_lessons,
    run_shadow_for_account,
    write_shadow_artifacts,
)

__all__ = [
    "discover_scopes",
    "latest_successful_allocation",
    "derive_risk_inputs",
    "classify_adapter",
    "collect_live_inputs",
    "run_all_accounts",
    "main",
]

SCHEMA = "institutional_balance_shadow_runner.v1"
REPO_ROOT = Path(__file__).resolve().parents[1]
WORKER_TIMEOUT_SECONDS = 60.0


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _text(value: Any) -> str:
    return str(value or "").strip()


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_time(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            moment = datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, str) and value.strip():
        try:
            moment = datetime.fromisoformat(
                value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _now(value: Any = None) -> datetime:
    return _parse_time(value) or datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def _safe_scope_dir(scope: str) -> str:
    """Artifact directory name for a scope, unable to escape the root."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", scope).strip("._")
    if not cleaned:
        cleaned = "scope"
    if cleaned != scope:
        digest = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:8]
        cleaned = f"{cleaned}-{digest}"
    return cleaned


def _profile_value(profile: Any, field: str) -> Any:
    if isinstance(profile, dict):
        return profile.get(field)
    return getattr(profile, field, None)


def _profile_dict(profile: Any) -> Dict[str, Any]:
    if isinstance(profile, dict):
        return dict(profile)
    fields = (
        "venue", "server", "login", "execution_mode", "cleared_file",
        "exchange", "mode", "credentials_ref", "market_type", "session",
    )
    return {field: getattr(profile, field, None) for field in fields}


# ---------------------------------------------------------------------------
# Discovery: registry union profiles union clearance scopes
# ---------------------------------------------------------------------------

def _new_scope(scope: str) -> Dict[str, Any]:
    return {
        "scope": scope,
        "sources": [],
        "registry_account_id": None,
        "owner_user_id": None,
        "venue": None,
        "venue_unified": None,
        "venue_server": None,
        "status": None,
        "display_name": None,
        "execution_mode": None,
        "profile_name": None,
        "profile": None,
        "connections": [],
        "connection_kinds": [],
        "connection_error": None,
        "notes": [],
        "_profile_obj": None,
    }


def _merge_scope(
    scopes: Dict[str, Dict[str, Any]],
    scope: Any,
    source: str,
    *,
    venue: Any = None,
    venue_server: Any = None,
    registry_account_id: Any = None,
    owner_user_id: Any = None,
    status: Any = None,
    display_name: Any = None,
    execution_mode: Any = None,
    profile_name: Any = None,
    profile: Any = None,
) -> Optional[Dict[str, Any]]:
    key = _text(scope)
    if not key:
        return None
    row = scopes.setdefault(key, _new_scope(key))
    if source not in row["sources"]:
        row["sources"].append(source)

    # Venue precedence is the order callers merge in: durable registry,
    # then profile, then clearance.  A later layer may fill a missing
    # venue but never silently re-home an account to another venue.
    unified = normalize_venue(venue)
    if venue and row.get("venue") in (None, ""):
        row["venue"] = venue
        row["venue_unified"] = unified
    elif unified and row.get("venue_unified") not in (None, unified):
        note = (
            f"venue_conflict:{source}:{venue}!={row.get('venue')}")
        if note not in row["notes"]:
            row["notes"].append(note)

    for field, value in (
        ("venue_server", venue_server),
        ("registry_account_id", registry_account_id),
        ("owner_user_id", owner_user_id),
        ("status", status),
        ("display_name", display_name),
        ("execution_mode", execution_mode),
        ("profile_name", profile_name),
    ):
        if value not in (None, "") and row.get(field) in (None, ""):
            row[field] = value
    if profile is not None and row.get("profile") is None:
        row["profile"] = _profile_dict(profile)
        row["_profile_obj"] = profile
    return row


def _clearance_files(index: Any) -> List[Any]:
    if index is None:
        return []
    if isinstance(index, dict):
        return list(index.get("files") or [])
    return list(getattr(index, "files", None) or [])


def _clearance_entries(index: Any) -> List[Dict[str, Any]]:
    if index is None:
        return []
    if isinstance(index, dict):
        active = index.get("active_entries") or []
        revoked = index.get("revoked_entries") or []
    else:
        active = getattr(index, "active_entries", None) or []
        revoked = getattr(index, "revoked_entries", None) or []
    return [dict(e) for e in list(active) + list(revoked)
            if isinstance(e, dict)]


def _discover_with_issues(
    registry_accounts: Optional[Sequence[Dict[str, Any]]] = None,
    profiles: Optional[Dict[str, Any]] = None,
    clearance_index: Any = None,
    *,
    connections_by_account: Optional[
        Dict[str, Sequence[Dict[str, Any]]]] = None,
    connection_errors: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    scopes: Dict[str, Dict[str, Any]] = {}
    issues: List[str] = []

    for account in registry_accounts or ():
        if not isinstance(account, dict):
            issues.append("discovery_registry_row_not_object")
            continue
        scope = _text(account.get("venue_login"))
        if not scope:
            issues.append("discovery_registry_row_without_venue_login")
            continue
        _merge_scope(
            scopes, scope, "account_registry",
            venue=account.get("venue"),
            venue_server=account.get("venue_server"),
            registry_account_id=account.get("account_id"),
            owner_user_id=account.get("owner_user_id"),
            status=account.get("status"),
            display_name=account.get("display_name"),
        )

    for name, profile in (profiles or {}).items():
        scope = _text(name)
        if not scope:
            issues.append("discovery_profile_without_name")
            continue
        _merge_scope(
            scopes, scope, "account_profiles",
            venue=_profile_value(profile, "venue"),
            venue_server=_profile_value(profile, "server"),
            execution_mode=_profile_value(profile, "execution_mode"),
            profile_name=scope,
            profile=profile,
        )

    for file_result in _clearance_files(clearance_index):
        if isinstance(file_result, dict):
            accounts = file_result.get("accounts") or (
                [file_result.get("account")]
                if file_result.get("account") else [])
            venue = file_result.get("venue")
            server = file_result.get("server")
        else:
            accounts = getattr(file_result, "accounts", None) or (
                [getattr(file_result, "account", None)]
                if getattr(file_result, "account", None) else [])
            venue = getattr(file_result, "venue", None)
            server = getattr(file_result, "server", None)
        for scope in accounts or ():
            if not _text(scope):
                issues.append("discovery_clearance_scope_blank")
                continue
            _merge_scope(
                scopes, scope, "clearance_index",
                venue=venue, venue_server=server)

    # Entry annotations are a second clearance witness if a file result
    # ever lacks account metadata; merging is idempotent by scope key.
    for entry in _clearance_entries(clearance_index):
        accounts = entry.get("_accounts") or entry.get("accounts") or (
            [entry.get("_account") or entry.get("account")]
            if entry.get("_account") or entry.get("account") else [])
        for scope in accounts or ():
            if _text(scope):
                _merge_scope(
                    scopes, scope, "clearance_index",
                    venue=entry.get("_venue") or entry.get("venue"),
                    venue_server=entry.get("_server") or entry.get("server"))

    connections_by_account = connections_by_account or {}
    connection_errors = connection_errors or {}
    for row in scopes.values():
        registry_id = _text(row.get("registry_account_id"))
        if not registry_id:
            continue
        connections = [
            dict(item) for item in
            connections_by_account.get(registry_id, ()) or ()
            if isinstance(item, dict)
        ]
        row["connections"] = connections
        row["connection_kinds"] = sorted({
            _text(item.get("connection_kind"))
            for item in connections if _text(item.get("connection_kind"))
        })
        if registry_id in connection_errors:
            row["connection_error"] = connection_errors[registry_id]
    return scopes, issues


def discover_scopes(
    registry_accounts: Optional[Sequence[Dict[str, Any]]] = None,
    profiles: Optional[Dict[str, Any]] = None,
    clearance_index: Any = None,
    *,
    connections_by_account: Optional[
        Dict[str, Sequence[Dict[str, Any]]]] = None,
    connection_errors: Optional[Dict[str, str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Discover account scopes from all three layers, deduped by scope.

    The scope key is the venue login / profile id used by clearance and
    outcome rows.  A registry UUID is retained separately as
    ``registry_account_id`` and never substituted for the scope key.
    """
    scopes, _issues = _discover_with_issues(
        registry_accounts, profiles, clearance_index,
        connections_by_account=connections_by_account,
        connection_errors=connection_errors)
    return scopes


# ---------------------------------------------------------------------------
# Previous successful allocation + risk-input derivation
# ---------------------------------------------------------------------------

def latest_successful_allocation(
    artifact_root: Any,
    scope: str,
    *,
    now: Any = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Latest successful shadow allocation for one scope.

    Fail-closed artifacts never replace the last success: only
    ``ok is True`` decisions for this exact scope, dated no later than
    ``now``, are candidates.  This is what makes the allocator's
    7-day cadence and +/-25% weekly change cap operate on evidence
    rather than on the most recent refusal.
    """
    moment = _now(now)
    base = Path(artifact_root) / _safe_scope_dir(scope)
    candidates: List[Tuple[datetime, str, Dict[str, Any], str]] = []
    if not base.is_dir():
        return None, None
    for path in base.glob("*/shadow-allocation.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("ok") is not True:
            continue
        if _text(data.get("account")) != scope:
            continue
        if not isinstance(data.get("allocations"), list):
            continue
        as_of = _parse_time(data.get("as_of"))
        if as_of is None or as_of > moment:
            continue
        candidates.append((as_of, str(path), data, str(path)))
    if not candidates:
        return None, None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[-1][2], candidates[-1][3]


def derive_risk_inputs(
    equity: Optional[float],
    baseline: Optional[Dict[str, Any]],
    *,
    now: Any = None,
) -> Tuple[Optional[float], Optional[float], List[str]]:
    """Trailing-DD and daily-loss percentages, unknown stays unknown.

    Daily loss is derived only when the baseline ``day_epoch`` is the
    current UTC day; a stale or missing epoch yields ``None`` rather
    than a loss measured against some other day's opening equity.
    """
    notes: List[str] = []
    equity_value = _finite(equity)
    if equity_value is None:
        return None, None, ["equity_unknown"]
    if equity_value <= 0:
        return None, None, ["equity_nonpositive"]
    if not isinstance(baseline, dict) or not baseline:
        return None, None, ["risk_baseline_unavailable"]

    trailing = None
    peak = _finite(baseline.get("equity_peak"))
    if peak is not None and peak > 0:
        trailing = max(0.0, (peak - equity_value) / peak * 100.0)
    else:
        notes.append("equity_peak_unknown")

    daily = None
    moment = _now(now)
    current_epoch = int(moment.timestamp()) // 86400
    raw_epoch = baseline.get("day_epoch")
    try:
        day_epoch = int(raw_epoch) if raw_epoch is not None else None
    except (TypeError, ValueError):
        day_epoch = None
    day_start = _finite(baseline.get("day_start_equity"))
    if day_epoch != current_epoch:
        notes.append("baseline_day_epoch_not_current_utc_day")
    elif day_start is None or day_start <= 0:
        notes.append("day_start_equity_unknown")
    else:
        daily = max(0.0, (day_start - equity_value) / day_start * 100.0)
    return trailing, daily, notes


def _baseline_for(
    scope: Dict[str, Any],
    baselines: Any,
) -> Optional[Dict[str, Any]]:
    if isinstance(baselines, dict):
        rows = baselines
    else:
        rows = {
            _text(row.get("account_id")): row
            for row in baselines or ()
            if isinstance(row, dict) and _text(row.get("account_id"))
        }
    for key in (_text(scope.get("scope")),
                _text(scope.get("registry_account_id"))):
        if key and isinstance(rows.get(key), dict):
            return rows[key]
    return None


# ---------------------------------------------------------------------------
# Input adapters, chosen by connection/venue type only
# ---------------------------------------------------------------------------

def classify_adapter(scope: Dict[str, Any]) -> str:
    """Adapter name for a discovered scope; never keyed by account id."""
    venue = scope.get("venue_unified") or normalize_venue(scope.get("venue"))
    if venue == "match-trader":
        return "match_trader_transport_unavailable"
    if venue == "cex":
        return "cex_balance_readonly"
    if venue == "mt5":
        kinds = set(scope.get("connection_kinds") or [])
        if scope.get("registry_account_id") and "mt5_terminal" in kinds:
            return "mt5_worker"
        return "mt5_terminal_unavailable"
    return "unknown_venue_equity_unavailable"


def _default_worker_reader(scope: Dict[str, Any]) -> Dict[str, Any]:
    from execution.worker_client import WorkerClient, endpoint_for

    registry_id = _text(scope.get("registry_account_id"))
    endpoint = endpoint_for(registry_id)
    if endpoint is None:
        raise RuntimeError("worker_endpoint_unavailable")
    client = WorkerClient(endpoint, timeout=WORKER_TIMEOUT_SECONDS)
    account = client.account()
    positions: Any = None
    positions_error = None
    try:
        positions = client.positions()
    except Exception as exc:  # noqa: BLE001 - equity remains usable
        positions_error = f"{type(exc).__name__}: {exc}"
    return {
        "account": account,
        "positions": positions,
        "positions_error": positions_error,
        "source": "worker_account+challenge_baseline",
    }


def _equity_usd(balances: Any) -> Tuple[Optional[float], Optional[str]]:
    """USDT spot equity when well-defined; otherwise unknown."""
    nonzero: Dict[str, float] = {}
    if isinstance(balances, dict):
        items = balances.items()
    else:
        items = []
    for currency, line in items:
        if not isinstance(line, dict):
            continue
        free = _finite(line.get("free"))
        if free is not None and free != 0.0:
            nonzero[_text(currency).upper()] = free
    if set(nonzero) == {"USDT"}:
        return nonzero["USDT"], None
    if not nonzero:
        return 0.0, None
    return None, "multi-currency holdings need valuation"


def _default_cex_reader(
    scope: Dict[str, Any], root: Path,
) -> Dict[str, Any]:
    """Signed balance read for a bound non-live CEX profile.

    Builds the profile-bound venue and calls only ``fetch_balances``.
    No engine is started and no order path is touched.  Live profiles
    are refused by the caller before this reader is reached, so a
    balance read can never become a silent live-consent bypass.
    """
    profile = scope.get("_profile_obj")
    if profile is None:
        from operations.account_profile import AccountProfile

        profile = AccountProfile.from_dict(
            dict(scope.get("profile") or {}), _text(scope.get("scope")))
    validate = getattr(profile, "validate", None)
    if callable(validate):
        result = validate(base_dir=root / "config")
        if not getattr(result, "ok", False):
            codes = []
            codes_fn = getattr(result, "codes", None)
            if callable(codes_fn):
                codes = list(codes_fn())
            raise RuntimeError(
                "profile_invalid:" + ",".join(codes or ["unknown"]))
    from operations.cex_registry_bind import build_bound_venue

    venue = build_bound_venue(profile)
    balances = venue.fetch_balances()
    if not isinstance(balances, dict) or balances.get("ok") is not True:
        detail = ""
        if isinstance(balances, dict):
            detail = _text(balances.get("error"))
        raise RuntimeError(detail or "balance_read_failed")
    equity, note = _equity_usd(balances.get("balances") or {})
    return {
        "equity": equity,
        "equity_note": note,
        "source": "cex_signed_balance_read+challenge_baseline",
    }


def _call_reader(reader: Callable[..., Any], scope: Dict[str, Any],
                 root: Path) -> Any:
    try:
        return reader(scope, root)
    except TypeError:
        return reader(scope)


def _worker_equity(
    scope: Dict[str, Any], payload: Any,
) -> Tuple[Optional[float], Optional[int], List[str], Optional[str]]:
    notes: List[str] = []
    if not isinstance(payload, dict):
        return None, None, notes, "worker_payload_not_object"
    if payload.get("positions_error"):
        notes.append(
            "positions_unavailable:" + _text(payload["positions_error"]))
    account_payload = payload.get("account", payload)
    if (isinstance(account_payload, dict)
            and account_payload.get("ok") is False):
        detail = _text(account_payload.get("error") or
                       account_payload.get("reason"))
        return None, None, notes, "worker_account_refused" + (
            f":{detail}" if detail else "")
    account = account_payload
    if isinstance(account, dict) and isinstance(account.get("account"), dict):
        account = account["account"]
    if not isinstance(account, dict):
        return None, None, notes, "worker_account_not_object"

    login = None
    for key in ("login", "account_login", "venue_login"):
        if account.get(key) not in (None, ""):
            login = _text(account.get(key))
            break
    if login and login != _text(scope.get("scope")):
        return None, None, notes, "worker_identity_mismatch"
    server = None
    for key in ("server", "venue_server"):
        if account.get(key) not in (None, ""):
            server = _text(account.get(key))
            break
    expected_server = _text(scope.get("venue_server"))
    if server and expected_server and server != expected_server:
        return None, None, notes, "worker_identity_mismatch"

    equity = None
    for key in ("equity", "account_equity"):
        equity = _finite(account.get(key))
        if equity is not None:
            break

    positions_payload = payload.get("positions")
    open_positions = None
    rows = None
    if isinstance(positions_payload, dict):
        for key in ("positions", "open_positions"):
            if isinstance(positions_payload.get(key), list):
                rows = positions_payload[key]
                break
        if rows is None:
            count = _finite(positions_payload.get("open_positions_count"))
            if count is not None:
                open_positions = int(count)
    elif isinstance(positions_payload, list):
        rows = positions_payload
    if rows is not None:
        open_positions = len(rows)
    return equity, open_positions, notes, None


def _read_inputs(
    scope: Dict[str, Any],
    *,
    root: Path,
    baselines: Any,
    now: datetime,
    worker_reader: Optional[Callable[..., Any]] = None,
    cex_reader: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    adapter = classify_adapter(scope)
    result: Dict[str, Any] = {
        "adapter": adapter,
        "equity": None,
        "trailing_dd_pct": None,
        "daily_loss_pct": None,
        "open_positions": None,
        "input_source": None,
        "input_error": None,
        "input_notes": list(scope.get("notes") or []),
        "inputs_observed_at": None,
    }
    if scope.get("connection_error"):
        result["input_notes"].append(
            "connection_read_error:" + _text(scope["connection_error"]))

    try:
        if adapter == "match_trader_transport_unavailable":
            result["input_error"] = (
                "transport_unavailable: Match-Trader connector CLIs "
                "live on the VM, not on the device")
        elif adapter == "mt5_terminal_unavailable":
            result["input_error"] = (
                "terminal_unavailable: no registered MT5 worker "
                "connection; manual terminals are never auto-attached")
        elif adapter == "unknown_venue_equity_unavailable":
            result["input_error"] = (
                "equity_unavailable: unknown venue has no read-only "
                "input adapter")
        elif adapter == "mt5_worker":
            reader = worker_reader or _default_worker_reader
            payload = _call_reader(reader, scope, root)
            equity, open_positions, notes, error = _worker_equity(
                scope, payload)
            result["input_notes"].extend(notes)
            result["open_positions"] = open_positions
            if error:
                result["input_error"] = error
            elif equity is None:
                result["input_error"] = (
                    "equity_unavailable: worker account payload "
                    "carried no equity")
            else:
                result["equity"] = equity
                result["input_source"] = (
                    payload.get("source") if isinstance(payload, dict)
                    else None) or "worker_account+challenge_baseline"
        elif adapter == "cex_balance_readonly":
            profile = scope.get("profile")
            if not isinstance(profile, dict):
                result["input_error"] = (
                    "equity_unavailable: cex_profile_missing")
            else:
                mode = _text(profile.get("mode")).lower()
                if mode == "paper":
                    result["input_error"] = (
                        "equity_unavailable: paper CEX profile has no "
                        "exchange account read")
                elif mode == "live":
                    result["input_error"] = (
                        "equity_unavailable: "
                        "cex_live_consent_required")
                elif not _text(profile.get("credentials_ref")):
                    result["input_error"] = (
                        "equity_unavailable: credentials_ref_missing")
                else:
                    reader = cex_reader or _default_cex_reader
                    payload = _call_reader(reader, scope, root)
                    if isinstance(payload, dict):
                        equity = _finite(payload.get("equity"))
                        note = payload.get("equity_note")
                        source = payload.get("source")
                    else:
                        equity = _finite(payload)
                        note = None
                        source = None
                    if note:
                        result["input_notes"].append(_text(note))
                    if equity is None:
                        result["input_error"] = (
                            "equity_unavailable: CEX balance read "
                            "produced no well-defined USDT equity")
                    else:
                        result["equity"] = equity
                        result["input_source"] = source or (
                            "cex_signed_balance_read+challenge_baseline")
    except Exception as exc:  # noqa: BLE001 - per-account isolation
        prefix = {
            "mt5_worker": "worker_unavailable",
            "cex_balance_readonly": "equity_unavailable",
        }.get(adapter, "input_unavailable")
        result["equity"] = None
        result["input_source"] = None
        result["input_error"] = f"{prefix}: {type(exc).__name__}: {exc}"

    if result["equity"] is not None:
        result["inputs_observed_at"] = now
        baseline = _baseline_for(scope, baselines)
        trailing, daily, notes = derive_risk_inputs(
            result["equity"], baseline, now=now)
        result["trailing_dd_pct"] = trailing
        result["daily_loss_pct"] = daily
        result["input_notes"].extend(notes)
    return result


# ---------------------------------------------------------------------------
# Owner plan / entitlements, read-only
# ---------------------------------------------------------------------------

def _normalise_owner(value: Any) -> Dict[str, Any]:
    if value is None:
        return {"plan": None, "entitlements": []}
    if isinstance(value, (tuple, list)) and len(value) >= 2:
        return {"plan": value[0], "entitlements": list(value[1] or [])}
    if isinstance(value, dict):
        effective = value.get("effective")
        return {
            "plan": value.get("plan") if effective is not False else None,
            "entitlements": (
                list(value.get("entitlements") or [])
                if effective is not False else []),
            "subscription_status": value.get("subscription_status"),
            "expires_at": value.get("expires_at"),
            "effective": value.get("effective"),
        }
    return {"plan": None, "entitlements": []}


def _live_owner_resolver(now: datetime) -> Callable[[str], Dict[str, Any]]:
    from governance.identity import IdentityService

    service = IdentityService()
    service.rehydrate()

    def resolve(owner_user_id: str) -> Dict[str, Any]:
        user = service.get_user(owner_user_id)
        if user is None:
            return {"plan": None, "entitlements": [],
                    "effective": False}
        subscription = service.get_subscription(owner_user_id)
        expires_at = (
            float(subscription.expires_at)
            if subscription is not None else None)
        status = _text(getattr(user.subscription_status, "value",
                                user.subscription_status)).lower()
        effective = status == "active" and (
            expires_at is None or expires_at > now.timestamp())
        return {
            "plan": (
                _text(getattr(user.plan, "value", user.plan)).lower()
                if effective else None),
            "entitlements": (
                sorted(_text(getattr(item, "value", item))
                       for item in service.effective_entitlements(
                           owner_user_id))
                if effective else []),
            "subscription_status": status,
            "expires_at": expires_at,
            "effective": effective,
        }

    return resolve


class _LiveDecayStore:
    """Explicit learning-core store for decay proposals; proposed only."""

    def __init__(self) -> None:
        from persistence.db import make_live_session
        from persistence.repositories import LearningLessonRepository

        self._session = make_live_session()
        self._repo = LearningLessonRepository(self._session)

    def save(self, draft: Dict[str, Any]) -> None:
        self._repo.save(draft)

    def close(self) -> None:
        self._session.close()


# ---------------------------------------------------------------------------
# Live input collection
# ---------------------------------------------------------------------------

def collect_live_inputs(
    root: Any = REPO_ROOT,
    *,
    now: Any = None,
) -> Dict[str, Any]:
    """Load every global input read-only, naming each layer failure.

    The live ``.env`` under ``root`` is loaded before any persistence
    import, so PostgreSQL-backed repositories bind the live store
    rather than silently falling through to an empty SQLite file.
    """
    root_path = Path(root)
    moment = _now(now)
    inputs: Dict[str, Any] = {
        "registry_accounts": [],
        "profiles": {},
        "clearance_index": None,
        "clearance_entries": [],
        "lab_registry_entries": [],
        "outcome_rows": [],
        "baselines": [],
        "connections_by_account": {},
        "connection_errors": {},
        "owner_resolver": None,
        "decay_store_factory": None,
        "global_errors": [],
    }
    errors: List[str] = inputs["global_errors"]

    try:
        from dotenv import load_dotenv

        load_dotenv(root_path / ".env", override=False)
        import core.config  # noqa: F401  (live .env before persistence)
    except Exception as exc:  # noqa: BLE001 - named global failure
        errors.append(f"env_load:{type(exc).__name__}: {exc}")

    try:
        from persistence.repositories_accounts import (
            AccountConnectionRepository,
            AccountRegistryRepository,
        )

        accounts = AccountRegistryRepository().list_all()
        inputs["registry_accounts"] = accounts
        connection_repo = AccountConnectionRepository()
        for account in accounts:
            registry_id = _text(account.get("account_id"))
            if not registry_id:
                continue
            try:
                inputs["connections_by_account"][registry_id] = (
                    connection_repo.list_for_account(registry_id))
            except Exception as exc:  # noqa: BLE001 - per-account input
                inputs["connection_errors"][registry_id] = (
                    f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 - discovery layer failure
        errors.append(f"account_registry:{type(exc).__name__}: {exc}")

    try:
        from operations.account_profile import load_registry

        inputs["profiles"] = load_registry(
            root_path / "config" / "account_profiles.json")
    except Exception as exc:  # noqa: BLE001 - discovery layer failure
        errors.append(f"account_profiles:{type(exc).__name__}: {exc}")

    try:
        from operations.clearance_index import load_clearance_index

        index = load_clearance_index(root=root_path)
        inputs["clearance_index"] = index
        inputs["clearance_entries"] = _clearance_entries(index)
        for problem in getattr(index, "problems", []) or []:
            errors.append(f"clearance_index_problem:{problem}")
        for gap in getattr(index, "gaps", []) or []:
            errors.append(f"clearance_index_gap:{gap}")
    except Exception as exc:  # noqa: BLE001 - discovery layer failure
        errors.append(f"clearance_index:{type(exc).__name__}: {exc}")

    try:
        registry_path = (
            root_path / "research" / "strategy_lab" / "data"
            / "registry.json")
        data = json.loads(registry_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            entries = data.get("entries") or data.get("strategies") or []
        else:
            entries = data
        if not isinstance(entries, list):
            raise ValueError("lab registry is not a list of entries")
        inputs["lab_registry_entries"] = [
            entry for entry in entries if isinstance(entry, dict)]
    except Exception as exc:  # noqa: BLE001 - global input failure
        errors.append(f"lab_registry:{type(exc).__name__}: {exc}")

    try:
        from persistence.db import make_live_session
        from persistence.repositories import (
            ChallengeRepository,
            LearningRecommendationOutcomeRepository,
        )

        session = make_live_session()
        try:
            inputs["outcome_rows"] = (
                LearningRecommendationOutcomeRepository(session)
                .list_for_window("1970-01-01", moment.date().isoformat()))
            inputs["baselines"] = ChallengeRepository(
                session).load_baselines()
        finally:
            session.close()
    except Exception as exc:  # noqa: BLE001 - global input failure
        errors.append(f"persistence_inputs:{type(exc).__name__}: {exc}")

    try:
        inputs["owner_resolver"] = _live_owner_resolver(moment)
    except Exception as exc:  # noqa: BLE001 - eligibility stays unknown
        errors.append(f"owner_plan:{type(exc).__name__}: {exc}")

    inputs["decay_store_factory"] = _LiveDecayStore
    return inputs


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def _minimal_bundle(
    scope: Dict[str, Any], reason: str, *, plan: Any = None,
    entitlements: Optional[Iterable[Any]] = None,
) -> Dict[str, Any]:
    account = {
        "account_id": scope.get("scope"),
        "venue": scope.get("venue"),
        "execution_mode": scope.get("execution_mode"),
    }
    return {
        "schema": "institutional_balance_shadow.v1",
        "kind": "shadow_bundle",
        "account": scope.get("scope"),
        "attachment": attachment_for_account(
            account, plan=plan, entitlements=entitlements),
        "model_files": [],
        "allocation": {
            "schema": "institutional_balance_shadow.v1",
            "kind": "shadow_allocation_decision",
            "account": scope.get("scope"),
            "mode": "shadow",
            "authority": "propose_only",
            "live_effect": "none",
            "ok": False,
            "reasons": [reason],
            "unknowns": [],
            "allocations": [],
        },
        "decay_lesson_proposals": [],
        "live_effect": "none",
    }


def _unique_artifact_dir(
    artifact_root: Path, scope: str, moment: datetime,
) -> Path:
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    base = artifact_root / _safe_scope_dir(scope)
    candidate = base / stamp
    suffix = 2
    while candidate.exists():
        candidate = base / f"{stamp}-{suffix}"
        suffix += 1
    return candidate


def run_all_accounts(
    *,
    root: Any = REPO_ROOT,
    artifact_root: Any = None,
    now: Any = None,
    inputs: Optional[Dict[str, Any]] = None,
    input_loader: Optional[Callable[..., Dict[str, Any]]] = None,
    worker_reader: Optional[Callable[..., Any]] = None,
    cex_reader: Optional[Callable[..., Any]] = None,
    owner_resolver: Optional[Callable[[str], Any]] = None,
    decay_store: Any = None,
    decay_store_factory: Optional[Callable[[], Any]] = None,
    record_decay: bool = True,
    shadow_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    artifact_writer: Optional[Callable[..., Dict[str, Any]]] = None,
    previous_loader: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Run one shadow pass for every discovered account scope.

    Per-account failures are isolated into that account's verdict.
    The returned summary carries ``exit_code`` under the contract in
    the module docstring; ``main`` is the thin CLI over this function.
    """
    root_path = Path(root)
    artifact_base = (
        Path(artifact_root) if artifact_root is not None
        else root_path / "logs" / "institutional_balance_shadow")
    moment = _now(now)
    global_errors: List[str] = []

    if inputs is None:
        loader = input_loader or collect_live_inputs
        try:
            inputs = loader(root_path, now=moment)
        except TypeError:
            try:
                inputs = loader(root_path)
            except Exception as exc:  # noqa: BLE001 - global failure
                inputs = {}
                global_errors.append(
                    f"input_collection:{type(exc).__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001 - global failure
            inputs = {}
            global_errors.append(
                f"input_collection:{type(exc).__name__}: {exc}")
    inputs = inputs or {}
    global_errors.extend(
        _text(item) for item in inputs.get("global_errors") or []
        if _text(item))

    scopes, discovery_issues = _discover_with_issues(
        inputs.get("registry_accounts") or [],
        inputs.get("profiles") or {},
        inputs.get("clearance_index"),
        connections_by_account=inputs.get("connections_by_account") or {},
        connection_errors=inputs.get("connection_errors") or {},
    )
    global_errors.extend(discovery_issues)
    if not scopes:
        global_errors.append("discovery_no_scopes")

    clearance_entries = inputs.get("clearance_entries")
    if clearance_entries is None:
        clearance_entries = _clearance_entries(
            inputs.get("clearance_index"))
    lab_entries = inputs.get("lab_registry_entries") or []
    outcome_rows = inputs.get("outcome_rows") or []
    baselines = inputs.get("baselines") or []
    resolve_owner = owner_resolver or inputs.get("owner_resolver")
    store_factory = decay_store_factory or inputs.get(
        "decay_store_factory")
    run_shadow = shadow_runner or run_shadow_for_account
    write_artifacts = artifact_writer or write_shadow_artifacts
    load_previous = previous_loader or latest_successful_allocation

    verdicts: List[Dict[str, Any]] = []
    proposal_write_failure = False
    artifact_write_failure = False

    for scope_key in sorted(scopes):
        scope = scopes[scope_key]
        verdict: Dict[str, Any] = {
            "kind": "account_verdict",
            "schema": SCHEMA,
            "as_of": _iso(moment),
            "scope": scope_key,
            "sources": list(scope.get("sources") or []),
            "registry_account_id": scope.get("registry_account_id"),
            "owner_user_id": scope.get("owner_user_id"),
            "venue": scope.get("venue"),
            "venue_unified": scope.get("venue_unified"),
            "venue_server": scope.get("venue_server"),
            "status": scope.get("status"),
            "execution_mode": scope.get("execution_mode"),
            "adapter": classify_adapter(scope),
            "input_source": None,
            "input_error": None,
            "input_notes": [],
            "equity": None,
            "trailing_dd_pct": None,
            "daily_loss_pct": None,
            "open_positions": None,
            "previous_allocation_path": None,
            "allocation_ok": False,
            "reasons": [],
            "envelope_pct_of_equity": None,
            "envelope_usd": None,
            "allocated_share_fraction": None,
            "multipliers": [],
            "model_files": 0,
            "decay_states": {},
            "decay_lesson_proposals": 0,
            "decay_lessons_recorded": 0,
            "decay_lessons_skipped": [],
            "artifact_dir": None,
            "artifact_error": None,
            "error": None,
            "bounded_authority_enabled": False,
            "live_effect": "none",
        }
        owner: Dict[str, Any] = {"plan": None, "entitlements": []}
        bundle: Optional[Dict[str, Any]] = None
        try:
            owner_id = _text(scope.get("owner_user_id"))
            if owner_id and callable(resolve_owner):
                try:
                    owner = _normalise_owner(resolve_owner(owner_id))
                except Exception as exc:  # noqa: BLE001 - unknown plan
                    verdict["input_notes"].append(
                        f"owner_plan_unavailable:{type(exc).__name__}")
            verdict["owner_plan"] = owner.get("plan")
            verdict["owner_entitlements"] = list(
                owner.get("entitlements") or [])

            try:
                previous, previous_path = load_previous(
                    artifact_base, scope_key, now=moment)
            except TypeError:
                previous, previous_path = load_previous(
                    artifact_base, scope_key)
            verdict["previous_allocation_path"] = previous_path

            snapshot = _read_inputs(
                scope, root=root_path, baselines=baselines, now=moment,
                worker_reader=worker_reader, cex_reader=cex_reader)
            for field in (
                "adapter", "equity", "trailing_dd_pct", "daily_loss_pct",
                "open_positions", "input_source", "input_error",
            ):
                verdict[field] = snapshot.get(field)
            verdict["input_notes"].extend(
                snapshot.get("input_notes") or [])

            account = {
                "account_id": scope_key,
                "registry_account_id": scope.get("registry_account_id"),
                "venue_login": scope_key,
                "venue": scope.get("venue"),
                "venue_server": scope.get("venue_server"),
                "execution_mode": scope.get("execution_mode"),
                "status": scope.get("status"),
                "display_name": scope.get("display_name"),
                "owner_user_id": scope.get("owner_user_id"),
                "profile_name": scope.get("profile_name"),
            }
            bundle = run_shadow(
                account=account,
                clearance_entries=clearance_entries,
                equity=snapshot.get("equity"),
                trailing_dd_pct=snapshot.get("trailing_dd_pct"),
                daily_loss_pct=snapshot.get("daily_loss_pct"),
                registry_entries=lab_entries,
                outcome_rows=outcome_rows,
                as_of=moment,
                inputs_observed_at=snapshot.get("inputs_observed_at"),
                previous=previous,
                plan=owner.get("plan"),
                entitlements=owner.get("entitlements"),
            )
        except Exception as exc:  # noqa: BLE001 - per-account isolation
            verdict["error"] = f"{type(exc).__name__}: {exc}"
            bundle = _minimal_bundle(
                scope, "shadow_pass_failed",
                plan=owner.get("plan"),
                entitlements=owner.get("entitlements"))

        allocation = (bundle or {}).get("allocation") or {}
        verdict["allocation_ok"] = allocation.get("ok") is True
        verdict["reasons"] = list(allocation.get("reasons") or [])
        verdict["envelope_pct_of_equity"] = allocation.get(
            "envelope_pct_of_equity")
        verdict["envelope_usd"] = allocation.get("envelope_usd")
        verdict["allocated_share_fraction"] = allocation.get(
            "allocated_share_fraction")
        verdict["multipliers"] = [
            {
                "strategy_id": item.get("strategy_id"),
                "status": item.get("status"),
                "share_fraction": item.get("share_fraction"),
                "size_multiplier": item.get("size_multiplier"),
                "would_be_risk_pct": item.get("would_be_risk_pct"),
            }
            for item in allocation.get("allocations") or []
            if isinstance(item, dict)
        ]
        model_files = (bundle or {}).get("model_files") or []
        verdict["model_files"] = len(model_files)
        decay_states: Dict[str, Any] = {}
        for model in model_files:
            if not isinstance(model, dict):
                continue
            decay = (model.get("decay_by_account") or {}).get(scope_key)
            if isinstance(decay, dict):
                decay_states[_text(model.get("strategy_id"))] = (
                    decay.get("state"))
        verdict["decay_states"] = decay_states
        drafts = (bundle or {}).get("decay_lesson_proposals") or []
        verdict["decay_lesson_proposals"] = len(drafts)

        artifact_dir = _unique_artifact_dir(
            artifact_base, scope_key, moment)
        verdict["artifact_dir"] = str(artifact_dir)
        try:
            artifact_dir.mkdir(parents=True, exist_ok=True)
            write_artifacts(bundle, artifact_dir)
        except Exception as exc:  # noqa: BLE001 - exit-2 class
            verdict["artifact_error"] = f"{type(exc).__name__}: {exc}"
            artifact_write_failure = True

        if drafts:
            if not record_decay:
                verdict["decay_lessons_skipped"] = [{
                    "lesson_id": draft.get("lesson_id"),
                    "reason": "recording_disabled",
                } for draft in drafts if isinstance(draft, dict)]
            else:
                store = decay_store
                created_store = None
                try:
                    if store is None and callable(store_factory):
                        store = store_factory()
                        created_store = store
                    recorded = _record_decay_lessons(drafts, store=store)
                    verdict["decay_lessons_recorded"] = int(
                        recorded.get("recorded") or 0)
                    verdict["decay_lessons_skipped"] = list(
                        recorded.get("skipped") or [])
                    if verdict["decay_lessons_skipped"]:
                        proposal_write_failure = True
                except Exception as exc:  # noqa: BLE001 - exit-2 class
                    verdict["decay_lessons_skipped"] = [{
                        "lesson_id": None,
                        "reason": (
                            f"record_failed:{type(exc).__name__}: {exc}"),
                    }]
                    proposal_write_failure = True
                finally:
                    close = getattr(created_store, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:  # noqa: BLE001
                            pass

        if verdict["artifact_error"] is None:
            try:
                (artifact_dir / "runner-verdict.json").write_text(
                    json.dumps(verdict, indent=2, sort_keys=True,
                               default=str),
                    encoding="utf-8")
            except Exception as exc:  # noqa: BLE001 - exit-2 class
                verdict["artifact_error"] = (
                    f"{type(exc).__name__}: {exc}")
                artifact_write_failure = True
        verdicts.append(verdict)

    exit_code = 2 if (
        global_errors or artifact_write_failure
        or proposal_write_failure or not verdicts) else 0
    return {
        "kind": "summary",
        "schema": SCHEMA,
        "as_of": _iso(moment),
        "root": str(root_path),
        "artifact_root": str(artifact_base),
        "discovered_scopes": sorted(scopes),
        "verdicts": verdicts,
        "counts": {
            "scopes": len(verdicts),
            "allocation_ok": sum(
                1 for item in verdicts if item["allocation_ok"]),
            "fail_closed": sum(
                1 for item in verdicts if not item["allocation_ok"]),
            "errors": sum(
                1 for item in verdicts
                if item.get("error") or item.get("artifact_error")),
        },
        "global_errors": global_errors,
        "exit_code": exit_code,
        "bounded_authority_enabled": False,
        "live_effect": "none",
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI: one JSON verdict line per account, then one summary line."""
    parser = argparse.ArgumentParser(
        description=(
            "Institutional-balance shadow runner for all accounts "
            "(propose-only, zero live effect)"))
    parser.add_argument("--root", default=str(REPO_ROOT),
                        help="live repo root (default: this checkout)")
    parser.add_argument(
        "--artifact-root", default=None,
        help="shadow artifact root "
             "(default: <root>/logs/institutional_balance_shadow)")
    parser.add_argument(
        "--no-record-decay-lessons", action="store_true",
        help="write decay proposals to artifacts only; do not record "
             "them in the learning-core store")
    parser.add_argument("--as-of", default=None,
                        help="ISO timestamp override for a manual pass")
    args = parser.parse_args(argv)

    try:
        summary = run_all_accounts(
            root=args.root,
            artifact_root=args.artifact_root,
            now=args.as_of,
            record_decay=not args.no_record_decay_lessons,
        )
    except Exception as exc:  # noqa: BLE001 - global failure verdict
        summary = {
            "kind": "summary",
            "schema": SCHEMA,
            "as_of": _iso(_now(args.as_of)),
            "discovered_scopes": [],
            "verdicts": [],
            "counts": {"scopes": 0, "allocation_ok": 0,
                       "fail_closed": 0, "errors": 1},
            "global_errors": [
                f"runner_failed:{type(exc).__name__}: {exc}"],
            "exit_code": 2,
            "bounded_authority_enabled": False,
            "live_effect": "none",
        }
    for verdict in summary.get("verdicts") or []:
        print(json.dumps(verdict, sort_keys=True, default=str))
    summary_line = {key: value for key, value in summary.items()
                    if key != "verdicts"}
    print(json.dumps(summary_line, sort_keys=True, default=str))
    return int(summary.get("exit_code") or 0)


if __name__ == "__main__":
    raise SystemExit(main())
