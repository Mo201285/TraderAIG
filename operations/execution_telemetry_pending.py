"""Durable pending execution-telemetry stamp bundles.

Measurement only, behind ``TRADERAIG_EXECUTION_TELEMETRY``. A stamp
bundle is executor evidence awaiting a terminal Truth Chain state;
keeping it only in adapter memory lost it on every worker restart.
This module persists the bounded pending queue in the device
database so a restarted worker resumes the same deferred attempts.

Privacy boundary: a pending bundle necessarily carries the local
join keys (account_id, order_id, candidate_id, venue_order_ref)
that the writer needs. Those keys live only in this internal
device table -- never in the sanitized telemetry store, the cloud
mirror, an operator snapshot, or a return value beyond the local
caller that already holds them. Unknown bundle fields (login,
server, credential, password, token, ...) are refused by name and
never stored. Nothing here submits, cancels, sizes, promotes,
clears, consents or changes risk; ``live_effect`` is ``"none"``.

Bounds and idempotence mirror the former in-memory queue: at most
256 pending bundles per account (oldest evicted, counted), at most
20 deferred attempts per bundle (then dropped by name). Re-enqueue
of the identical bundle is idempotent; a different bundle for the
same account+order is a named conflict and the first stands.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from typing import Any, Callable, Dict, Optional

from operations.execution_telemetry_wiring import (
    TelemetryError, telemetry_enabled_by_env)

__all__ = [
    "MAX_PENDING_PER_ACCOUNT",
    "MAX_DEFERRED_ATTEMPTS",
    "enqueue_pending_bundle",
    "load_pending_bundles",
    "note_pending_terminal_reason",
    "mark_pending_attempt",
    "remove_pending_bundle",
    "enqueue_pending_bundle_best_effort",
    "load_pending_bundles_best_effort",
    "note_pending_terminal_reason_best_effort",
    "mark_pending_attempt_best_effort",
    "remove_pending_bundle_best_effort",
]

MAX_PENDING_PER_ACCOUNT = 256
MAX_DEFERRED_ATTEMPTS = 20

# The stamp_bundle shape from execution_evidence_stamps, nothing
# else. Any other key is refused, so a credential/login/server can
# never ride into durable storage through this queue.
_ALLOWED_FIELDS = frozenset({
    "account_id", "venue", "order_id", "candidate_id", "symbol",
    "side", "decision_quote", "decision_time", "decision_clock_source",
    "ack_time",
    "risk_distance", "submit_time", "venue_order_ref",
    "live_effect",
})
_TEXT_LIMITS = {
    "account_id": 128, "venue": 32, "order_id": 128,
    "candidate_id": 128, "symbol": 64, "side": 8,
    "decision_time": 64, "decision_clock_source": 64,
    "ack_time": 64, "submit_time": 64,
    "venue_order_ref": 128,
}
_SIDES = frozenset({"buy", "sell"})


def _enabled(enabled: Optional[bool]) -> bool:
    if enabled is None:
        return telemetry_enabled_by_env()
    return bool(enabled)


def _gate(enabled: Optional[bool]) -> None:
    if not _enabled(enabled):
        raise TelemetryError(
            "execution_telemetry_disabled",
            "pending telemetry bundles are behind a flag")


def _text(value: Any, field: str, *, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise TelemetryError(
            "telemetry_pending_%s_required" % field,
            "%s is required in a pending stamp bundle" % field)
    if len(text) > _TEXT_LIMITS[field]:
        raise TelemetryError(
            "telemetry_pending_%s_too_long" % field,
            "%s exceeds the stored field limit" % field)
    return text


def _number(value: Any, field: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool):
        raise TelemetryError(
            "telemetry_pending_%s_invalid" % field,
            "%s must be a finite number" % field)
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise TelemetryError(
            "telemetry_pending_%s_invalid" % field,
            "%s must be a finite number" % field) from exc
    if not math.isfinite(out):
        raise TelemetryError(
            "telemetry_pending_%s_invalid" % field,
            "%s must be a finite number" % field)
    return out


def _validate_bundle(bundle: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(bundle, dict) or not bundle:
        raise TelemetryError(
            "telemetry_pending_bundle_required",
            "a stamp bundle object is required")
    unknown = sorted(set(bundle) - _ALLOWED_FIELDS)
    if unknown:
        raise TelemetryError(
            "telemetry_pending_unknown_field:%s" % unknown[0],
            "unknown fields are refused, never stored")
    if bundle.get("live_effect") != "none":
        raise TelemetryError(
            "telemetry_pending_live_effect_required",
            "telemetry is measurement only; live_effect must be none")
    side = _text(bundle.get("side"), "side").lower()
    if side not in _SIDES:
        raise TelemetryError(
            "telemetry_pending_side_invalid",
            "side must be buy or sell")
    quote = bundle.get("decision_quote")
    if quote is not None:
        if not isinstance(quote, dict) or set(quote) - {
                "bid", "ask", "quote_time", "tick_time_raw",
                "tick_time_msc_raw", "clock_source"}:
            raise TelemetryError(
                "telemetry_pending_decision_quote_invalid",
                "decision_quote carries bid, ask, quote_time and "
                "tick clock provenance only")
        bid = _number(quote.get("bid"), "decision_quote_bid")
        ask = _number(quote.get("ask"), "decision_quote_ask")
        if bid is None or ask is None or bid <= 0 or ask < bid:
            raise TelemetryError(
                "telemetry_pending_decision_quote_invalid",
                "decision_quote needs 0 < bid <= ask")
        quote = {
            "bid": bid, "ask": ask,
            "quote_time": str(quote.get("quote_time") or "")[:64],
            # Raw venue tick clock + its source, preserved through
            # the durable queue; absent (older bundles) stays None
            # and is named unmeasurable at measurement time.
            "tick_time_raw": _number(
                quote.get("tick_time_raw"), "decision_quote_tick_time"),
            "tick_time_msc_raw": _number(
                quote.get("tick_time_msc_raw"),
                "decision_quote_tick_time_msc"),
            "clock_source": str(quote.get("clock_source") or "")[:64],
        }
    risk = _number(bundle.get("risk_distance"), "risk_distance")
    if risk is not None and risk <= 0:
        raise TelemetryError(
            "telemetry_pending_risk_distance_invalid",
            "risk_distance must be positive")
    return {
        "account_id": _text(bundle.get("account_id"), "account_id"),
        "venue": _text(bundle.get("venue"), "venue"),
        "order_id": _text(bundle.get("order_id"), "order_id"),
        "candidate_id": _text(
            bundle.get("candidate_id"), "candidate_id",
            required=False),
        "symbol": _text(bundle.get("symbol"), "symbol"),
        "side": side,
        "decision_quote": quote,
        "decision_time": _text(
            bundle.get("decision_time"), "decision_time",
            required=False) or None,
        "decision_clock_source": _text(
            bundle.get("decision_clock_source"),
            "decision_clock_source", required=False) or None,
        "ack_time": _text(
            bundle.get("ack_time"), "ack_time",
            required=False) or None,
        "risk_distance": risk,
        "submit_time": _text(
            bundle.get("submit_time"), "submit_time",
            required=False) or None,
        "venue_order_ref": _text(
            bundle.get("venue_order_ref"), "venue_order_ref",
            required=False),
        "live_effect": "none",
    }


def _canonical(payload: Dict[str, Any]) -> str:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False)


def _pending_id(account_id: str, order_id: str) -> str:
    return hashlib.sha256(
        ("%s:%s" % (account_id, order_id)).encode("utf-8")
    ).hexdigest()


def _stamp(now: Optional[float]) -> float:
    stamp = float(now if now is not None else time.time())
    if not math.isfinite(stamp) or stamp <= 0:
        raise TelemetryError(
            "telemetry_pending_time_invalid",
            "pending timestamps must be positive epoch seconds")
    return stamp


def _reason(value: Any) -> str:
    return str(value or "").strip()[:256]


def _entry(row: Any) -> Dict[str, Any]:
    try:
        bundle = json.loads(row.bundle_json or "")
    except (TypeError, ValueError):
        bundle = {}
    return {
        "stamps": bundle if isinstance(bundle, dict) else {},
        "terminal_reason": row.terminal_reason or "",
        "attempts": int(row.attempts or 0),
        "last_code": row.last_code or "",
    }


def enqueue_pending_bundle(
        session: Any, bundle: Dict[str, Any], *,
        terminal_reason: str = "",
        now: Optional[float] = None,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Persist one pending bundle; idempotent, bounded per account."""
    _gate(enabled)
    payload = _validate_bundle(bundle)
    canonical = _canonical(payload)
    stamp = _stamp(now)

    from persistence.models import ExecutionTelemetryPendingDB

    existing = (
        session.query(ExecutionTelemetryPendingDB)
        .filter(
            ExecutionTelemetryPendingDB.account_id
            == payload["account_id"],
            ExecutionTelemetryPendingDB.order_id
            == payload["order_id"])
        .first())
    if existing is not None:
        if existing.bundle_json != canonical:
            raise TelemetryError(
                "telemetry_pending_conflict_never_overwritten",
                "the same attempt already has a different pending "
                "bundle; the first stands")
        reason = _reason(terminal_reason)
        if reason and not existing.terminal_reason:
            existing.terminal_reason = reason
            existing.updated_at = stamp
            session.commit()
        return {"created": False, "evicted": 0,
                "attempts": int(existing.attempts or 0),
                "live_effect": "none"}

    rows = (
        session.query(ExecutionTelemetryPendingDB)
        .filter(
            ExecutionTelemetryPendingDB.account_id
            == payload["account_id"])
        .order_by(
            ExecutionTelemetryPendingDB.created_at.asc(),
            ExecutionTelemetryPendingDB.pending_id.asc())
        .all())
    evicted = 0
    while len(rows) >= MAX_PENDING_PER_ACCOUNT:
        session.delete(rows.pop(0))
        evicted += 1
    session.add(ExecutionTelemetryPendingDB(
        pending_id=_pending_id(
            payload["account_id"], payload["order_id"]),
        account_id=payload["account_id"],
        order_id=payload["order_id"],
        bundle_json=canonical,
        terminal_reason=_reason(terminal_reason),
        attempts=0,
        last_code="",
        created_at=stamp,
        updated_at=stamp,
    ))
    session.commit()
    return {"created": True, "evicted": evicted, "attempts": 0,
            "live_effect": "none"}


def load_pending_bundles(
        session: Any, *, account_id: str,
        order_id: str = "",
        enabled: Optional[bool] = None) -> Dict[str, Dict[str, Any]]:
    """Pending entries for one account, oldest first, keyed order_id.

    Scoped by account: another account's bundles never load here.
    A stored row whose bundle no longer validates is skipped by
    name in ``last_code`` terms -- it is simply not returned, so a
    corrupt row can never be measured as evidence.
    """
    _gate(enabled)
    account = str(account_id or "").strip()
    if not account:
        return {}

    from persistence.models import ExecutionTelemetryPendingDB

    query = session.query(ExecutionTelemetryPendingDB).filter(
        ExecutionTelemetryPendingDB.account_id == account)
    if str(order_id or "").strip():
        query = query.filter(
            ExecutionTelemetryPendingDB.order_id
            == str(order_id).strip())
    rows = query.order_by(
        ExecutionTelemetryPendingDB.created_at.asc(),
        ExecutionTelemetryPendingDB.pending_id.asc(),
    ).limit(MAX_PENDING_PER_ACCOUNT).all()
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        entry = _entry(row)
        try:
            entry["stamps"] = _validate_bundle(entry["stamps"])
        except TelemetryError:
            continue
        if entry["stamps"]["account_id"] != account \
                or entry["stamps"]["order_id"] != row.order_id:
            continue
        out[row.order_id] = entry
    return out


def _row(session: Any, account_id: str, order_id: str) -> Any:
    from persistence.models import ExecutionTelemetryPendingDB

    return (
        session.query(ExecutionTelemetryPendingDB)
        .filter(
            ExecutionTelemetryPendingDB.account_id
            == str(account_id or "").strip(),
            ExecutionTelemetryPendingDB.order_id
            == str(order_id or "").strip())
        .first())


def note_pending_terminal_reason(
        session: Any, *, account_id: str, order_id: str,
        reason: str, now: Optional[float] = None,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Record the terminal reason on a pending bundle (idempotent)."""
    _gate(enabled)
    row = _row(session, account_id, order_id)
    if row is None:
        return {"updated": False, "live_effect": "none"}
    text = _reason(reason)
    if text and row.terminal_reason != text:
        row.terminal_reason = text
        row.updated_at = _stamp(now)
        session.commit()
        return {"updated": True, "live_effect": "none"}
    return {"updated": False, "live_effect": "none"}


def mark_pending_attempt(
        session: Any, *, account_id: str, order_id: str,
        code: str = "", now: Optional[float] = None,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Count one deferred attempt; drop by name at the bound."""
    _gate(enabled)
    row = _row(session, account_id, order_id)
    if row is None:
        return {"attempts": 0, "dropped": False,
                "live_effect": "none"}
    attempts = int(row.attempts or 0) + 1
    if attempts >= MAX_DEFERRED_ATTEMPTS:
        session.delete(row)
        session.commit()
        return {"attempts": attempts, "dropped": True,
                "code": "telemetry_pending_attempts_exhausted",
                "live_effect": "none"}
    row.attempts = attempts
    row.last_code = str(code or "")[:128]
    row.updated_at = _stamp(now)
    session.commit()
    return {"attempts": attempts, "dropped": False,
            "live_effect": "none"}


def remove_pending_bundle(
        session: Any, *, account_id: str, order_id: str,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Remove a written/refused bundle; absent is already removed."""
    _gate(enabled)
    row = _row(session, account_id, order_id)
    if row is None:
        return {"removed": False, "live_effect": "none"}
    session.delete(row)
    session.commit()
    return {"removed": True, "live_effect": "none"}


def _best_effort(
        fn: Callable[..., Any], *args: Any,
        session_factory: Optional[Callable[[], Any]] = None,
        enabled: Optional[bool] = None,
        fallback: Any = None, **kwargs: Any) -> Any:
    """Own-session wrapper: flag off touches nothing, never raises."""
    if not _enabled(enabled):
        return fallback
    session = None
    try:
        if session_factory is None:
            from persistence.db import make_live_session

            session_factory = make_live_session
        session = session_factory()
        return fn(session, *args, enabled=True, **kwargs)
    except Exception:  # noqa: BLE001 - measurement only
        try:
            if session is not None:
                session.rollback()
        except Exception:  # noqa: BLE001
            pass
        return fallback
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass


def enqueue_pending_bundle_best_effort(
        bundle: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
    return _best_effort(
        enqueue_pending_bundle, bundle,
        fallback={"created": False, "evicted": 0, "attempts": 0,
                  "live_effect": "none"}, **kwargs)


def load_pending_bundles_best_effort(
        **kwargs: Any) -> Dict[str, Dict[str, Any]]:
    return _best_effort(
        load_pending_bundles, fallback={}, **kwargs)


def note_pending_terminal_reason_best_effort(
        **kwargs: Any) -> Dict[str, Any]:
    return _best_effort(
        note_pending_terminal_reason,
        fallback={"updated": False, "live_effect": "none"},
        **kwargs)


def mark_pending_attempt_best_effort(**kwargs: Any) -> Dict[str, Any]:
    return _best_effort(
        mark_pending_attempt,
        fallback={"attempts": 0, "dropped": False,
                  "live_effect": "none"}, **kwargs)


def remove_pending_bundle_best_effort(**kwargs: Any) -> Dict[str, Any]:
    return _best_effort(
        remove_pending_bundle,
        fallback={"removed": False, "live_effect": "none"},
        **kwargs)
