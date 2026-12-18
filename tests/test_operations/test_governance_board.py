"""Governance approval board (2026-12-18).

Queue with evidence/gate/risk, approve/reject/defer with a
written reason into an append-only audit register. Approval is
disabled until live-stream simulation gate evidence has passed;
a recorded decision promotes nothing, opens no clearance,
grants no live consent and executes nothing.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.governance_board import (  # noqa: E402
    GovernanceBoardError, board_snapshot, gate_state,
    record_decision)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import (  # noqa: E402
    EdgeBreadthSimulationProposalDB, GenerationProposalDB,
    GovernanceDecisionDB)

NOW = 1767225600.0
TABLES = (EdgeBreadthSimulationProposalDB, GenerationProposalDB,
          GovernanceDecisionDB)


@pytest.fixture()
def session():
    s = bind_test_session()
    for table in TABLES:
        s.query(table).delete()
    s.commit()
    yield s
    for table in TABLES:
        s.query(table).delete()
    s.commit()
    s.close()


def _seed(session, proposal_id="p1", evidence=None):
    session.add(EdgeBreadthSimulationProposalDB(
        proposal_id=proposal_id,
        evidence_key=f"e-{proposal_id}",
        cell_id="channel_breakout:GBPUSD:H1",
        family="channel_breakout", symbol="GBPUSD",
        timeframe="H1", strategy_id="s1", trades=71,
        ev_r=0.216, pf=1.372,
        status="proposed_for_simulation",
        next_gate="live_stream_simulation",
        evidence_json=json.dumps(evidence or {}),
        created_at=NOW))
    session.commit()


def test_gate_states_from_recorded_evidence_only():
    assert gate_state({})["state"] == "gate_pending"
    assert gate_state({})["approve_enabled"] is False
    failed = gate_state({"live_stream_simulation": {
        "passed": False, "reason": "criteria_not_met"}})
    assert failed["state"] == "gate_failed"
    assert failed["approve_enabled"] is False
    passed = gate_state({"live_stream_simulation": {
        "passed": True, "checks": []}})
    assert passed["state"] == "gate_passed"
    assert passed["approve_enabled"] is True


def test_board_queue_evidence_risk_and_named_unavailable(session):
    _seed(session)
    board = board_snapshot(session)
    assert board["live_effect"] == "none"
    assert board["counts"]["total"] == 1
    assert board["counts"]["gate_pending"] == 1
    assert board["counts"]["approve_enabled"] == 0
    proposal = board["queue"][0]
    assert proposal["evidence"]["ev_r"] == 0.216
    assert proposal["evidence"]["oos_ev_r"] is None
    assert "oos_ev_r" in proposal["evidence"]["unavailable"]
    assert proposal["risk"]["risk_per_trade_pct"] == 1.0
    assert proposal["decision"] is None


def test_approve_refused_until_gate_passes(session):
    _seed(session)
    with pytest.raises(GovernanceBoardError) as exc:
        record_decision(
            session, source="edge_breadth", proposal_id="p1",
            decision="approve", reason="looks good", now=NOW)
    assert exc.value.code.startswith(
        "approve_disabled_gate_not_passed")
    assert session.query(GovernanceDecisionDB).count() == 0


def test_reason_required_and_unknown_proposal_named(session):
    _seed(session)
    with pytest.raises(GovernanceBoardError) as exc:
        record_decision(
            session, source="edge_breadth", proposal_id="p1",
            decision="defer", reason="  ", now=NOW)
    assert exc.value.code == "decision_reason_required"
    with pytest.raises(GovernanceBoardError) as exc:
        record_decision(
            session, source="edge_breadth", proposal_id="nope",
            decision="defer", reason="wait", now=NOW)
    assert exc.value.code == "proposal_not_found"


def test_defer_then_approve_after_gate_pass_audit_append_only(
        session):
    _seed(session, evidence={"live_stream_simulation": {
        "passed": True, "checks": [{"name": "ev_r",
                                    "passed": True}]},
        "oos": {"ev_r": 0.5592, "trades": 22},
        "max_drawdown_pct": 4.73})
    deferred = record_decision(
        session, source="edge_breadth", proposal_id="p1",
        decision="defer", reason="await Dec 20 reading",
        decided_by="owner", now=NOW)
    assert deferred["live_effect"] == "none"
    approved = record_decision(
        session, source="edge_breadth", proposal_id="p1",
        decision="approve", reason="gate passed, evidence held",
        decided_by="owner", now=NOW + 60)
    assert approved["gate_state"] == "gate_passed"
    board = board_snapshot(session)
    proposal = board["queue"][0]
    assert proposal["decision"]["decision"] == "approve"
    assert len(proposal["decisions"]) == 2
    assert len(board["audit"]) == 2
    # Recording acted on nothing: proposal status untouched.
    row = session.query(
        EdgeBreadthSimulationProposalDB).first()
    assert row.status == "proposed_for_simulation"
