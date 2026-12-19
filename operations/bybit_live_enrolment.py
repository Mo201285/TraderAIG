"""Operator web enrolment for Bybit LIVE keys (bybit-live slots).

This is deliberately separate from testnet enrolment: distinct slots,
pending marker, routes and device poll. Storage grants no clearance,
consent or execution. The live profile remains advisory, empty-clearance
and triple-locked until separate governance/consent decisions.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from operations import bybit_testnet_enrolment as _base
from operations.bybit_testnet_enrolment import EnrolmentError

SPEC = _base.LIVE
KEY_SLOT = SPEC.key_slot
SECRET_SLOT = SPEC.secret_slot
PENDING_SLOT = SPEC.pending_slot
ENROLLED_SLOT = SPEC.enrolled_slot
SLOTS = SPEC.slots


def validate_pair(api_key: Any, api_secret: Any) -> tuple:
    return _base.validate_pair(api_key, api_secret, SPEC)


def status(vault) -> Dict[str, Any]:
    return _base.status(vault, SPEC)


def submit(vault, api_key: Any, api_secret: Any, *,
           acknowledgement: Any = False,
           now: Optional[float] = None) -> Dict[str, Any]:
    """Store live pair only after explicit no-consent acknowledgement."""
    if acknowledgement is not True:
        raise EnrolmentError(
            "bybit_live_acknowledgement_required",
            "confirm enrolment grants no clearance, consent or execution; "
            "nothing was stored")
    return _base.submit(vault, api_key, api_secret, now=now, spec=SPEC)


def pending_payload(vault) -> Dict[str, Any]:
    return _base.pending_payload(vault, SPEC)


def resolve(vault, outcome: str, *, reason: str = "",
            now: Optional[float] = None) -> Dict[str, Any]:
    return _base.resolve(vault, outcome, reason=reason, now=now, spec=SPEC)


def process_pending_enrolment(client, *, vault=None) -> Dict[str, Any]:
    return _base.process_pending_enrolment(client, vault=vault, spec=SPEC)
