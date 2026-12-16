"""Device identity provisioning (design adopted 2026-12-16).

The missing bridge between a cloud identity and a real link: a
new user registers in the cloud (Cognito) and links through the
unified MT5 entry, but the device does not know the owner and
refuses by name (``owner_not_on_device`` in
``accounts.link_sync``). This module is the explicit, measured
provisioning step the design chose (option 3): invite accepted +
confirmed cloud identity + active plan + a separate provisioning
consent enqueue a sync request; the device applies it on the
sync cadence and only then does linking open. Behind
``TRADERAIG_DEVICE_IDENTITY_PROVISIONING`` (default off): with
the flag off every entry point refuses by name and touches no
table -- activation is a separate decision, and no invitation
may precede it.

What provisioning transfers is an owner *definition* only: cloud
identity id, alias, plan snapshot, the standing risk template
(1% per trade / 3% daily / 10% trailing drawdown -- a template,
never looser) and the cloud-declared account cap. It never
transfers a credential, a live consent, a clearance or trading
authority: the queue schema has no such field, a payload
carrying one is refused by name, and every outcome declares
``live_effect: "none"`` and monitoring-only. A provisioned owner
starts monitoring-only; each account still passes its own gates
(unified entry, verification, empty clearance, separate consent,
Host-only worker start). December accounts are untouched: this
module reads and writes only its own three tables.

Plan sync updates the template/cap for *new* accounts only;
existing accounts never change silently, and no update may raise
risk above the standing caps. An inactive plan suspends the
owner (no new link; existing accounts to monitoring-only is the
consent-revocation rule's job, declared here, not performed).
Revocation needs the owner's accounts detached first; credential
erasure from the device vault is declared as a caller step, not
performed or claimed here. Re-provisioning after revocation is a
new explicit request with new consent and a new invite reference,
audit-linked to the previous generation -- never a silent
revival. Resource choke defers provisioning by name
(``device_capacity_deferred``); suspend/revoke are safety
transitions and bypass the guard. Every transition is audited
with identity id and alias only -- no email, no credential.
Totals are never combined across owners.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from operations.account_profile import OWNER_LIMITS
from persistence.models import (
    DeviceIdentityAuditDB,
    DeviceIdentitySyncRequestDB,
    DeviceOwnerDB,
)

__all__ = [
    "ENV_FLAG",
    "KINDS",
    "PLANS",
    "DeviceIdentityError",
    "DeviceIdentityProvisioning",
    "device_identity_provisioning_enabled_by_env",
]

ENV_FLAG = "TRADERAIG_DEVICE_IDENTITY_PROVISIONING"

KIND_PROVISION = "provision"
KIND_PLAN_UPDATE = "plan_update"
KIND_SUSPEND = "suspend"
KIND_REVOKE = "revoke"
KINDS = (KIND_PROVISION, KIND_PLAN_UPDATE,
         KIND_SUSPEND, KIND_REVOKE)

PLANS = ("free", "starter", "pro", "institutional")
ACTIVE_PLAN_STATUSES = ("active",)

STATE_PROVISIONED = "provisioned"
STATE_SUSPENDED = "suspended"
STATE_REVOKED = "revoked"

#: Resource floor shared with the agentic/generation guards: below
#: it, provisioning defers by name (the 2026-12-13/14 choke).
MIN_FREE_MB = 150.0

#: Payload keys provisioning must never carry (design §0/§1): a
#: credential, a live consent, a clearance or trading authority
#: arriving here is refused by name, never stored or forwarded.
FORBIDDEN_PAYLOAD_KEYS = (
    "password", "credential", "credentials", "api_key",
    "api_secret", "secret", "token", "session_token",
    "live_consent", "consent_live", "clearance", "cleared",
    "algo_trading", "worker_start", "email",
)


def device_identity_provisioning_enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0").strip().lower() in (
        "1", "true", "yes", "on")


class DeviceIdentityError(RuntimeError):
    """Named refusal: ``code`` is the machine-readable reason."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _risk_template() -> Dict[str, float]:
    """The standing owner template; a plan may be stricter in its
    own profile, never looser than these caps."""
    return {
        "per_trade_pct": float(OWNER_LIMITS["per_trade_pct"]),
        "daily_pct": float(OWNER_LIMITS["daily_pct"]),
        "trailing_dd_pct": float(OWNER_LIMITS["trailing_dd_pct"]),
    }


class DeviceIdentityProvisioning:
    """Provisioning queue + owner register over one DB session.

    ``enabled=None`` reads the env flag (default off). Tests pass
    ``enabled=True`` explicitly; production callers must not --
    the flag is the activation decision, not yet taken.
    """

    def __init__(self, session: Session,
                 enabled: Optional[bool] = None) -> None:
        self._session = session
        self._enabled = \
            device_identity_provisioning_enabled_by_env() \
            if enabled is None else bool(enabled)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise DeviceIdentityError(
                "device_identity_provisioning_disabled",
                "device identity provisioning is behind a flag "
                "and not activated")

    # -- audit ----------------------------------------------------
    def _audit(self, *, cloud_identity_id: str, event: str,
               outcome_code: str = "", owner_id: str = "",
               request_ref: str = "",
               detail: Optional[Dict[str, Any]] = None,
               now: float) -> None:
        self._session.add(DeviceIdentityAuditDB(
            audit_id=uuid.uuid4().hex,
            cloud_identity_id=cloud_identity_id,
            owner_id=owner_id,
            event=event,
            outcome_code=outcome_code,
            request_ref=request_ref,
            detail_json=json.dumps(detail or {}),
            created_at=now))

    # -- enqueue (cloud side of the queue) ------------------------
    def enqueue(self, *, kind: str, cloud_identity_id: str,
                alias: str = "", plan: str = "",
                plan_status: str = "",
                account_cap: Optional[int] = None,
                consent_given: bool = False,
                consent_ref: str = "",
                identity_confirmed: bool = False,
                invite_ref: str = "",
                accounts_detached: bool = False,
                reason: str = "",
                request_ref: str = "",
                payload: Optional[Dict[str, Any]] = None,
                now: Optional[float] = None) -> Dict[str, Any]:
        """Queue one provisioning request (idempotent by ref).

        A payload carrying a credential / live consent / clearance
        / email key is refused by name before anything is stored:
        the queue schema has no such field by design.
        """
        self._require_enabled()
        moment = float(now if now is not None else time.time())
        if kind not in KINDS:
            raise DeviceIdentityError(
                "provisioning_kind_unknown",
                "kind must be one of %s" % (", ".join(KINDS)))
        identity_id = str(cloud_identity_id or "").strip()
        if not identity_id:
            raise DeviceIdentityError(
                "cloud_identity_required",
                "provisioning needs the cloud identity id")
        forbidden = [k for k in (payload or {})
                     if str(k).strip().lower()
                     in FORBIDDEN_PAYLOAD_KEYS]
        if forbidden:
            raise DeviceIdentityError(
                "provisioning_forbidden_field",
                "provisioning never carries %s; credentials, "
                "live consent and clearance live in their own "
                "registers" % ", ".join(sorted(forbidden)))
        ref = str(request_ref or "").strip() \
            or ("dip_%s" % uuid.uuid4().hex)
        existing = self._session.execute(
            select(DeviceIdentitySyncRequestDB).where(
                DeviceIdentitySyncRequestDB.request_id == ref)
        ).scalars().first()
        if existing is not None:
            if existing.cloud_identity_id != identity_id \
                    or existing.kind != kind:
                raise DeviceIdentityError(
                    "duplicate_identity_conflict",
                    "request reference already queued for a "
                    "different identity/kind")
            return {**self._request(existing),
                    "already_queued": True}
        row = DeviceIdentitySyncRequestDB(
            request_id=ref,
            kind=kind,
            cloud_identity_id=identity_id,
            alias=str(alias or "").strip(),
            plan=str(plan or "").strip().lower(),
            plan_status=str(plan_status or "").strip().lower(),
            account_cap=(None if account_cap is None
                         else int(account_cap)),
            consent_given=bool(consent_given),
            consent_ref=str(consent_ref or ""),
            identity_confirmed=bool(identity_confirmed),
            invite_ref=str(invite_ref or ""),
            accounts_detached=bool(accounts_detached),
            reason=str(reason or ""),
            status="pending",
            requested_at=moment)
        self._session.add(row)
        self._audit(
            cloud_identity_id=identity_id,
            event="provisioning_requested",
            outcome_code=kind, request_ref=ref,
            detail={"alias": row.alias, "plan": row.plan},
            now=moment)
        self._session.commit()
        return {**self._request(row), "already_queued": False}

    # -- device apply ---------------------------------------------
    def process_pending(
            self, *, free_memory_mb: Optional[float] = None,
            now: Optional[float] = None) -> List[Dict[str, Any]]:
        """One device sync pass over the pending queue.

        Provision/plan-update defer by name under resource choke
        (measured below the floor, or unmeasured -- never read as
        headroom); suspend/revoke are safety transitions and
        apply regardless. Refusals are terminal and named; a
        deferred row stays pending with the attempt recorded.
        """
        self._require_enabled()
        moment = float(now if now is not None else time.time())
        measured = free_memory_mb
        if measured is None:
            from operations.generation_sync import (
                free_memory_mb as _probe)
            measured = _probe()
        rows = self._session.execute(
            select(DeviceIdentitySyncRequestDB).where(
                DeviceIdentitySyncRequestDB.status == "pending")
            .order_by(
                DeviceIdentitySyncRequestDB.requested_at.asc())
        ).scalars().all()
        outcomes: List[Dict[str, Any]] = []
        for row in rows:
            outcomes.append(self._apply(
                row, free_memory_mb=measured, now=moment))
        return outcomes

    def _owner(self, cloud_identity_id: str
               ) -> Optional[DeviceOwnerDB]:
        return self._session.execute(
            select(DeviceOwnerDB).where(
                DeviceOwnerDB.cloud_identity_id
                == cloud_identity_id)).scalars().first()

    def _finish(self, row: DeviceIdentitySyncRequestDB, *,
                status: str, outcome_code: str, now: float,
                owner: Optional[DeviceOwnerDB] = None,
                detail: Optional[Dict[str, Any]] = None,
                ) -> Dict[str, Any]:
        row.status = status
        row.outcome_code = outcome_code
        row.attempts = int(row.attempts or 0) + 1
        if status != "pending":
            row.resolved_at = now
        self._audit(
            cloud_identity_id=row.cloud_identity_id,
            event="provisioning_%s" % status,
            outcome_code=outcome_code,
            owner_id=(owner.owner_id if owner else ""),
            request_ref=row.request_id,
            detail={"kind": row.kind, "alias": row.alias,
                    **(detail or {})},
            now=now)
        self._session.commit()
        result: Dict[str, Any] = {
            "request_id": row.request_id,
            "kind": row.kind,
            "cloud_identity_id": row.cloud_identity_id,
            "status": status,
            "outcome_code": outcome_code,
            "attempts": row.attempts,
            "monitoring_only": True,
            "live_effect": "none",
            "owner": self._owner_view(owner) if owner else None,
        }
        result.update(detail or {})
        return result

    def _apply(self, row: DeviceIdentitySyncRequestDB, *,
               free_memory_mb: Optional[float],
               now: float) -> Dict[str, Any]:
        owner = self._owner(row.cloud_identity_id)
        if row.kind in (KIND_PROVISION, KIND_PLAN_UPDATE):
            if free_memory_mb is None:
                return self._finish(
                    row, status="pending",
                    outcome_code="unmeasurable_named", now=now,
                    owner=owner,
                    detail={"deferred": "device_capacity_deferred",
                            "reason": "free_memory_unmeasured"})
            if float(free_memory_mb) < MIN_FREE_MB:
                return self._finish(
                    row, status="pending",
                    outcome_code="device_capacity_deferred",
                    now=now, owner=owner,
                    detail={"deferred": "device_capacity_deferred",
                            "free_memory_mb": float(free_memory_mb),
                            "min_free_mb": MIN_FREE_MB})
        handler = {
            KIND_PROVISION: self._apply_provision,
            KIND_PLAN_UPDATE: self._apply_plan_update,
            KIND_SUSPEND: self._apply_suspend,
            KIND_REVOKE: self._apply_revoke,
        }[row.kind]
        return handler(row, owner=owner, now=now)

    def _refuse(self, row, *, code: str, now: float,
                owner=None) -> Dict[str, Any]:
        return self._finish(row, status="refused",
                            outcome_code=code, now=now, owner=owner)

    def _apply_provision(self, row, *, owner, now):
        if not row.consent_given:
            return self._refuse(
                row, code="provisioning_consent_required",
                now=now, owner=owner)
        if not row.identity_confirmed:
            return self._refuse(
                row, code="identity_unconfirmed",
                now=now, owner=owner)
        if row.plan not in PLANS:
            return self._refuse(
                row, code="plan_unknown", now=now, owner=owner)
        if row.plan_status not in ACTIVE_PLAN_STATUSES:
            return self._refuse(
                row, code="plan_inactive", now=now, owner=owner)
        if not row.alias:
            return self._refuse(
                row, code="alias_required", now=now, owner=owner)
        clash = self._session.execute(
            select(DeviceOwnerDB).where(
                DeviceOwnerDB.alias == row.alias,
                DeviceOwnerDB.cloud_identity_id
                != row.cloud_identity_id,
                DeviceOwnerDB.state != STATE_REVOKED)
        ).scalars().first()
        if clash is not None:
            return self._refuse(
                row, code="duplicate_alias_conflict",
                now=now, owner=owner)
        if owner is not None and owner.state == STATE_PROVISIONED:
            owner.last_sync_ref = row.request_id
            owner.last_sync_at = now
            owner.updated_at = now
            return self._finish(
                row, status="applied",
                outcome_code="already_provisioned", now=now,
                owner=owner)
        if owner is not None and owner.state == STATE_SUSPENDED:
            return self._refuse(
                row, code="owner_suspended", now=now, owner=owner)
        reprovision = owner is not None  # revoked: new generation
        if reprovision and row.invite_ref \
                and row.invite_ref == owner.invite_ref:
            return self._refuse(
                row,
                code="reprovision_requires_new_invite",
                now=now, owner=owner)
        if owner is None:
            owner = DeviceOwnerDB(
                owner_id=uuid.uuid4().hex,
                cloud_identity_id=row.cloud_identity_id,
                generation=1, created_at=now)
            self._session.add(owner)
        else:
            owner.generation = int(owner.generation or 1) + 1
        owner.alias = row.alias
        owner.plan = row.plan
        owner.plan_status = row.plan_status
        owner.risk_template_json = json.dumps(_risk_template())
        owner.account_cap = row.account_cap
        owner.state = STATE_PROVISIONED
        owner.consent_ref = row.consent_ref
        owner.invite_ref = row.invite_ref
        owner.last_sync_ref = row.request_id
        owner.last_sync_at = now
        owner.updated_at = now
        return self._finish(
            row, status="applied",
            outcome_code=("reprovisioned" if reprovision
                          else "provisioned"),
            now=now, owner=owner,
            detail={"generation": owner.generation,
                    "linking_open": True})

    def _apply_plan_update(self, row, *, owner, now):
        if owner is None:
            return self._refuse(
                row, code="owner_not_on_device", now=now)
        if owner.state == STATE_REVOKED:
            return self._refuse(
                row, code="owner_revoked", now=now, owner=owner)
        if row.plan and row.plan not in PLANS:
            return self._refuse(
                row, code="plan_unknown", now=now, owner=owner)
        # Template/cap for NEW accounts only; existing accounts
        # never change silently, and risk never rises above the
        # standing caps (the template is re-stamped, not loosened).
        if row.plan:
            owner.plan = row.plan
        if row.plan_status:
            owner.plan_status = row.plan_status
        if row.account_cap is not None:
            owner.account_cap = row.account_cap
        owner.risk_template_json = json.dumps(_risk_template())
        if owner.plan_status not in ACTIVE_PLAN_STATUSES:
            owner.state = STATE_SUSPENDED
            code = "plan_inactive_suspended"
        elif owner.state == STATE_SUSPENDED:
            owner.state = STATE_PROVISIONED
            code = "plan_active_resumed"
        else:
            code = "plan_updated"
        owner.last_sync_ref = row.request_id
        owner.last_sync_at = now
        owner.updated_at = now
        return self._finish(
            row, status="applied", outcome_code=code, now=now,
            owner=owner,
            detail={"existing_accounts_unchanged": True,
                    "risk_template": _risk_template()})

    def _apply_suspend(self, row, *, owner, now):
        if owner is None:
            return self._refuse(
                row, code="owner_not_on_device", now=now)
        if owner.state == STATE_REVOKED:
            return self._refuse(
                row, code="owner_revoked", now=now, owner=owner)
        already = owner.state == STATE_SUSPENDED
        owner.state = STATE_SUSPENDED
        owner.last_sync_ref = row.request_id
        owner.last_sync_at = now
        owner.updated_at = now
        return self._finish(
            row, status="applied",
            outcome_code=("already_suspended" if already
                          else "suspended"),
            now=now, owner=owner,
            detail={"new_linking_blocked": True,
                    "existing_accounts": "monitoring_only_by_"
                    "consent_rule_not_performed_here",
                    "reason": row.reason})

    def _apply_revoke(self, row, *, owner, now):
        if owner is None:
            return self._refuse(
                row, code="owner_not_on_device", now=now)
        if owner.state == STATE_REVOKED:
            return self._finish(
                row, status="applied",
                outcome_code="already_revoked", now=now,
                owner=owner)
        if not row.accounts_detached:
            return self._refuse(
                row, code="revoke_accounts_attached",
                now=now, owner=owner)
        owner.state = STATE_REVOKED
        owner.last_sync_ref = row.request_id
        owner.last_sync_at = now
        owner.updated_at = now
        return self._finish(
            row, status="applied", outcome_code="revoked",
            now=now, owner=owner,
            detail={"credential_erasure": "required_by_caller_"
                    "not_performed_here",
                    "audit_retained": True,
                    "reason": row.reason})

    # -- reads / link guard ---------------------------------------
    def can_link(self, cloud_identity_id: str, *,
                 current_account_count: int) -> Dict[str, Any]:
        """May this owner link another account? Named verdict.

        This is the guard the unified entry consults once wired;
        ``owner_not_on_device`` remains the last-resort refusal
        for any link arriving without provisioning.
        """
        self._require_enabled()
        owner = self._owner(str(cloud_identity_id or "").strip())
        base = {"cloud_identity_id": cloud_identity_id,
                "monitoring_only": True, "live_effect": "none"}
        if owner is None:
            return {**base, "allowed": False,
                    "code": "owner_not_on_device"}
        if owner.state == STATE_SUSPENDED:
            return {**base, "allowed": False,
                    "code": "owner_suspended",
                    "owner": self._owner_view(owner)}
        if owner.state == STATE_REVOKED:
            return {**base, "allowed": False,
                    "code": "owner_revoked",
                    "owner": self._owner_view(owner)}
        if owner.account_cap is None:
            return {**base, "allowed": False,
                    "code": "account_cap_unmeasured",
                    "owner": self._owner_view(owner)}
        if int(current_account_count) >= int(owner.account_cap):
            return {**base, "allowed": False,
                    "code": "account_cap_reached",
                    "owner": self._owner_view(owner)}
        return {**base, "allowed": True, "code": "allowed",
                "owner": self._owner_view(owner)}

    def owner_for(self, cloud_identity_id: str
                  ) -> Optional[Dict[str, Any]]:
        self._require_enabled()
        owner = self._owner(str(cloud_identity_id or "").strip())
        return self._owner_view(owner) if owner else None

    def audit_for(self, cloud_identity_id: str,
                  limit: int = 100) -> List[Dict[str, Any]]:
        """One identity's audit trail, newest first. There is
        deliberately no cross-owner read."""
        self._require_enabled()
        rows = self._session.execute(
            select(DeviceIdentityAuditDB).where(
                DeviceIdentityAuditDB.cloud_identity_id
                == str(cloud_identity_id or "").strip())
            .order_by(DeviceIdentityAuditDB.created_at.desc())
            .limit(max(1, int(limit)))).scalars().all()
        return [{
            "event": r.event,
            "outcome_code": r.outcome_code,
            "request_ref": r.request_ref,
            "detail": json.loads(r.detail_json or "{}"),
            "created_at": r.created_at,
        } for r in rows]

    @staticmethod
    def _request(row: DeviceIdentitySyncRequestDB
                 ) -> Dict[str, Any]:
        return {
            "request_id": row.request_id,
            "kind": row.kind,
            "cloud_identity_id": row.cloud_identity_id,
            "alias": row.alias,
            "plan": row.plan,
            "plan_status": row.plan_status,
            "account_cap": row.account_cap,
            "status": row.status,
            "outcome_code": row.outcome_code,
            "attempts": row.attempts,
            "monitoring_only": True,
            "live_effect": "none",
            "requested_at": row.requested_at,
        }

    @staticmethod
    def _owner_view(owner: DeviceOwnerDB) -> Dict[str, Any]:
        return {
            "owner_id": owner.owner_id,
            "cloud_identity_id": owner.cloud_identity_id,
            "alias": owner.alias,
            "plan": owner.plan,
            "plan_status": owner.plan_status,
            "risk_template": json.loads(
                owner.risk_template_json or "{}"),
            "account_cap": owner.account_cap,
            "state": owner.state,
            "generation": owner.generation,
            "last_sync_ref": owner.last_sync_ref,
            "last_sync_at": owner.last_sync_at,
            "monitoring_only": True,
            "live_effect": "none",
            "created_at": owner.created_at,
            "updated_at": owner.updated_at,
        }
