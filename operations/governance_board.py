"""Governance approval board: queue, evidence, gate, decisions.

Adopted 2026-12-18 (Mohamed tap, approved prototype): one board
where every strategy proposal awaiting governance stands with its
source, evidence (trades / EV / PF / out-of-sample / drawdown /
multiple-testing where recorded, named unavailable where not),
its mandatory live-stream simulation gate state, and its risk
frame -- and where governance records approve / reject / defer
with a written reason into an append-only audit register.

Decision records only: recording an approval promotes nothing,
opens no clearance, grants no live consent and executes nothing.
Promotion, clearance, consent and execution remain their own
separate governed steps. Approval is recordable only when the
proposal carries passed live-stream simulation gate evidence;
a pending or failed gate disables approval by name, while
reject and defer stay recordable. Learning proposes, governance
alone decides; the cloud never governs -- on a deployment whose
proposal registers are empty or unreadable the board names that
state instead of inventing a queue.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Optional

DECISIONS = ("approve", "reject", "defer")
SOURCES = ("edge_breadth", "generation")

# Standing owner risk frame shown beside every proposal; a board
# decision never loosens it.
RISK_FRAME = {
    "risk_per_trade_pct": 1.0,
    "daily_loss_pct": 3.0,
    "trailing_drawdown_pct": 10.0,
    "note": ("standing owner limits 1%/3%/10%; a board decision "
             "changes no limit, opens no clearance and grants "
             "no live consent"),
}


class GovernanceBoardError(Exception):
    """Named refusal; ``code`` is the stable machine name."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _loads(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _num(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def gate_state(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Mandatory live-stream simulation gate, from recorded evidence.

    Passed only when a simulation result is recorded as passed;
    failed when recorded as failed; otherwise pending -- the
    gate has not been run or its evidence has not been recorded
    on the proposal, and approval stays disabled either way.
    """
    sim = evidence.get("live_stream_simulation")
    if not isinstance(sim, dict):
        sim = evidence.get("simulation")
    if isinstance(sim, dict) and sim.get("passed") is True:
        return {
            "gate": "live_stream_simulation",
            "state": "gate_passed",
            "approve_enabled": True,
            "reason": None,
            "checks": sim.get("checks") or [],
        }
    if isinstance(sim, dict) and sim.get("passed") is False:
        return {
            "gate": "live_stream_simulation",
            "state": "gate_failed",
            "approve_enabled": False,
            "reason": str(sim.get("reason") or "criteria_not_met"),
            "checks": sim.get("checks") or [],
        }
    return {
        "gate": "live_stream_simulation",
        "state": "gate_pending",
        "approve_enabled": False,
        "reason": "simulation_gate_evidence_not_recorded",
        "checks": [],
    }


def _evidence_view(row: Any, evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Evidence exactly as recorded; absent fields named, not zeroed."""
    oos = evidence.get("oos") if isinstance(
        evidence.get("oos"), dict) else {}
    view = {
        "trades": getattr(row, "trades", None),
        "ev_r": _num(getattr(row, "ev_r", None)),
        "pf": _num(getattr(row, "pf", None)),
        "oos_ev_r": _num(
            oos.get("ev_r", evidence.get("oos_ev_r"))),
        "oos_trades": oos.get(
            "trades", evidence.get("oos_trades")),
        "max_drawdown_pct": _num(evidence.get(
            "max_drawdown_pct",
            evidence.get("drawdown_pct"))),
        "multiple_testing": evidence.get("multiple_testing"),
        "cost_model": evidence.get("cost_model"),
        "selection": evidence.get("selection"),
    }
    view["unavailable"] = [
        key for key in ("oos_ev_r", "max_drawdown_pct",
                        "multiple_testing")
        if view.get(key) is None]
    return view


def proposal_view(source: str, row: Any,
                  decisions: List[Dict[str, Any]]) -> Dict[str, Any]:
    evidence = _loads(getattr(row, "evidence_json", "{}"))
    gate = gate_state(evidence)
    latest = decisions[-1] if decisions else None
    return {
        "source": source,
        "proposal_id": str(getattr(row, "proposal_id", "")),
        "family": getattr(row, "family", None) or getattr(
            row, "family_key", ""),
        "symbol": getattr(row, "symbol", "") or "",
        "timeframe": getattr(row, "timeframe", "") or "",
        "strategy_id": getattr(row, "strategy_id", "") or "",
        "status": getattr(row, "status", "") or "",
        "next_gate": getattr(
            row, "next_gate", "live_stream_simulation"),
        "created_at": getattr(row, "created_at", 0.0) or 0.0,
        "evidence": _evidence_view(row, evidence),
        "gate": gate,
        "risk": dict(RISK_FRAME),
        "decision": latest,
        "decisions": decisions,
        "live_effect": "none",
    }


def decision_view(row: Any) -> Dict[str, Any]:
    return {
        "decision_id": str(getattr(row, "decision_id", "")),
        "proposal_source": getattr(row, "proposal_source", ""),
        "proposal_id": getattr(row, "proposal_id", ""),
        "decision": getattr(row, "decision", ""),
        "reason": getattr(row, "reason", "") or "",
        "decided_by": getattr(row, "decided_by", "") or "",
        "gate_state": getattr(row, "gate_state", "") or "",
        "created_at": getattr(row, "created_at", 0.0) or 0.0,
        "live_effect": "none",
    }


def build_board(edge_rows, generation_rows,
                decision_rows) -> Dict[str, Any]:
    """Assemble the queue from proposal registers + decision audit."""
    by_proposal: Dict[Any, List[Dict[str, Any]]] = {}
    audit = [decision_view(r) for r in decision_rows]
    audit.sort(key=lambda d: d["created_at"])
    for entry in audit:
        by_proposal.setdefault(
            (entry["proposal_source"], entry["proposal_id"]),
            []).append(entry)
    queue = [
        proposal_view(
            "edge_breadth", row,
            by_proposal.get(
                ("edge_breadth", str(row.proposal_id)), []))
        for row in edge_rows
    ] + [
        proposal_view(
            "generation", row,
            by_proposal.get(
                ("generation", str(row.proposal_id)), []))
        for row in generation_rows
    ]
    queue.sort(key=lambda p: p["created_at"], reverse=True)
    counts = {
        "total": len(queue),
        "awaiting_decision": sum(
            1 for p in queue if p["decision"] is None),
        "approve_enabled": sum(
            1 for p in queue if p["gate"]["approve_enabled"]),
        "gate_pending": sum(
            1 for p in queue
            if p["gate"]["state"] == "gate_pending"),
        "gate_failed": sum(
            1 for p in queue
            if p["gate"]["state"] == "gate_failed"),
        "decided": sum(
            1 for p in queue if p["decision"] is not None),
    }
    return {
        "ok": True,
        "authority": "governance_decision_register_only",
        "live_effect": "none",
        "state": "active" if queue else "queue_empty",
        "queue": queue,
        "audit": list(reversed(audit)),
        "counts": counts,
        "note": ("learning proposes, governance alone decides; a "
                 "recorded approval promotes nothing, opens no "
                 "clearance, grants no live consent and executes "
                 "nothing -- each remains its own governed step"),
    }


def board_snapshot(session, limit: int = 100) -> Dict[str, Any]:
    """Read the registers; unreadable tables are named, not zeroed."""
    from persistence.models import (  # noqa: PLC0415
        EdgeBreadthSimulationProposalDB, GenerationProposalDB,
        GovernanceDecisionDB)

    limit = max(1, min(int(limit), 500))
    try:
        edge_rows = (
            session.query(EdgeBreadthSimulationProposalDB)
            .order_by(
                EdgeBreadthSimulationProposalDB.created_at.desc())
            .limit(limit).all())
        generation_rows = (
            session.query(GenerationProposalDB)
            .order_by(GenerationProposalDB.created_at.desc())
            .limit(limit).all())
        decision_rows = (
            session.query(GovernanceDecisionDB)
            .order_by(GovernanceDecisionDB.created_at.desc())
            .limit(limit).all())
    except Exception:  # noqa: BLE001 - missing table is named
        session.rollback()
        return {
            "ok": True,
            "authority": "governance_decision_register_only",
            "live_effect": "none",
            "state": "unmeasurable_named",
            "queue": [],
            "audit": [],
            "counts": {},
            "note": ("proposal/decision registers unreadable on "
                     "this deployment; the cloud never governs "
                     "and no queue is invented"),
        }
    return build_board(edge_rows, generation_rows, decision_rows)


def validate_decision(source: str, decision: str, reason: str,
                      gate: Dict[str, Any]) -> None:
    """Named refusals before any decision row is written."""
    if source not in SOURCES:
        raise GovernanceBoardError("unknown_proposal_source")
    if decision not in DECISIONS:
        raise GovernanceBoardError("unknown_decision")
    if not str(reason or "").strip():
        raise GovernanceBoardError("decision_reason_required")
    if decision == "approve" and not gate.get("approve_enabled"):
        raise GovernanceBoardError(
            "approve_disabled_gate_not_passed:"
            + str(gate.get("state") or "gate_pending"))


def record_decision(session, *, source: str, proposal_id: str,
                    decision: str, reason: str,
                    decided_by: str = "",
                    now: Optional[float] = None) -> Dict[str, Any]:
    """Record one governance decision; records only, acts on nothing."""
    from persistence.models import (  # noqa: PLC0415
        EdgeBreadthSimulationProposalDB, GenerationProposalDB,
        GovernanceDecisionDB)

    model = {
        "edge_breadth": EdgeBreadthSimulationProposalDB,
        "generation": GenerationProposalDB,
    }.get(source)
    if model is None:
        raise GovernanceBoardError("unknown_proposal_source")
    row = (
        session.query(model)
        .filter(model.proposal_id == proposal_id)
        .first())
    if row is None:
        raise GovernanceBoardError("proposal_not_found")
    evidence = _loads(getattr(row, "evidence_json", "{}"))
    gate = gate_state(evidence)
    validate_decision(source, decision, reason, gate)
    stamp = float(now if now is not None else time.time())
    decision_id = hashlib.sha256(
        f"{source}:{proposal_id}:{decision}:{stamp}:"
        f"{reason}".encode("utf-8")).hexdigest()[:32]
    record = GovernanceDecisionDB(
        decision_id=decision_id,
        proposal_source=source,
        proposal_id=proposal_id,
        decision=decision,
        reason=str(reason).strip(),
        decided_by=str(decided_by or "")[:128],
        gate_state=gate["state"],
        evidence_json=json.dumps(
            _evidence_view(row, evidence), default=str),
        created_at=stamp,
    )
    session.add(record)
    session.commit()
    return decision_view(record)
