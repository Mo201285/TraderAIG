"""Read-only operator surface: edge breadth + device identity.

Adopted 2026-12-16 (Mohamed tap): the operator sees edge-breadth
simulation proposals and device-identity owners/audit in one
place. Display only -- a proposal promotes nothing and opens no
clearance (the live-stream simulation gate stays mandatory, then
governance decides), and an owner row is a definition, never a
credential, live consent or clearance. Aliases only: cloud
identity ids, emails and account logins never leave this module.
The cloud never governs; with a flag off the state is named,
never rendered as zero proposals or zero owners.
"""
from __future__ import annotations

from typing import Dict, List


def _limit(limit: int) -> int:
    return max(1, min(int(limit), 500))


def edge_breadth_snapshot(session, limit: int = 100) -> Dict:
    """Persisted simulation proposals, newest first, read-only."""
    from operations.edge_breadth import (  # noqa: PLC0415
        edge_breadth_enabled_by_env)

    base = {
        "ok": True,
        "authority": "propose_only",
        "live_effect": "none",
        "next_gate": "live_stream_simulation",
        "note": ("proposals await the live-stream simulation gate "
                 "and a governance decision; nothing here promotes "
                 "or clears a strategy"),
    }
    if not edge_breadth_enabled_by_env():
        return {
            **base,
            "enabled": False,
            "state": "edge_breadth_disabled",
            "proposals": [],
            "counts_by_status": {},
        }
    from persistence.models import (  # noqa: PLC0415
        EdgeBreadthSimulationProposalDB)

    try:
        rows = (
            session.query(EdgeBreadthSimulationProposalDB)
            .order_by(
                EdgeBreadthSimulationProposalDB.created_at.desc())
            .limit(_limit(limit))
            .all()
        )
    except Exception:  # noqa: BLE001 - missing table is named
        session.rollback()
        return {
            **base,
            "enabled": True,
            "state": "unmeasurable_named",
            "proposals": [],
            "counts_by_status": {},
        }
    proposals: List[Dict] = []
    counts: Dict[str, int] = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
        proposals.append({
            "proposal_id": row.proposal_id,
            "cell_id": row.cell_id,
            "family": row.family,
            "symbol": row.symbol,
            "timeframe": row.timeframe,
            "strategy_id": row.strategy_id,
            "trades": row.trades,
            "ev_r": row.ev_r,
            "pf": row.pf,
            "status": row.status,
            "next_gate": row.next_gate,
            "created_at": row.created_at,
            "live_effect": "none",
        })
    return {
        **base,
        "enabled": True,
        "state": "active",
        "proposals": proposals,
        "counts_by_status": counts,
    }


def device_identity_snapshot(session, limit: int = 100) -> Dict:
    """Provisioned owners, sync queue and audit, aliases only."""
    from accounts.device_identity_provisioning import (  # noqa: PLC0415
        device_identity_provisioning_enabled_by_env)

    base = {
        "ok": True,
        "authority": "monitoring_only",
        "live_effect": "none",
        "note": ("identity is defined in the cloud and provisioned "
                 "on the device; the cloud never governs and no "
                 "row here is a credential, consent or clearance"),
    }
    if not device_identity_provisioning_enabled_by_env():
        return {
            **base,
            "enabled": False,
            "state": "device_identity_provisioning_disabled",
            "owners": [],
            "sync_requests": [],
            "audit": [],
            "pending_count": 0,
        }
    from persistence.models import (  # noqa: PLC0415
        DeviceIdentityAuditDB, DeviceIdentitySyncRequestDB,
        DeviceOwnerDB)

    try:
        owner_rows = (
            session.query(DeviceOwnerDB)
            .order_by(DeviceOwnerDB.alias.asc())
            .limit(_limit(limit))
            .all()
        )
        request_rows = (
            session.query(DeviceIdentitySyncRequestDB)
            .order_by(
                DeviceIdentitySyncRequestDB.requested_at.desc())
            .limit(_limit(limit))
            .all()
        )
        audit_rows = (
            session.query(DeviceIdentityAuditDB)
            .order_by(DeviceIdentityAuditDB.created_at.desc())
            .limit(_limit(limit))
            .all()
        )
    except Exception:  # noqa: BLE001 - missing table is named
        session.rollback()
        return {
            **base,
            "enabled": True,
            "state": "unmeasurable_named",
            "owners": [],
            "sync_requests": [],
            "audit": [],
            "pending_count": 0,
        }
    alias_by_identity = {
        row.cloud_identity_id: (row.alias or "unknown_alias")
        for row in owner_rows
    }
    owners = [{
        "alias": row.alias or "unknown_alias",
        "plan": row.plan,
        "plan_status": row.plan_status,
        "account_cap": row.account_cap,
        "state": row.state,
        "generation": row.generation,
        "last_sync_at": row.last_sync_at,
        "live_effect": "none",
    } for row in owner_rows]
    sync_requests = [{
        "alias": row.alias or alias_by_identity.get(
            row.cloud_identity_id, "unknown_alias"),
        "kind": row.kind,
        "plan": row.plan,
        "plan_status": row.plan_status,
        "status": row.status,
        "outcome_code": row.outcome_code,
        "attempts": row.attempts,
        "requested_at": row.requested_at,
        "resolved_at": row.resolved_at,
        "live_effect": "none",
    } for row in request_rows]
    audit = [{
        "alias": alias_by_identity.get(
            row.cloud_identity_id, "unknown_alias"),
        "event": row.event,
        "outcome_code": row.outcome_code,
        "request_ref": row.request_ref,
        "created_at": row.created_at,
        "live_effect": "none",
    } for row in audit_rows]
    return {
        **base,
        "enabled": True,
        "state": "active",
        "owners": owners,
        "sync_requests": sync_requests,
        "audit": audit,
        "pending_count": sum(
            1 for r in sync_requests if r["status"] == "pending"),
    }
