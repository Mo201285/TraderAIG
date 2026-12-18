"""Sanitized execution-telemetry device -> cloud mirror.

Prepared 2026-12-18 behind ``TRADERAIG_EXECUTION_TELEMETRY``
(default off on BOTH sides). The device pushes recent rows from its
sanitized telemetry store; the cloud stores them in the same
sanitized store so the operator tab can read them. Only the
sanitized export shape crosses: account alias plus opaque
canonical-identity and attempt hashes. Account ids, logins,
servers, credentials, order ids and venue references are refused
by the store validator and never cross.

One-way and display-only: the cloud never governs from mirrored
telemetry, records stay immutable/idempotent on the cloud exactly
as on the device, and a conflicting payload for the same attempt
is refused by name, never overwritten. With the flag off the
device does not read its store or push, and the cloud receiver
refuses by name; ``live_effect`` is always ``"none"``. Merge,
deploy and flag activation remain separate decisions.
"""
from __future__ import annotations

import json
import math
import time
from typing import Any, Dict, Optional

from operations.execution_telemetry_store import (
    record_execution_telemetry_batch,
    validate_execution_telemetry_export)
from operations.execution_telemetry_wiring import (
    TelemetryError, telemetry_enabled_by_env)

__all__ = [
    "build_execution_telemetry_mirror",
    "validate_execution_telemetry_mirror",
    "receive_execution_telemetry_mirror",
    "MIRROR_MAX_RECORDS",
]

MIRROR_MAX_RECORDS = 500
_ALLOWED_FIELDS = frozenset({
    "schema", "kind", "collected_at", "records", "live_effect",
})
_ALLOWED_RECORD_FIELDS = frozenset({"export", "recorded_at"})


def _enabled(enabled: Optional[bool]) -> bool:
    if enabled is None:
        return telemetry_enabled_by_env()
    return bool(enabled)


def _require_enabled(enabled: Optional[bool]) -> None:
    if not _enabled(enabled):
        raise TelemetryError(
            "execution_telemetry_disabled",
            "execution telemetry is behind a flag and not activated")


def build_execution_telemetry_mirror(
        session, *, limit: int = 200,
        enabled: Optional[bool] = None,
        collected_at: Optional[float] = None) -> Dict[str, Any]:
    """Recent sanitized device records as one mirror payload.

    Flag off refuses before the store is read. A stored payload
    that no longer validates is a named refusal, never a silent
    skip: the mirror must not quietly drop a measurement.
    """
    _require_enabled(enabled)
    from persistence.models import ExecutionTelemetryRecordDB

    bounded = max(1, min(int(limit), MIRROR_MAX_RECORDS))
    rows = (
        session.query(ExecutionTelemetryRecordDB)
        .order_by(ExecutionTelemetryRecordDB.recorded_at.desc())
        .limit(bounded)
        .all())
    records = []
    for row in rows:
        try:
            export = json.loads(row.payload_json or "")
        except (TypeError, ValueError) as exc:
            raise TelemetryError(
                "telemetry_mirror_stored_payload_invalid",
                "a stored telemetry payload is not valid JSON") from exc
        records.append({
            "export": validate_execution_telemetry_export(export),
            "recorded_at": float(row.recorded_at),
        })
    stamp = float(
        collected_at if collected_at is not None else time.time())
    return {
        "schema": 1,
        "kind": "execution-telemetry-mirror",
        "collected_at": stamp,
        "records": records,
        "live_effect": "none",
    }


def validate_execution_telemetry_mirror(
        payload: Any) -> Optional[str]:
    """Named error string, or None when the payload is storable."""
    if not isinstance(payload, dict):
        return "telemetry_mirror_object_required"
    unknown = sorted(set(payload) - _ALLOWED_FIELDS)
    if unknown:
        return "telemetry_mirror_unknown_field:%s" % unknown[0]
    if payload.get("schema") != 1 \
            or payload.get("kind") != "execution-telemetry-mirror":
        return "telemetry_mirror_schema_unsupported"
    if payload.get("live_effect") != "none":
        return "telemetry_mirror_live_effect_required"
    collected_at = payload.get("collected_at")
    if isinstance(collected_at, bool) \
            or not isinstance(collected_at, (int, float)) \
            or not math.isfinite(float(collected_at)) \
            or float(collected_at) <= 0:
        return "telemetry_mirror_collected_at_invalid"
    records = payload.get("records")
    if not isinstance(records, list):
        return "telemetry_mirror_records_required"
    if len(records) > MIRROR_MAX_RECORDS:
        return "telemetry_mirror_records_too_many"
    for record in records:
        if not isinstance(record, dict):
            return "telemetry_mirror_record_object_required"
        unknown_record = sorted(
            set(record) - _ALLOWED_RECORD_FIELDS)
        if unknown_record:
            return ("telemetry_mirror_record_unknown_field:%s"
                    % unknown_record[0])
        recorded_at = record.get("recorded_at")
        if isinstance(recorded_at, bool) \
                or not isinstance(recorded_at, (int, float)) \
                or not math.isfinite(float(recorded_at)) \
                or float(recorded_at) <= 0:
            return "telemetry_mirror_recorded_at_invalid"
        try:
            validate_execution_telemetry_export(
                record.get("export"))
        except TelemetryError as exc:
            return exc.code
    return None


def receive_execution_telemetry_mirror(
        session, payload: Dict[str, Any], *,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Store a device-pushed batch in the cloud sanitized store.

    Flag off refuses by name before anything is stored. The batch
    is validated and conflict-checked as a whole before any row
    is written, so a refused batch stores nothing.
    """
    _require_enabled(enabled)
    error = validate_execution_telemetry_mirror(payload)
    if error is not None:
        raise TelemetryError(
            error, "the telemetry mirror payload was refused")
    result = record_execution_telemetry_batch(
        session,
        [{"export": record["export"],
          "recorded_at": float(record["recorded_at"])}
         for record in payload["records"]],
        enabled=True)
    return {
        "ok": True,
        "created": result["created"],
        "existing": result["existing"],
        "records": len(payload["records"]),
        "live_effect": "none",
    }
