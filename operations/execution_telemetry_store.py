"""Execution telemetry store + operator snapshot (measurement only).

Prepared 2026-12-18 behind ``TRADERAIG_EXECUTION_TELEMETRY``
(default off). The store accepts only the sanitized export shape
from ``operations.execution_telemetry_wiring.sanitized_export``:
account alias plus opaque canonical-identity and attempt hashes.
Account ids, logins, servers, credentials and venue references
are refused by construction -- unknown fields are not stored.

Rows are immutable: recording the same account attempt with the
same payload is idempotent, while a conflicting payload for the
same attempt is refused by name and never overwrites the first
measurement. The operator snapshot groups strictly per account
(alias only) and never combines totals across accounts. Nothing
here submits, cancels, sizes, promotes, clears, consents or
changes risk; ``live_effect`` is always ``"none"``. The writer in
``operations.execution_telemetry_writer`` is prepared behind the
same flag; merge, deploy and flag activation remain separate
decisions.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from typing import Any, Dict, List, Optional

from operations.execution_telemetry_wiring import (
    TelemetryError, telemetry_enabled_by_env)

__all__ = [
    "record_execution_telemetry",
    "record_execution_telemetry_batch",
    "validate_execution_telemetry_export",
    "execution_telemetry_snapshot",
]

_ALLOWED_FIELDS = frozenset({
    "schema", "kind", "account_key", "account_alias", "venue",
    "symbol", "side", "strategy_id", "metrics", "unmeasurable",
    "attempt_ref", "live_effect",
})
_ALLOWED_METRICS = frozenset({
    "latency_decision_submit_ms",
    "latency_submit_ack_ms",
    "latency_submit_first_fill_ms",
    "spread_bps",
    "fill_ratio",
    "fill_vwap",
    "slippage_vs_touch_bps",
    "implementation_shortfall_bps",
    "slippage_r",
    "fees_total",
    "rejected",
    "partial",
})
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_SIDES = frozenset({"buy", "sell"})


def _enabled(enabled: Optional[bool]) -> bool:
    if enabled is None:
        return telemetry_enabled_by_env()
    return bool(enabled)


def _text(value: Any, field: str, *, required: bool = True,
          limit: int = 128) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise TelemetryError(
            "telemetry_export_%s_required" % field,
            "%s is required in a sanitized telemetry export" % field)
    if len(text) > limit:
        raise TelemetryError(
            "telemetry_export_%s_too_long" % field,
            "%s exceeds the stored field limit" % field)
    return text


def _validate_export(export: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(export, dict):
        raise TelemetryError(
            "telemetry_export_object_required",
            "a sanitized telemetry export object is required")
    unknown = sorted(set(export) - _ALLOWED_FIELDS)
    if unknown:
        raise TelemetryError(
            "telemetry_export_unknown_field:%s" % unknown[0],
            "unknown fields are refused, never stored")
    if export.get("schema") != 1 \
            or export.get("kind") != "execution-telemetry":
        raise TelemetryError(
            "telemetry_export_schema_unsupported",
            "only execution-telemetry schema 1 is accepted")
    if export.get("live_effect") != "none":
        raise TelemetryError(
            "telemetry_export_live_effect_required",
            "telemetry is measurement only; live_effect must be none")

    account_key = _text(export.get("account_key"), "account_key")
    attempt_ref = _text(export.get("attempt_ref"), "attempt_ref")
    if not _HASH_RE.match(account_key):
        raise TelemetryError(
            "telemetry_export_account_key_invalid",
            "account_key must be an opaque SHA-256 hash")
    if not _HASH_RE.match(attempt_ref):
        raise TelemetryError(
            "telemetry_export_attempt_ref_invalid",
            "attempt_ref must be an opaque SHA-256 hash")

    side = _text(export.get("side"), "side").lower()
    if side not in _SIDES:
        raise TelemetryError(
            "telemetry_export_side_invalid",
            "side must be buy or sell")

    raw_metrics = export.get("metrics")
    if not isinstance(raw_metrics, dict):
        raise TelemetryError(
            "telemetry_export_metrics_required",
            "metrics must be an object")
    unknown_metrics = sorted(set(raw_metrics) - _ALLOWED_METRICS)
    if unknown_metrics:
        raise TelemetryError(
            "telemetry_export_unknown_metric:%s"
            % unknown_metrics[0],
            "unknown metrics are refused, never stored")
    metrics: Dict[str, float] = {}
    for name, value in raw_metrics.items():
        if isinstance(value, bool) or value is None:
            raise TelemetryError(
                "telemetry_export_metric_invalid:%s" % name,
                "metric values must be finite numbers")
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise TelemetryError(
                "telemetry_export_metric_invalid:%s" % name,
                "metric values must be finite numbers") from exc
        if not math.isfinite(number):
            raise TelemetryError(
                "telemetry_export_metric_invalid:%s" % name,
                "metric values must be finite numbers")
        if name == "fill_ratio" and not 0.0 <= number <= 1.0:
            raise TelemetryError(
                "telemetry_export_metric_invalid:fill_ratio",
                "fill_ratio must be between 0 and 1")
        if name == "spread_bps" and number < 0:
            raise TelemetryError(
                "telemetry_export_metric_invalid:spread_bps",
                "spread_bps cannot be negative")
        if name in ("rejected", "partial") \
                and number not in (0.0, 1.0):
            raise TelemetryError(
                "telemetry_export_metric_invalid:%s" % name,
                "%s must be 0 or 1" % name)
        metrics[name] = number

    raw_unmeasurable = export.get("unmeasurable")
    if not isinstance(raw_unmeasurable, list):
        raise TelemetryError(
            "telemetry_export_unmeasurable_required",
            "unmeasurable must be a list of named gaps")
    unmeasurable: List[str] = []
    for item in raw_unmeasurable:
        name = _text(item, "unmeasurable")
        if name not in unmeasurable:
            unmeasurable.append(name)

    account_alias = _text(
        export.get("account_alias"), "account_alias", limit=64)
    if account_alias.isdigit() and len(account_alias) >= 5:
        raise TelemetryError(
            "telemetry_export_alias_looks_like_login",
            "account_alias must be a display alias, never a login")

    return {
        "schema": 1,
        "kind": "execution-telemetry",
        "account_key": account_key,
        "account_alias": account_alias,
        "venue": _text(export.get("venue"), "venue", limit=32),
        "symbol": _text(export.get("symbol"), "symbol", limit=64),
        "side": side,
        "strategy_id": _text(
            export.get("strategy_id"), "strategy_id",
            required=False),
        "metrics": metrics,
        "unmeasurable": unmeasurable,
        "attempt_ref": attempt_ref,
        "live_effect": "none",
    }


def validate_execution_telemetry_export(
        export: Dict[str, Any]) -> Dict[str, Any]:
    """Validate one sanitized export; returns the normalized form."""
    return _validate_export(export)


def _canonical(payload: Dict[str, Any]) -> str:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False)


def _loads(raw: Any, fallback: Any) -> Any:
    try:
        parsed = json.loads(raw or "")
    except (TypeError, ValueError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _record_view(row: Any, *, created: bool) -> Dict[str, Any]:
    return {
        "created": created,
        "account_alias": row.account_alias,
        "venue": row.venue,
        "symbol": row.symbol,
        "side": row.side,
        "strategy_id": row.strategy_id,
        "metrics": _loads(row.metrics_json, {}),
        "unmeasurable": _loads(row.unmeasurable_json, []),
        "recorded_at": row.recorded_at,
        "live_effect": "none",
    }


def record_execution_telemetry(
        session, export: Dict[str, Any], *,
        recorded_at: Optional[float] = None,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Store one sanitized measurement; immutable and idempotent."""
    if not _enabled(enabled):
        raise TelemetryError(
            "execution_telemetry_disabled",
            "execution telemetry is behind a flag and not activated")
    payload = _validate_export(export)
    canonical = _canonical(payload)

    from persistence.models import ExecutionTelemetryRecordDB

    existing = (
        session.query(ExecutionTelemetryRecordDB)
        .filter(
            ExecutionTelemetryRecordDB.account_key
            == payload["account_key"],
            ExecutionTelemetryRecordDB.attempt_ref
            == payload["attempt_ref"])
        .first())
    if existing is not None:
        if existing.payload_json != canonical:
            raise TelemetryError(
                "telemetry_record_conflict_never_overwritten",
                "the same attempt already has a different "
                "measurement; the first record stands")
        return _record_view(existing, created=False)

    stamp = float(
        recorded_at if recorded_at is not None else time.time())
    if not math.isfinite(stamp) or stamp <= 0:
        raise TelemetryError(
            "telemetry_recorded_at_invalid",
            "recorded_at must be a positive epoch timestamp")
    row = ExecutionTelemetryRecordDB(
        record_id=hashlib.sha256(
            ("%s:%s" % (
                payload["account_key"],
                payload["attempt_ref"])).encode("utf-8")
        ).hexdigest(),
        account_key=payload["account_key"],
        account_alias=payload["account_alias"],
        attempt_ref=payload["attempt_ref"],
        venue=payload["venue"],
        symbol=payload["symbol"],
        side=payload["side"],
        strategy_id=payload["strategy_id"],
        metrics_json=json.dumps(
            payload["metrics"], sort_keys=True),
        unmeasurable_json=json.dumps(payload["unmeasurable"]),
        payload_json=canonical,
        recorded_at=stamp,
    )
    session.add(row)
    session.commit()
    return _record_view(row, created=True)


def record_execution_telemetry_batch(
        session, items, *,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Store a validated batch atomically by pre-check.

    Every item is ``{"export": ..., "recorded_at": ...}``. All
    exports are validated and conflict-checked (against the store
    and within the batch) before any row is written, so a refused
    batch stores nothing. Identical repeats are idempotent.
    """
    if not _enabled(enabled):
        raise TelemetryError(
            "execution_telemetry_disabled",
            "execution telemetry is behind a flag and not activated")
    from persistence.models import ExecutionTelemetryRecordDB

    prepared = []
    seen: Dict[Any, str] = {}
    for item in items or []:
        if not isinstance(item, dict) \
                or set(item) - {"export", "recorded_at"}:
            raise TelemetryError(
                "telemetry_batch_item_invalid",
                "batch items carry export and recorded_at only")
        payload = _validate_export(item.get("export"))
        canonical = _canonical(payload)
        stamp = item.get("recorded_at")
        if isinstance(stamp, bool) \
                or not isinstance(stamp, (int, float)) \
                or not math.isfinite(float(stamp)) \
                or float(stamp) <= 0:
            raise TelemetryError(
                "telemetry_recorded_at_invalid",
                "recorded_at must be a positive epoch timestamp")
        key = (payload["account_key"], payload["attempt_ref"])
        if key in seen and seen[key] != canonical:
            raise TelemetryError(
                "telemetry_record_conflict_never_overwritten",
                "the same attempt already has a different "
                "measurement; the first record stands")
        seen[key] = canonical
        prepared.append((payload, canonical, float(stamp)))

    for payload, canonical, _stamp in prepared:
        existing = (
            session.query(ExecutionTelemetryRecordDB)
            .filter(
                ExecutionTelemetryRecordDB.account_key
                == payload["account_key"],
                ExecutionTelemetryRecordDB.attempt_ref
                == payload["attempt_ref"])
            .first())
        if existing is not None \
                and existing.payload_json != canonical:
            raise TelemetryError(
                "telemetry_record_conflict_never_overwritten",
                "the same attempt already has a different "
                "measurement; the first record stands")

    created = 0
    existing_count = 0
    written = set()
    for payload, _canonical_payload, stamp in prepared:
        key = (payload["account_key"], payload["attempt_ref"])
        if key in written:
            existing_count += 1
            continue
        written.add(key)
        view = record_execution_telemetry(
            session, payload, recorded_at=stamp, enabled=True)
        if view["created"]:
            created += 1
        else:
            existing_count += 1
    return {"created": created, "existing": existing_count,
            "live_effect": "none"}


def _limit(limit: int) -> int:
    return max(1, min(int(limit), 500))


def execution_telemetry_snapshot(
        session, *, limit: int = 100,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Per-account operator snapshot, aliases only, never combined."""
    base = {
        "ok": True,
        "authority": "measurement_only",
        "live_effect": "none",
        "source": "execution_telemetry_records",
        "window_limit": _limit(limit),
        "note": (
            "spread, slippage, fill and latency measurements per "
            "account alias; totals are never combined across "
            "accounts, unmeasurable metrics are named, and no "
            "record changes execution, risk, clearance or consent"),
    }
    if not _enabled(enabled):
        return {
            **base,
            "enabled": False,
            "state": "execution_telemetry_disabled",
            "accounts": [],
        }
    if session is None:
        return {
            **base,
            "enabled": True,
            "state": "unmeasurable_named",
            "accounts": [],
        }

    from persistence.models import ExecutionTelemetryRecordDB

    try:
        rows = (
            session.query(ExecutionTelemetryRecordDB)
            .order_by(
                ExecutionTelemetryRecordDB.recorded_at.desc())
            .limit(_limit(limit))
            .all())
    except Exception:  # noqa: BLE001 - missing table is named
        session.rollback()
        return {
            **base,
            "enabled": True,
            "state": "unmeasurable_named",
            "accounts": [],
        }

    grouped: Dict[str, List[Any]] = {}
    for row in rows:
        grouped.setdefault(row.account_key, []).append(row)

    accounts: List[Dict[str, Any]] = []
    for account_rows in grouped.values():
        # Rows are newest first; a renamed alias is the same
        # account, displayed under its latest alias only.
        alias = account_rows[0].account_alias
        metric_values: Dict[str, List[float]] = {}
        unmeasurable_counts: Dict[str, int] = {}
        recent: List[Dict[str, Any]] = []
        for row in account_rows:
            metrics = _loads(row.metrics_json, {})
            for name, value in metrics.items():
                if isinstance(value, (int, float)) \
                        and not isinstance(value, bool) \
                        and math.isfinite(float(value)):
                    metric_values.setdefault(name, []).append(
                        float(value))
            unmeasurable = _loads(row.unmeasurable_json, [])
            for name in unmeasurable:
                unmeasurable_counts[str(name)] = (
                    unmeasurable_counts.get(str(name), 0) + 1)
            if len(recent) < 10:
                recent.append({
                    "account_alias": alias,
                    "venue": row.venue,
                    "symbol": row.symbol,
                    "side": row.side,
                    "strategy_id": row.strategy_id,
                    "metrics": metrics,
                    "unmeasurable": unmeasurable,
                    "recorded_at": row.recorded_at,
                    "live_effect": "none",
                })
        accounts.append({
            "account_alias": alias,
            "window_attempts": len(account_rows),
            "latest_recorded_at": max(
                row.recorded_at for row in account_rows),
            "venues": sorted({row.venue for row in account_rows}),
            "symbols": sorted({row.symbol for row in account_rows}),
            "metrics": {
                name: {
                    "mean": sum(values) / len(values),
                    "sample_count": len(values),
                }
                for name, values in sorted(metric_values.items())
            },
            "unmeasurable_counts": dict(
                sorted(unmeasurable_counts.items())),
            "recent_attempts": recent,
            "live_effect": "none",
        })
    accounts.sort(key=lambda account: account["account_alias"])
    return {
        **base,
        "enabled": True,
        "state": "active" if accounts else "store_empty",
        "accounts": accounts,
    }
