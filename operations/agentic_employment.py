"""Agentic employment: specialised roles at highest safe efficiency.

Owner direction 2026-12-16: employ the Agentic teams at their
highest working efficiency. Efficiency here is allocation, not
authority: each of the six shadow teams gets named specialist
roles bound to one project goal, one real input register and one
propose-only output, with hard per-pass/daily caps. A planner
assigns evidence to specialists deterministically -- risk and
execution first, then learning, research (edge breadth),
governance and product/ops -- under the same resource guard
(150MB free line, max 2 concurrent shadow agents). Under memory
pressure or missing measurement non-priority work defers by
name; it never stops the owner's applications and never reads
silence as headroom.

Nothing here expands authority: shadow/propose-only, no live
consent, no Algo Trading toggle, no limit raise, no clearance,
no promotion, no commit/push/merge/publish, no real money, no
token/credits, no return promise, no worker start, no browser
trading, no cloud governance. December accounts stay
monitor-only. Totals are never combined. ``live_effect`` is
always ``"none"``; activation remains the existing
``TRADERAIG_AGENTIC_TEAM`` flag and the owner's tap.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from operations.agentic_team import (
    FORBIDDEN_ACTIONS, RESOURCE_MAX_CONCURRENT,
    RESOURCE_MIN_FREE_MB, RESOURCE_PRIORITY_TEAMS, TEAMS,
    AgenticError, resource_guard)

__all__ = [
    "SPECIALISTS", "employment_snapshot", "plan_assignments",
    "specialist_registry",
]

# priority: lower runs first. caps are messages per pass/day for
# that specialist, inside the caller's 20/pass + 50/team/day caps.
SPECIALISTS: Dict[str, Dict[str, Any]] = {
    "risk_veto_analyst": {
        "team_id": "risk", "priority": 1,
        "name_en": "Risk veto analyst",
        "name_ar": "محلل فيتو المخاطر",
        "goal": "documented_veto",
        "input_register": "veto_records",
        "output": "named_alerts_and_documented_veto",
        "max_per_pass": 6, "daily_cap": 20,
    },
    "execution_truth_auditor": {
        "team_id": "execution", "priority": 2,
        "name_en": "Execution truth auditor",
        "name_ar": "مدقق حقيقة التنفيذ",
        "goal": "truth_chain_reconciliation",
        "input_register": "round_trips_and_scorecards",
        "output": "documented_round_trips_and_scorecards",
        "max_per_pass": 4, "daily_cap": 12,
    },
    "scorecard_error_hunter": {
        "team_id": "learning", "priority": 3,
        "name_en": "Per-execution error hunter",
        "name_ar": "صائد أخطاء كل تنفيذ",
        "goal": "early_error_detection",
        "input_register": "execution_scorecards",
        "output": "proposals_tagged_insufficient_sample_when_short",
        "max_per_pass": 6, "daily_cap": 20,
    },
    "edge_breadth_scout": {
        "team_id": "research", "priority": 4,
        "name_en": "Edge-breadth scout",
        "name_ar": "كشاف اتساع الحافة",
        "goal": "edge_breadth_simulation",
        "input_register": "edge_breadth_simulation_proposals",
        "output": "simulation_proposals_for_governance",
        "max_per_pass": 3, "daily_cap": 9,
    },
    "generation_trigger_analyst": {
        "team_id": "research", "priority": 5,
        "name_en": "Generation-trigger analyst",
        "name_ar": "محلل محفزات التوليد",
        "goal": "generation_proposal_review",
        "input_register": "generation_proposals",
        "output": "candidates_with_evidence_and_gate_file",
        "max_per_pass": 3, "daily_cap": 9,
    },
    "decision_pack_preparer": {
        "team_id": "governance", "priority": 6,
        "name_en": "Decision-pack preparer",
        "name_ar": "مجهز حزم القرار",
        "goal": "owner_waiting_queue",
        "input_register": "generation_and_breadth_proposals",
        "output": "decision_packs_ready_for_owner_tap",
        "max_per_pass": 4, "daily_cap": 12,
    },
    "ground_health_watcher": {
        "team_id": "product_ops", "priority": 7,
        "name_en": "Ground-health watcher",
        "name_ar": "مراقب صحة الأرضية",
        "goal": "ground_health",
        "input_register": "system_health_snapshot",
        "output": "operating_state_and_ground_alerts",
        "max_per_pass": 4, "daily_cap": 12,
    },
}

MAX_MESSAGES_PER_PASS = 20


def specialist_registry() -> List[Dict[str, Any]]:
    """Specialists in priority order, shadow state honest."""
    rows = []
    for specialist_id, spec in sorted(
            SPECIALISTS.items(), key=lambda kv: kv[1]["priority"]):
        rows.append({
            "specialist_id": specialist_id,
            "state": "shadow",
            "authority": "bounded_written",
            "mode": "propose_only",
            "live_effect": "none",
            "team_name_en": TEAMS[spec["team_id"]]["name_en"],
            "team_name_ar": TEAMS[spec["team_id"]]["name_ar"],
            **spec,
        })
    return rows


def plan_assignments(
        evidence_counts: Mapping[str, int],
        free_memory_mb: Optional[float],
        max_messages_per_pass: int = MAX_MESSAGES_PER_PASS,
        ) -> Dict[str, Any]:
    """Assign evidence to specialists, highest efficiency first.

    ``evidence_counts`` maps specialist_id -> waiting evidence
    items. Unknown specialists and forbidden requested actions
    are refused by name (callers pass counts only). Allocation
    respects each specialist's per-pass cap and the pass cap;
    overflow and resource-guard deferrals are named, never
    silent. Zero evidence is ``insufficient_sample``-style idle,
    named ``no_evidence`` -- an idle specialist is not shown
    working.
    """
    unknown = set(evidence_counts) - set(SPECIALISTS)
    if unknown:
        raise AgenticError(
            "unknown_specialist", ",".join(sorted(unknown)))
    assignments: List[Dict[str, Any]] = []
    deferred: List[Dict[str, Any]] = []
    budget = max(0, int(max_messages_per_pass))
    for spec in specialist_registry():
        waiting = max(0, int(evidence_counts.get(
            spec["specialist_id"], 0)))
        base = {
            "specialist_id": spec["specialist_id"],
            "team_id": spec["team_id"],
            "goal": spec["goal"],
            "waiting_evidence": waiting,
            "live_effect": "none",
        }
        if waiting == 0:
            deferred.append({**base, "state": "no_evidence",
                             "assigned": 0})
            continue
        guard = resource_guard(spec["team_id"], free_memory_mb)
        if not guard["allowed"]:
            deferred.append({**base, "state": guard["state"],
                             "reason": guard["reason"],
                             "assigned": 0})
            continue
        assigned = min(waiting, spec["max_per_pass"], budget)
        if assigned <= 0:
            deferred.append({**base, "state": "caller_pass_cap",
                             "assigned": 0})
            continue
        budget -= assigned
        assignments.append({**base, "state": "assigned",
                            "assigned": assigned})
        if waiting > assigned:
            deferred.append({
                **base, "state": "specialist_cap_overflow",
                "assigned": 0,
                "overflow": waiting - assigned})
    return {
        "state": "shadow",
        "mode": "propose_only",
        "assignments": assignments,
        "deferred": deferred,
        "assigned_total": sum(a["assigned"] for a in assignments),
        "max_messages_per_pass": int(max_messages_per_pass),
        "resource_guard": {
            "min_free_mb": RESOURCE_MIN_FREE_MB,
            "max_concurrent_shadow_agents":
                RESOURCE_MAX_CONCURRENT,
            "priority_teams": list(RESOURCE_PRIORITY_TEAMS),
            "free_memory_mb": free_memory_mb,
        },
        "forbidden_actions": list(FORBIDDEN_ACTIONS),
        "live_effect": "none",
        "note": ("efficiency is allocation under caps, not "
                 "authority; learning proposes, governance alone "
                 "decides, December is monitor-only, and the "
                 "cloud never governs"),
    }


def employment_snapshot(
        evidence_counts: Optional[Mapping[str, int]] = None,
        free_memory_mb: Optional[float] = None,
        ) -> Dict[str, Any]:
    """Site/API payload: roster + current assignment plan."""
    plan = plan_assignments(evidence_counts or {}, free_memory_mb)
    by_id = {a["specialist_id"]: a for a in plan["assignments"]}
    deferred = {d["specialist_id"]: d for d in plan["deferred"]
                if d["state"] != "specialist_cap_overflow"}
    specialists = []
    for spec in specialist_registry():
        row = dict(spec)
        live = by_id.get(spec["specialist_id"])
        idle = deferred.get(spec["specialist_id"])
        row["assignment_state"] = (
            live["state"] if live else
            idle["state"] if idle else "no_evidence")
        row["assigned"] = live["assigned"] if live else 0
        row["waiting_evidence"] = (
            live["waiting_evidence"] if live else
            idle["waiting_evidence"] if idle else 0)
        specialists.append(row)
    return {
        "state": "shadow",
        "mode": "propose_only",
        "specialists": specialists,
        "plan": plan,
        "live_effect": "none",
    }
