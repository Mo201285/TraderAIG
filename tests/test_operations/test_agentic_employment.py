"""Agentic employment (owner direction 2026-12-16).

Specialised roles at highest safe efficiency: allocation under
caps, shadow/propose-only, resource guard defers by name, edge
breadth scout reads simulation proposals, no authority expands.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.agentic_employment import (  # noqa: E402
    SPECIALISTS, employment_snapshot, plan_assignments,
    specialist_registry)
from operations.agentic_shadow_caller import (  # noqa: E402
    run_shadow_pass)
from operations.agentic_team import (  # noqa: E402
    FORBIDDEN_ACTIONS, TEAMS, AgenticError, AgenticTeam)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import (  # noqa: E402
    AgenticMessageDB, EdgeBreadthSimulationProposalDB)

NOW = 1767225600.0
HEALTHY = {"components": {
    "api": {"status": "Healthy", "ok": True, "mode": "active"}}}


@pytest.fixture()
def session():
    s = bind_test_session()
    for model in (AgenticMessageDB,
                  EdgeBreadthSimulationProposalDB):
        s.query(model).delete()
    s.commit()
    yield s
    for model in (AgenticMessageDB,
                  EdgeBreadthSimulationProposalDB):
        s.query(model).delete()
    s.commit()
    s.close()


def test_roster_covers_all_teams_with_caps():
    registry = specialist_registry()
    assert {r["team_id"] for r in registry} == set(TEAMS)
    assert "edge_breadth_scout" in SPECIALISTS
    for row in registry:
        assert row["state"] == "shadow"
        assert row["mode"] == "propose_only"
        assert row["live_effect"] == "none"
        assert 0 < row["max_per_pass"] <= 6
        assert row["daily_cap"] >= row["max_per_pass"]
        assert row["goal"] and row["input_register"]


def test_plan_priority_caps_and_overflow_named():
    plan = plan_assignments(
        {"risk_veto_analyst": 10, "edge_breadth_scout": 5,
         "ground_health_watcher": 2},
        free_memory_mb=900.0)
    assigned = {a["specialist_id"]: a["assigned"]
                for a in plan["assignments"]}
    assert assigned == {"risk_veto_analyst": 6,
                        "edge_breadth_scout": 3,
                        "ground_health_watcher": 2}
    assert plan["assignments"][0]["specialist_id"] == \
        "risk_veto_analyst"
    states = {(d["specialist_id"], d["state"])
              for d in plan["deferred"]}
    assert ("risk_veto_analyst",
            "specialist_cap_overflow") in states
    assert ("scorecard_error_hunter", "no_evidence") in states
    assert plan["live_effect"] == "none"
    assert set(plan["forbidden_actions"]) == set(FORBIDDEN_ACTIONS)


def test_plan_memory_pressure_defers_non_priority_by_name():
    plan = plan_assignments(
        {"risk_veto_analyst": 2, "edge_breadth_scout": 2},
        free_memory_mb=80.0)
    assigned = {a["specialist_id"] for a in plan["assignments"]}
    assert assigned == {"risk_veto_analyst"}
    deferred = {d["specialist_id"]: d["state"]
                for d in plan["deferred"]}
    assert deferred["edge_breadth_scout"] == \
        "resource_guard_deferred"
    unmeasured = plan_assignments(
        {"edge_breadth_scout": 1}, free_memory_mb=None)
    assert unmeasured["assignments"] == []
    states = {d["specialist_id"]: d["state"]
              for d in unmeasured["deferred"]}
    assert states["edge_breadth_scout"] == "unmeasurable_named"


def test_unknown_specialist_refused_by_name():
    with pytest.raises(AgenticError) as exc:
        plan_assignments({"free_agent": 1}, free_memory_mb=900.0)
    assert exc.value.code == "unknown_specialist"


def test_snapshot_and_team_snapshot_carry_employment(session):
    snap = employment_snapshot(
        {"edge_breadth_scout": 2}, free_memory_mb=900.0)
    scout = [s for s in snap["specialists"]
             if s["specialist_id"] == "edge_breadth_scout"][0]
    assert scout["assignment_state"] == "assigned"
    assert scout["assigned"] == 2
    team_snap = AgenticTeam(session, enabled=True).snapshot()
    assert team_snap["employment"]["specialists"]
    assert team_snap["live_effect"] == "none"


def test_caller_breadth_scout_propose_only_idempotent(session):
    session.add(EdgeBreadthSimulationProposalDB(
        proposal_id="breadth-1", evidence_key="ev-b1",
        cell_id="ict|EURUSD|M15", family="ict", symbol="EURUSD",
        timeframe="M15", strategy_id="eurusd_ict_v1", trades=42,
        ev_r=0.31, pf=1.42, status="proposed_for_simulation",
        next_gate="live_stream_simulation", evidence_json="{}",
        created_at=NOW - 600))
    session.commit()
    result = run_shadow_pass(
        session, health=HEALTHY, free_memory_mb=900.0,
        enabled=True, now=NOW)
    assert result["recorded_count"] == 1
    msg = result["recorded"][0]
    assert msg["team_id"] == "research"
    assert msg["goal"] == "edge_breadth_simulation"
    assert msg["status"] == "awaiting_owner"
    assert msg["requested_action"] == ""
    assert msg["payload"]["specialist_id"] == "edge_breadth_scout"
    assert msg["live_effect"] == "none"
    again = run_shadow_pass(
        session, health=HEALTHY, free_memory_mb=900.0,
        enabled=True, now=NOW)
    assert again["recorded"][0]["message_id"] == msg["message_id"]
    assert session.query(AgenticMessageDB).count() == 1
