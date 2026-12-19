"""Operator web enrolment for Bybit TESTNET keys (bybit-demo slots).

The owner cannot always reach the device to run the masked enrolment
script, so the site carries an operator-only form. The flow mirrors
the MT5 link-sync credential handoff:

1. The operator (allowlisted, authenticated session) submits the
   testnet key/secret on the site. They are stored encrypted in the
   CLOUD vault's ``cex.bybit.demo_*`` slots with a pending-transfer
   marker. The response, audit record and logs carry booleans and
   timestamps only -- never the values.
2. The device poller (existing PollGrants cadence) pulls the pending
   pair over the device-token bridge -- the ONE place the credential
   travels -- writes it into the DEVICE vault slots the ``bybit-demo``
   profile reads, and reports ``enrolled``.
3. On ``enrolled`` the cloud erases its copy and the marker, keeping
   only an ``enrolled_at`` timestamp. The device vault is then the
   credential's only home, exactly like link-sync.

Only the demo/testnet slots are ever touched: the live slots
(``cex.bybit.api_*``) are not read or written here, so enrolling
testnet keys cannot arm the live account. Enrolment grants no
clearance, consent or execution; the profile stays advisory with an
empty clearance until governance decides otherwise.

Values are read with ``vault.read`` (vault entries only), never
``vault.resolve``: an env bootstrap value must not be transferred as
if the operator had submitted it through the form.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, Optional

KEY_SLOT = "cex.bybit.demo_api_key"
SECRET_SLOT = "cex.bybit.demo_api_secret"
PENDING_SLOT = "cex.bybit.demo_enrolment_pending"
ENROLLED_SLOT = "cex.bybit.demo_enrolled_at"
SLOTS = (KEY_SLOT, SECRET_SLOT)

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


def validate_pair(api_key: Any, api_secret: Any) -> tuple:
    """Clean and validate a submitted pair; returns (key, secret)."""
    key = _clean(api_key)
    secret = _clean(api_secret)
    if not key or not secret:
        raise EnrolmentError(
            "bybit_testnet_credentials_required",
            "both the testnet API key and secret are required")
    if key == secret:
        raise EnrolmentError(
            "bybit_testnet_credentials_identical",
            "the API key and secret are identical; nothing was stored")
    for label, value in (("key", key), ("secret", secret)):
        if not (_MIN_LEN <= len(value) <= _MAX_LEN):
            raise EnrolmentError(
                "bybit_testnet_credential_length",
                f"the testnet API {label} length is outside the "
                "accepted range; nothing was stored")
    return key, secret


def _marker(vault) -> Dict[str, Any]:
    raw = vault.read(PENDING_SLOT)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {"queued_at": None}
    return parsed if isinstance(parsed, dict) else {"queued_at": None}


def status(vault) -> Dict[str, Any]:
    """Booleans and timestamps only -- safe for the operator surface."""
    marker = _marker(vault)
    enrolled_at = vault.read(ENROLLED_SLOT)
    return {
        "key_set": bool(vault.exists(KEY_SLOT)),
        "secret_set": bool(vault.exists(SECRET_SLOT)),
        "pending_device_transfer": bool(marker),
        "queued_at": marker.get("queued_at"),
        "last_refusal": marker.get("last_refusal") or None,
        "enrolled_at": enrolled_at or None,
        "persistable": bool(vault.is_persistable()),
    }


def submit(vault, api_key: Any, api_secret: Any, *,
           now: Optional[float] = None) -> Dict[str, Any]:
    """Store a submitted pair encrypted and queue device transfer.

    Rollback: a failure part-way restores the previous entries, so a
    half-written pair never reaches the device poll.
    """
    key, secret = validate_pair(api_key, api_secret)
    if not vault.is_persistable():
        raise EnrolmentError(
            "vault_not_persistable",
            "the secrets vault cannot persist on this deployment; "
            "nothing was stored", status_code=503)
    queued_at = float(now if now is not None else time.time())
    previous = {slot: vault.read(slot)
                for slot in (KEY_SLOT, SECRET_SLOT, PENDING_SLOT)}
    try:
        vault.set(KEY_SLOT, key)
        vault.set(SECRET_SLOT, secret)
        vault.set(PENDING_SLOT, json.dumps({"queued_at": queued_at}))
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
            "storing the testnet credentials failed; nothing was queued",
            status_code=503) from exc
    return {"ok": True, **status(vault)}


def pending_payload(vault) -> Dict[str, Any]:
    """The device-pull payload. The ONE place the pair travels.

    Device-token authenticated by the caller route; callers must never
    log this. An incomplete pair is reported pending with empty
    fields so the device refuses it by name instead of guessing.
    """
    marker = _marker(vault)
    if not marker:
        return {"pending": False}
    return {
        "pending": True,
        "queued_at": marker.get("queued_at"),
        "credentials": {
            "api_key": vault.read(KEY_SLOT) or "",
            "api_secret": vault.read(SECRET_SLOT) or "",
        },
    }


def resolve(vault, outcome: str, *, reason: str = "",
            now: Optional[float] = None) -> Dict[str, Any]:
    """Record the device outcome; enrolled erases the cloud copy.

    Idempotent: resolving with nothing pending returns current state.
    A refusal keeps the pair queued for the next poll with the named
    reason recorded (never the material).
    """
    outcome = str(outcome or "").strip().lower()
    if outcome not in ("enrolled", "refused"):
        raise EnrolmentError(
            "bybit_testnet_outcome_invalid",
            "status must be enrolled or refused")
    marker = _marker(vault)
    if not marker:
        return {"ok": True, "already_resolved": True, **status(vault)}
    if outcome == "refused":
        marker["last_refusal"] = str(reason or "refused_by_device")[:200]
        marker["last_refusal_at"] = float(
            now if now is not None else time.time())
        vault.set(PENDING_SLOT, json.dumps(marker))
        return {"ok": True, "already_resolved": False, **status(vault)}
    enrolled_at = float(now if now is not None else time.time())
    vault.set(ENROLLED_SLOT, str(enrolled_at))
    erased = 0
    for slot in (KEY_SLOT, SECRET_SLOT, PENDING_SLOT):
        if vault.delete(slot):
            erased += 1
    return {"ok": True, "already_resolved": False,
            "credential_erased": erased > 0, **status(vault)}


def process_pending_enrolment(client, *, vault=None) -> Dict[str, Any]:
    """One device poll: pull a pending pair into the device vault.

    Returns an outcome dict with booleans/named reasons only. The
    credential is never logged or included in the outcome. A device
    vault that cannot persist refuses by name and leaves the pair
    queued cloud-side for a later poll.
    """
    if vault is None:
        from core.secrets_vault import vault as device_vault

        vault = device_vault
    payload = client.fetch_bybit_testnet_pending()
    if not payload.get("pending"):
        return {"pending": False, "outcome": "none"}
    credentials = payload.get("credentials") or {}
    try:
        key, secret = validate_pair(
            credentials.get("api_key"), credentials.get("api_secret"))
    except EnrolmentError as exc:
        client.resolve_bybit_testnet("refused", reason=exc.code)
        return {"pending": True, "outcome": "refused", "reason": exc.code}
    if not vault.is_persistable():
        client.resolve_bybit_testnet(
            "refused", reason="device_vault_not_persistable")
        return {"pending": True, "outcome": "refused",
                "reason": "device_vault_not_persistable"}
    previous = {slot: vault.read(slot) for slot in SLOTS}
    try:
        vault.set(KEY_SLOT, key)
        vault.set(SECRET_SLOT, secret)
    except Exception:  # noqa: BLE001 - rollback, refuse by name
        for slot, value in previous.items():
            try:
                if value is None:
                    vault.delete(slot)
                else:
                    vault.set(slot, value)
            except Exception:  # noqa: BLE001 - best-effort restore
                pass
        client.resolve_bybit_testnet(
            "refused", reason="device_vault_write_failed")
        return {"pending": True, "outcome": "refused",
                "reason": "device_vault_write_failed"}
    client.resolve_bybit_testnet("enrolled")
    return {"pending": True, "outcome": "enrolled",
            "key_set": bool(vault.exists(KEY_SLOT)),
            "secret_set": bool(vault.exists(SECRET_SLOT))}
