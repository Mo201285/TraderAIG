"""Operator web enrolment for Bybit keys, environment-separated.

Testnet and live use distinct vault slots, pending markers, routes and
device polls. A pair submitted through one form can therefore never be
written into the other environment's slots. The flow mirrors MT5
link-sync: encrypted cloud-vault handoff, one device-token pull into
the device vault, then cloud erasure on confirmation.

Live enrolment is credential storage only. It grants no clearance,
consent or execution; the live profile remains advisory with empty
clearance and triple-locked (live mode + CEX_LIVE_ALLOWED + keys).
Values are read with ``vault.read`` only, never env fallback.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

@dataclass(frozen=True)
class EnrolmentSpec:
    environment: str
    key_slot: str
    secret_slot: str
    pending_slot: str
    enrolled_slot: str
    error_prefix: str
    fetch_method: str
    resolve_method: str

    @property
    def slots(self):
        return (self.key_slot, self.secret_slot)


TESTNET = EnrolmentSpec(
    environment="testnet",
    key_slot="cex.bybit.demo_api_key",
    secret_slot="cex.bybit.demo_api_secret",
    pending_slot="cex.bybit.demo_enrolment_pending",
    enrolled_slot="cex.bybit.demo_enrolled_at",
    error_prefix="bybit_testnet",
    fetch_method="fetch_bybit_testnet_pending",
    resolve_method="resolve_bybit_testnet",
)
LIVE = EnrolmentSpec(
    environment="live",
    key_slot="cex.bybit.api_key",
    secret_slot="cex.bybit.api_secret",
    pending_slot="cex.bybit.enrolment_pending",
    enrolled_slot="cex.bybit.enrolled_at",
    error_prefix="bybit_live",
    fetch_method="fetch_bybit_live_pending",
    resolve_method="resolve_bybit_live",
)

# Backwards-compatible testnet constants.
KEY_SLOT = TESTNET.key_slot
SECRET_SLOT = TESTNET.secret_slot
PENDING_SLOT = TESTNET.pending_slot
ENROLLED_SLOT = TESTNET.enrolled_slot
SLOTS = TESTNET.slots

_MIN_LEN = 8
_MAX_LEN = 512


class EnrolmentError(ValueError):
    """Named refusal; the message never contains submitted material."""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _clean(raw: Any) -> str:
    return "".join(str(raw or "").split())


def validate_pair(api_key: Any, api_secret: Any,
                  spec: EnrolmentSpec = TESTNET) -> tuple:
    """Clean and validate a submitted pair; returns (key, secret)."""
    key = _clean(api_key)
    secret = _clean(api_secret)
    if not key or not secret:
        raise EnrolmentError(
            f"{spec.error_prefix}_credentials_required",
            f"both the {spec.environment} API key and secret are required")
    if key == secret:
        raise EnrolmentError(
            f"{spec.error_prefix}_credentials_identical",
            "the API key and secret are identical; nothing was stored")
    for label, value in (("key", key), ("secret", secret)):
        if not (_MIN_LEN <= len(value) <= _MAX_LEN):
            raise EnrolmentError(
                f"{spec.error_prefix}_credential_length",
                f"the {spec.environment} API {label} length is outside the "
                "accepted range; nothing was stored")
    return key, secret


def _marker(vault, spec: EnrolmentSpec = TESTNET) -> Dict[str, Any]:
    raw = vault.read(spec.pending_slot)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {"queued_at": None}
    return parsed if isinstance(parsed, dict) else {"queued_at": None}


def status(vault, spec: EnrolmentSpec = TESTNET) -> Dict[str, Any]:
    """Booleans and timestamps only -- safe for the operator surface."""
    marker = _marker(vault, spec)
    enrolled_at = vault.read(spec.enrolled_slot)
    return {
        "environment": spec.environment,
        "key_set": bool(vault.exists(spec.key_slot)),
        "secret_set": bool(vault.exists(spec.secret_slot)),
        "pending_device_transfer": bool(marker),
        "queued_at": marker.get("queued_at"),
        "last_refusal": marker.get("last_refusal") or None,
        "enrolled_at": enrolled_at or None,
        "persistable": bool(vault.is_persistable()),
        "clearance_granted": False,
        "consent_granted": False,
        "execution_locked": spec.environment == "live",
        "consent_required": spec.environment == "live",
    }


def submit(vault, api_key: Any, api_secret: Any, *,
           now: Optional[float] = None,
           spec: EnrolmentSpec = TESTNET) -> Dict[str, Any]:
    """Store a submitted pair encrypted and queue device transfer.

    Rollback: a failure part-way restores the previous entries, so a
    half-written pair never reaches the device poll.
    """
    key, secret = validate_pair(api_key, api_secret, spec)
    if not vault.is_persistable():
        raise EnrolmentError(
            "vault_not_persistable",
            "the secrets vault cannot persist on this deployment; "
            "nothing was stored", status_code=503)
    queued_at = float(now if now is not None else time.time())
    previous = {slot: vault.read(slot)
                for slot in (spec.key_slot, spec.secret_slot,
                     spec.pending_slot)}
    try:
        vault.set(spec.key_slot, key)
        vault.set(spec.secret_slot, secret)
        vault.set(spec.pending_slot, json.dumps({"queued_at": queued_at}))
    except Exception as exc:  # noqa: BLE001 - rollback, name the failure
        for slot, value in previous.items():
            try:
                if value is None:
                    vault.delete(slot)
                else:
                    vault.set(slot, value)
            except Exception:  # noqa: BLE001 - best-effort restore
                pass
        raise EnrolmentError(
            "vault_write_failed",
            f"storing the {spec.environment} credentials failed; "
            "nothing was queued",
            status_code=503) from exc
    return {"ok": True, **status(vault, spec)}


def pending_payload(vault,
                    spec: EnrolmentSpec = TESTNET) -> Dict[str, Any]:
    """The device-pull payload. The ONE place the pair travels.

    Device-token authenticated by the caller route; callers must never
    log this. An incomplete pair is reported pending with empty
    fields so the device refuses it by name instead of guessing.
    """
    marker = _marker(vault, spec)
    if not marker:
        return {"pending": False, "environment": spec.environment}
    return {
        "pending": True,
        "environment": spec.environment,
        "queued_at": marker.get("queued_at"),
        "credentials": {
            "api_key": vault.read(spec.key_slot) or "",
            "api_secret": vault.read(spec.secret_slot) or "",
        },
    }


def resolve(vault, outcome: str, *, reason: str = "",
            now: Optional[float] = None,
            spec: EnrolmentSpec = TESTNET) -> Dict[str, Any]:
    """Record the device outcome; enrolled erases the cloud copy.

    Idempotent: resolving with nothing pending returns current state.
    A refusal keeps the pair queued for the next poll with the named
    reason recorded (never the material).
    """
    outcome = str(outcome or "").strip().lower()
    if outcome not in ("enrolled", "refused"):
        raise EnrolmentError(
            f"{spec.error_prefix}_outcome_invalid",
            "status must be enrolled or refused")
    marker = _marker(vault, spec)
    if not marker:
        return {"ok": True, "already_resolved": True,
                **status(vault, spec)}
    if outcome == "refused":
        marker["last_refusal"] = str(reason or "refused_by_device")[:200]
        marker["last_refusal_at"] = float(
            now if now is not None else time.time())
        vault.set(spec.pending_slot, json.dumps(marker))
        return {"ok": True, "already_resolved": False,
                **status(vault, spec)}
    enrolled_at = float(now if now is not None else time.time())
    vault.set(spec.enrolled_slot, str(enrolled_at))
    erased = 0
    for slot in (spec.key_slot, spec.secret_slot, spec.pending_slot):
        if vault.delete(slot):
            erased += 1
    return {"ok": True, "already_resolved": False,
            "credential_erased": erased > 0, **status(vault, spec)}


def process_pending_enrolment(client, *, vault=None,
                              spec: EnrolmentSpec = TESTNET) -> Dict[str, Any]:
    """One device poll: pull a pending pair into the device vault.

    Returns an outcome dict with booleans/named reasons only. The
    credential is never logged or included in the outcome. A device
    vault that cannot persist refuses by name and leaves the pair
    queued cloud-side for a later poll.
    """
    if vault is None:
        from core.secrets_vault import vault as device_vault

        vault = device_vault
    payload = getattr(client, spec.fetch_method)()
    if not payload.get("pending"):
        return {"pending": False, "outcome": "none",
                "environment": spec.environment}
    credentials = payload.get("credentials") or {}
    try:
        key, secret = validate_pair(
            credentials.get("api_key"), credentials.get("api_secret"), spec)
    except EnrolmentError as exc:
        getattr(client, spec.resolve_method)("refused", reason=exc.code)
        return {"pending": True, "outcome": "refused", "reason": exc.code,
                "environment": spec.environment}
    if not vault.is_persistable():
        getattr(client, spec.resolve_method)(
            "refused", reason="device_vault_not_persistable")
        return {"pending": True, "outcome": "refused",
                "environment": spec.environment,
                "reason": "device_vault_not_persistable"}
    previous = {slot: vault.read(slot) for slot in spec.slots}
    try:
        vault.set(spec.key_slot, key)
        vault.set(spec.secret_slot, secret)
    except Exception:  # noqa: BLE001 - rollback, refuse by name
        for slot, value in previous.items():
            try:
                if value is None:
                    vault.delete(slot)
                else:
                    vault.set(slot, value)
            except Exception:  # noqa: BLE001 - best-effort restore
                pass
        getattr(client, spec.resolve_method)(
            "refused", reason="device_vault_write_failed")
        return {"pending": True, "outcome": "refused",
                "environment": spec.environment,
                "reason": "device_vault_write_failed"}
    getattr(client, spec.resolve_method)("enrolled")
    return {"pending": True, "outcome": "enrolled",
            "environment": spec.environment,
            "key_set": bool(vault.exists(spec.key_slot)),
            "secret_set": bool(vault.exists(spec.secret_slot)),
            "clearance_granted": False,
            "consent_granted": False,
            "execution_locked": spec.environment == "live"}
