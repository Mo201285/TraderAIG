"""Device identity wiring: cloud enqueue -> device pull -> link guard.

Connects the flag-gated provisioning register
(``accounts.device_identity_provisioning``) to its live callers
without activating it: the cloud route enqueues an owner
*definition* request for the acting principal only, the device
pulls it on the existing poll cadence (before link-sync, so a
freshly provisioned owner can link in the same cycle), applies it
through the provisioning register, and reports applied / refused
(named) / deferred (named, stays pending). The unified entry's
link path consults ``can_link`` only while the flag is on; with
the flag off (the default, and the state today) the guard is
inactive and linking behaves exactly as before --
``owner_not_on_device`` remains the last-resort refusal.

Nothing here transfers a credential, a live consent, a clearance
or trading authority, and nothing invites anyone: enqueue requires
the separate provisioning consent + confirmed identity + active
plan the register already enforces, and every outcome declares
``live_effect: "none"``. Existing owners (the two operators) are
marked provisioned only by an explicit audited call carrying
their cloud identity id, alias, plan and cap -- never guessed by
email or name, and never touching their accounts, clearances or
consents. December accounts are untouched: an already-linked
account bypasses the guard entirely.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from accounts.device_identity_provisioning import (
    DeviceIdentityError, DeviceIdentityProvisioning,
    device_identity_provisioning_enabled_by_env)

__all__ = [
    "cloud_enqueue_identity_request",
    "device_poll_identity_requests",
    "link_guard_verdict",
    "mark_existing_owner_provisioned",
    "pending_identity_requests",
    "resolve_identity_request",
]

_ENQUEUE_FIELDS = (
    "kind", "alias", "plan", "plan_status", "account_cap",
    "consent_given", "consent_ref", "identity_confirmed",
    "invite_ref", "accounts_detached", "reason", "request_ref")


def cloud_enqueue_identity_request(
        session: Any, *, principal: str,
        payload: Dict[str, Any],
        enabled: Optional[bool] = None,
        now: Optional[float] = None) -> Dict[str, Any]:
    """Queue one provisioning request for the acting principal.

    The cloud identity id is the principal itself -- a caller can
    never enqueue provisioning for somebody else, and a payload
    naming a different identity is refused by name. Forbidden
    fields (credential/consent/clearance/email) are refused by
    the register before anything is stored.
    """
    actor = str(principal or "").strip()
    if not actor:
        raise DeviceIdentityError(
            "cloud_identity_required",
            "sign in first; provisioning enqueues for the acting "
            "principal only")
    claimed = str((payload or {}).get("cloud_identity_id")
                  or "").strip()
    if claimed and claimed != actor:
        raise DeviceIdentityError(
            "provisioning_identity_mismatch",
            "a provisioning request is for the acting principal "
            "only; the cloud cannot provision another identity")
    kwargs = {k: payload[k] for k in _ENQUEUE_FIELDS
              if k in (payload or {})}
    kwargs.setdefault("kind", "provision")
    prov = DeviceIdentityProvisioning(session, enabled=enabled)
    return prov.enqueue(
        cloud_identity_id=actor,
        payload={k: v for k, v in (payload or {}).items()
                 if k not in _ENQUEUE_FIELDS
                 and k != "cloud_identity_id"},
        now=now, **kwargs)


def pending_identity_requests(session: Any, *,
                              enabled: Optional[bool] = None,
                              ) -> List[Dict[str, Any]]:
    """Pending queue rows for the device poller (device auth is
    the route's job). Flag off refuses by name."""
    from sqlalchemy import select

    from persistence.models import DeviceIdentitySyncRequestDB

    prov = DeviceIdentityProvisioning(session, enabled=enabled)
    prov._require_enabled()
    rows = session.execute(
        select(DeviceIdentitySyncRequestDB).where(
            DeviceIdentitySyncRequestDB.status == "pending")
        .order_by(
            DeviceIdentitySyncRequestDB.requested_at.asc())
    ).scalars().all()
    return [{
        "request_id": r.request_id, "kind": r.kind,
        "cloud_identity_id": r.cloud_identity_id,
        "alias": r.alias, "plan": r.plan,
        "plan_status": r.plan_status,
        "account_cap": r.account_cap,
        "consent_given": bool(r.consent_given),
        "consent_ref": r.consent_ref,
        "identity_confirmed": bool(r.identity_confirmed),
        "invite_ref": r.invite_ref,
        "accounts_detached": bool(r.accounts_detached),
        "reason": r.reason, "requested_at": r.requested_at,
    } for r in rows]


def resolve_identity_request(
        session: Any, *, request_id: str, status: str,
        outcome_code: str = "",
        enabled: Optional[bool] = None,
        now: Optional[float] = None) -> Dict[str, Any]:
    """Record the device outcome on the cloud queue row.

    ``deferred`` keeps the row pending with the attempt recorded;
    ``applied``/``refused`` are terminal. Idempotent: resolving a
    terminal row returns its current state. Carries no credential.
    """
    from sqlalchemy import select

    from persistence.models import DeviceIdentitySyncRequestDB

    prov = DeviceIdentityProvisioning(session, enabled=enabled)
    prov._require_enabled()
    if status not in ("applied", "refused", "deferred"):
        raise DeviceIdentityError(
            "provisioning_outcome_unknown",
            "status must be applied, refused or deferred")
    row = session.execute(
        select(DeviceIdentitySyncRequestDB).where(
            DeviceIdentitySyncRequestDB.request_id
            == str(request_id or ""))).scalars().first()
    if row is None:
        raise DeviceIdentityError(
            "provisioning_request_unknown",
            "unknown provisioning request")
    if row.status != "pending":
        return {**prov._request(row), "already_resolved": True}
    moment = float(now if now is not None else time.time())
    row.attempts = int(row.attempts or 0) + 1
    row.outcome_code = str(outcome_code or "")
    if status != "deferred":
        row.status = status
        row.resolved_at = moment
    session.commit()
    return {**prov._request(row), "already_resolved": False}


def device_poll_identity_requests(
        client: Any, *, session: Any = None,
        enabled: Optional[bool] = None,
        free_memory_mb: Optional[float] = None,
        now: Optional[float] = None) -> List[Dict[str, Any]]:
    """One device pull cycle over the cloud identity queue.

    Each cloud row is enqueued into the device register under the
    same request reference (idempotent re-delivery) and applied;
    the outcome is reported back. A deferred row stays pending on
    both sides. Flag off: named refusal, nothing fetched, nothing
    written -- the cadence caller treats that as inactive.
    """
    own_session = session is None
    if own_session:
        from persistence.db import make_live_session
        session = make_live_session()
    try:
        prov = DeviceIdentityProvisioning(session, enabled=enabled)
        prov._require_enabled()
        outcomes: List[Dict[str, Any]] = []
        for request in client.fetch_pending_identity_requests():
            ref = str(request.get("request_id") or "")
            kwargs = {k: request[k] for k in _ENQUEUE_FIELDS
                      if k in request and k != "request_ref"}
            prov.enqueue(
                cloud_identity_id=str(
                    request.get("cloud_identity_id") or ""),
                request_ref=ref, now=now, **kwargs)
            applied = prov.process_pending(
                free_memory_mb=free_memory_mb, now=now)
            mine = [o for o in applied
                    if o["request_id"] == ref]
            outcome = mine[0] if mine else {
                "request_id": ref, "status": "pending",
                "outcome_code": "already_resolved_on_device"}
            status = ("deferred" if outcome["status"] == "pending"
                      else outcome["status"])
            reported = True
            try:
                client.resolve_identity_request(
                    ref, status,
                    outcome_code=str(
                        outcome.get("outcome_code") or ""))
            except Exception:  # noqa: BLE001 - re-poll is safe
                reported = False
            outcomes.append({
                "request_id": ref,
                "account_id": "",
                "login": "",
                "kind": "device_identity",
                "status": status,
                "reason": str(outcome.get("outcome_code") or ""),
                "reported": reported,
                "live_effect": "none",
            })
        return outcomes
    finally:
        if own_session:
            session.close()


def link_guard_verdict(
        cloud_identity_id: str, *, current_account_count: int,
        session: Any = None,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """The unified entry's identity guard verdict.

    Flag off: ``guard_active: False`` and no verdict -- linking
    keeps today's behaviour byte-for-byte. Flag on: the register's
    named ``can_link`` verdict decides.
    """
    active = (device_identity_provisioning_enabled_by_env()
              if enabled is None else bool(enabled))
    if not active:
        return {"guard_active": False, "allowed": None,
                "code": "device_identity_provisioning_disabled",
                "live_effect": "none"}
    own_session = session is None
    if own_session:
        from persistence.db import make_live_session
        session = make_live_session()
    try:
        verdict = DeviceIdentityProvisioning(
            session, enabled=True).can_link(
                cloud_identity_id,
                current_account_count=current_account_count)
        return {"guard_active": True, **verdict}
    finally:
        if own_session:
            session.close()


def mark_existing_owner_provisioned(
        session: Any, *, cloud_identity_id: str, alias: str,
        plan: str, account_cap: int, operator_ref: str,
        enabled: Optional[bool] = None,
        now: Optional[float] = None) -> Dict[str, Any]:
    """Mark one existing operator provisioned, audited (design §9).

    Explicit identity id + alias + plan + cap from the operator --
    never guessed by email/name. Touches only the identity
    register: no account, clearance, consent or worker state.
    Idempotent for an already-provisioned owner.
    """
    if not str(operator_ref or "").strip():
        raise DeviceIdentityError(
            "operator_ref_required",
            "marking an existing owner needs the operator "
            "reference for the audit trail")
    prov = DeviceIdentityProvisioning(session, enabled=enabled)
    ref = "existing-owner-%s" % str(cloud_identity_id or "").strip()
    prov.enqueue(
        kind="provision",
        cloud_identity_id=str(cloud_identity_id or "").strip(),
        alias=alias, plan=plan, plan_status="active",
        account_cap=int(account_cap), consent_given=True,
        consent_ref="existing-owner:%s" % operator_ref,
        identity_confirmed=True,
        invite_ref="existing-owner:%s" % operator_ref,
        request_ref=ref, now=now)
    outcomes = prov.process_pending(
        free_memory_mb=10_000.0, now=now)
    mine = [o for o in outcomes if o["request_id"] == ref]
    if not mine:
        owner = prov.owner_for(cloud_identity_id)
        return {"status": "applied",
                "outcome_code": "already_provisioned",
                "owner": owner, "live_effect": "none"}
    return mine[0]
