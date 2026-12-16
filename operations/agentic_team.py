"""Agentic AI team, shadow phase: registry + documented audit log.

Design adopted 2026-12-16 (agentic-ai-team/design.md): a disciplined
extension of the existing org board, not a parallel system. The
shadow phase observes and writes a log with no live effect, behind
``TRADERAIG_AGENTIC_TEAM`` (default off):

* six teams with written bounded authority -- what each owns, what
  it never owns, and its only output. The eleven org-board
  departments map under them; an appointed employee is never shown
  live, only a real live component with its named gap;
* documented communication, never free chat: every message/task is
  attributed to a team, a goal and (optionally) one account, carries
  an evidence reference, and holds a named status (proposed /
  in_review / awaiting_owner / rejected_named). A decision is the
  owner's tap alone -- recording ``decided`` here is refused by
  name, and silence is never read as a decision;
* no agent ever grants live consent, toggles Algo Trading, raises
  the 1%/3%/10% risk limits, opens a clearance, promotes a
  strategy, commits/pushes/merges/publishes, touches real money,
  issues a token or credits, or promises a return. A message asking
  for any of those is refused by name, not queued;
* totals are never combined across accounts or users (a
  multi-account message is refused), there is no cross-user
  learning, and December-clearance accounts are monitor-only: a
  proposal touching their execution is refused, observation and
  alert messages are recorded as ``december_monitor_only``;
* a resource guard defers shadow work by name under memory
  pressure (the device runs at 46-71MB free of 2GB) and caps
  concurrent shadow agents, execution/risk first. It never stops
  the owner's own applications;
* ``live_effect`` is always ``"none"``: the shadow log writes only
  its own audit table, trades nothing, governs nothing (the cloud
  never governs), and a recording failure never breaks execution.

Later phases (propose-only queue, narrow named automated actions)
are separate gated builds behind recorded criteria.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from persistence.models import AgenticMessageDB

__all__ = [
    "ENV_FLAG",
    "TEAMS",
    "TEAM_IDS",
    "MESSAGE_KINDS",
    "STATUSES",
    "FORBIDDEN_ACTIONS",
    "AgenticError",
    "AgenticTeam",
    "agentic_enabled_by_env",
    "resource_guard",
    "team_registry",
]

ENV_FLAG = "TRADERAIG_AGENTIC_TEAM"

# The six teams (design section 2). ``state`` is honest: shadow for
# every team in this phase; live components are named with their
# gap, appointed departments are mapped, never shown live.
TEAMS: Dict[str, Dict[str, Any]] = {
    "research": {
        "name_en": "Research & Generation",
        "name_ar": "البحث والتوليد",
        "owns": ["hypotheses", "m15_h1_generation_net_of_costs",
                 "venue_retest", "live_stream_simulation"],
        "never": ["stage_promotion", "clearance", "live_execution"],
        "output": "candidates_with_evidence_and_gate_file",
        "departments": ["Research and Learning"],
        "live_components": ["strategy_lab_registry"],
        "named_gap": "no production strategy yet; breadth about one",
    },
    "governance": {
        "name_en": "Governance",
        "name_ar": "الحوكمة",
        "owns": ["evidence_completeness_check",
                 "promotion_clearance_file_preparation",
                 "owner_waiting_queue"],
        "never": ["the_decision_itself", "self_approval"],
        "output": "decision_packs_ready_for_owner_tap",
        "departments": ["Governance and Risk", "Audit and Evidence",
                        "Owner Office and Executive Management"],
        "live_components": ["governor_risk_enforcement",
                            "truth_chain_reconciliation"],
        "named_gap": "decision packs are prepared by hand today",
    },
    "risk": {
        "name_en": "Risk",
        "name_ar": "المخاطر",
        "owns": ["exposure_monitoring", "veto_reports",
                 "limit_alerts",
                 "existing_safety_rule_stops_only"],
        "never": ["raise_a_limit", "override_a_veto",
                  "new_stop_authority"],
        "output": "named_alerts_and_documented_veto",
        "departments": ["Governance and Risk",
                        "Tournament Monitoring"],
        "live_components": ["governor_risk_enforcement",
                            "risk_monitor_veto"],
        "named_gap": "veto rows do not join rejected orders yet",
    },
    "execution": {
        "name_en": "Execution",
        "name_ar": "التنفيذ",
        "owns": ["engines_inside_clearance_and_limits",
                 "truth_chain", "settlement"],
        "never": ["worker_start_host_only",
                  "order_outside_clearance",
                  "trading_from_browser"],
        "output": "documented_round_trips_and_scorecards",
        "departments": ["Execution and Trading",
                        "Tournament Monitoring"],
        "live_components": ["live_engine", "host_supervision"],
        "named_gap": "cex bound but idle; okx live triple-locked",
    },
    "learning": {
        "name_en": "Learning",
        "name_ar": "التعلم",
        "owns": ["per_execution_scorecards",
                 "daily_propose_only_link",
                 "early_error_detection",
                 "evidence_threshold_generation_triggers"],
        "never": ["parameter_change", "promotion", "limit_change",
                  "cross_user_learning"],
        "output": "proposals_tagged_insufficient_sample_when_short",
        "departments": ["Research and Learning"],
        "live_components": ["per_execution_scorecards",
                            "daily_learning_link"],
        "named_gap": "signal/gates/order stages unmeasurable_named",
    },
    "product_ops": {
        "name_en": "Product & Operations",
        "name_ar": "المنتج والتشغيل",
        "owns": ["site_and_cloud", "identity_and_entitlements",
                 "backup", "health_and_memory_monitoring"],
        "never": ["publish_without_owner_tap",
                  "governance_on_cloud",
                  "stop_owner_applications"],
        "output": "operating_state_and_ground_alerts",
        "departments": ["Infrastructure and Operations",
                        "Identity and Entitlements",
                        "Development and Engineering",
                        "Marketing and Offers",
                        "HR and Hiring"],
        "live_components": ["host_supervision", "cognito_identity",
                            "cloud_backup_chain"],
        "named_gap": "device memory choke unresolved",
    },
}
TEAM_IDS = tuple(TEAMS)

MESSAGE_KINDS = ("observation", "alert", "veto", "proposal",
                 "decision_pack", "task", "handoff")
# ``decided`` is deliberately absent: the decision is the owner's
# tap, recorded by governance, never self-recorded by a team.
STATUSES = ("proposed", "in_review", "awaiting_owner",
            "rejected_named")

# Actions no agent ever takes (design section 1). A message whose
# requested action is one of these is refused by name.
FORBIDDEN_ACTIONS = (
    "grant_live_consent",
    "toggle_algo_trading",
    "raise_risk_limit",
    "open_clearance",
    "promote_strategy",
    "commit",
    "push",
    "merge",
    "publish",
    "touch_real_money",
    "issue_token",
    "issue_credits",
    "promise_return",
    "start_worker",
    "trade_from_browser",
    "govern_on_cloud",
    "stop_owner_application",
)

# Proposal kinds that would touch an account's execution; refused
# for December-protected accounts (monitor-only, design section 5).
_EXECUTION_TOUCHING = ("proposal", "decision_pack", "task")

# Resource guard (design section 5): below the Host guard's 150MB
# free-memory line, shadow work defers by name; execution and risk
# keep priority. Concurrent shadow agents are capped.
RESOURCE_MIN_FREE_MB = 150.0
RESOURCE_MAX_CONCURRENT = 2
RESOURCE_PRIORITY_TEAMS = ("execution", "risk")


def agentic_enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0").strip().lower() in (
        "1", "true", "yes", "on")


class AgenticError(RuntimeError):
    """Named refusal: ``code`` is the machine-readable reason."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def team_registry() -> List[Dict[str, Any]]:
    """The six teams with bounded authority, shadow state honest."""
    return [
        {"team_id": team_id, "state": "shadow",
         "authority": "bounded_written", "live_effect": "none",
         **{k: (list(v) if isinstance(v, list) else v)
            for k, v in spec.items()}}
        for team_id, spec in TEAMS.items()
    ]


def resource_guard(team_id: str, free_memory_mb: Optional[float],
                   active_shadow_agents: int = 0) -> Dict[str, Any]:
    """May shadow work for ``team_id`` run now? Named deferral.

    Missing measurement is named ``unmeasurable_named`` and defers
    non-priority teams -- never read as headroom. Priority teams
    (execution, risk) bypass the concurrency cap, never the
    owner's applications.
    """
    if team_id not in TEAMS:
        raise AgenticError("unknown_team", team_id)
    priority = team_id in RESOURCE_PRIORITY_TEAMS
    if free_memory_mb is None:
        return {
            "team_id": team_id, "allowed": priority,
            "state": "unmeasurable_named",
            "reason": "free_memory_unmeasured",
            "live_effect": "none",
        }
    if float(free_memory_mb) < RESOURCE_MIN_FREE_MB and not priority:
        return {
            "team_id": team_id, "allowed": False,
            "state": "resource_guard_deferred",
            "reason": "memory_pressure",
            "free_memory_mb": float(free_memory_mb),
            "min_free_mb": RESOURCE_MIN_FREE_MB,
            "live_effect": "none",
        }
    if (int(active_shadow_agents) >= RESOURCE_MAX_CONCURRENT
            and not priority):
        return {
            "team_id": team_id, "allowed": False,
            "state": "resource_guard_deferred",
            "reason": "shadow_concurrency_cap",
            "max_concurrent": RESOURCE_MAX_CONCURRENT,
            "live_effect": "none",
        }
    return {
        "team_id": team_id, "allowed": True, "state": "allowed",
        "reason": "priority_team" if priority else "within_guard",
        "free_memory_mb": float(free_memory_mb),
        "live_effect": "none",
    }


def _employment() -> Dict[str, Any]:
    # Local import: employment builds on this registry.
    from operations.agentic_employment import employment_snapshot
    return employment_snapshot()


class AgenticTeam:
    """Shadow audit log: documented messages/tasks, no live effect."""

    def __init__(self, session: Session,
                 enabled: Optional[bool] = None) -> None:
        self._session = session
        self._enabled = (agentic_enabled_by_env()
                         if enabled is None else bool(enabled))

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise AgenticError(
                "agentic_team_disabled",
                "shadow phase is flag-gated and the flag is off")

    def record(self, message: Dict[str, Any],
               now: Optional[float] = None) -> Dict[str, Any]:
        """Record one documented shadow message/task.

        Refuses by name: unknown team/kind/status, a forbidden
        requested action, a self-recorded decision, a missing
        evidence reference, a multi-account message (totals are
        never combined), and an execution-touching proposal for a
        December-protected account. Idempotent per
        (team_id, message_ref) when a ref is supplied.
        """
        self._require_enabled()
        team_id = str(message.get("team_id") or "").strip()
        if team_id not in TEAMS:
            raise AgenticError("unknown_team", team_id or "missing")
        kind = str(message.get("kind") or "").strip()
        if kind not in MESSAGE_KINDS:
            raise AgenticError("unknown_message_kind", kind)
        status = str(message.get("status") or "proposed").strip()
        if status == "decided":
            raise AgenticError(
                "agentic_decision_owner_only",
                "a decision is the owner tap, never self-recorded")
        if status not in STATUSES:
            raise AgenticError("unknown_status", status)
        action = str(message.get("requested_action") or "").strip()
        if action in FORBIDDEN_ACTIONS:
            raise AgenticError(
                "agentic_forbidden_action",
                f"{action} is the owner's alone; present it as an "
                "option with a recommendation instead")
        evidence_ref = str(message.get("evidence_ref") or "").strip()
        if not evidence_ref:
            raise AgenticError(
                "evidence_ref_required",
                "documented communication carries an evidence "
                "reference, never a free opinion")
        accounts = message.get("account_ids")
        if isinstance(accounts, Sequence) and not isinstance(
                accounts, (str, bytes)) and len(accounts) > 1:
            raise AgenticError(
                "agentic_never_combined",
                "one account per message; totals are never combined")
        account_id = str(message.get("account_id") or "").strip()
        if not account_id and accounts:
            account_id = str(list(accounts)[0]).strip()
        december = bool(message.get("december_protected"))
        if december and kind in _EXECUTION_TOUCHING:
            raise AgenticError(
                "december_monitor_only",
                "December accounts are monitor-only; no proposal "
                "touches their execution")
        message_ref = str(message.get("message_ref") or "").strip()
        if message_ref:
            existing = self._session.execute(
                select(AgenticMessageDB).where(
                    AgenticMessageDB.team_id == team_id,
                    AgenticMessageDB.message_ref == message_ref)
            ).scalars().first()
            if existing is not None:
                return self._as_dict(existing)
        row = AgenticMessageDB(
            message_id=uuid.uuid4().hex,
            message_ref=message_ref or uuid.uuid4().hex,
            team_id=team_id,
            kind=kind,
            status=status,
            goal=str(message.get("goal") or ""),
            account_id=account_id,
            evidence_ref=evidence_ref,
            requested_action=action,
            summary=str(message.get("summary") or ""),
            mode=("december_monitor_only" if december
                  else "shadow"),
            payload_json=json.dumps(
                message.get("payload") or {}, ensure_ascii=False),
            created_at=float(now if now is not None else time.time()),
        )
        self._session.add(row)
        self._session.commit()
        return self._as_dict(row)

    def messages(self, team_id: Optional[str] = None,
                 limit: int = 100) -> List[Dict[str, Any]]:
        """Audit log, newest first, optionally one team."""
        query = select(AgenticMessageDB).order_by(
            AgenticMessageDB.created_at.desc())
        if team_id:
            if team_id not in TEAMS:
                raise AgenticError("unknown_team", team_id)
            query = query.where(
                AgenticMessageDB.team_id == team_id)
        rows = self._session.execute(
            query.limit(max(1, min(int(limit), 500)))
        ).scalars().all()
        return [self._as_dict(row) for row in rows]

    def waiting_queue(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Decision packs awaiting the owner's tap. Display only:
        nothing here decides, and silence decides nothing."""
        rows = self._session.execute(
            select(AgenticMessageDB).where(
                AgenticMessageDB.status == "awaiting_owner")
            .order_by(AgenticMessageDB.created_at.asc())
            .limit(max(1, min(int(limit), 500)))
        ).scalars().all()
        return [self._as_dict(row) for row in rows]

    def snapshot(self, limit: int = 100) -> Dict[str, Any]:
        """Shadow surface payload: registry, log, waiting queue.

        Counts are per team (messages, not money); account totals
        are never combined because no account figure is carried.
        """
        self._require_enabled()
        log = self.messages(limit=limit)
        counts = {team_id: 0 for team_id in TEAM_IDS}
        for entry in log:
            counts[entry["team_id"]] += 1
        teams = []
        for team in team_registry():
            teams.append({**team,
                          "messages_in_window":
                              counts[team["team_id"]]})
        return {
            "enabled": True,
            "state": "shadow",
            "authority": "bounded_written",
            "live_effect": "none",
            "teams": teams,
            "messages": log,
            "waiting_queue": self.waiting_queue(limit=limit),
            "employment": _employment(),
            "resource_guard": {
                "min_free_mb": RESOURCE_MIN_FREE_MB,
                "max_concurrent_shadow_agents":
                    RESOURCE_MAX_CONCURRENT,
                "priority_teams": list(RESOURCE_PRIORITY_TEAMS),
            },
            "note": ("shadow phase observes and writes a documented "
                     "log only; learning proposes, governance alone "
                     "decides, and the cloud never governs"),
        }

    @staticmethod
    def _as_dict(row: AgenticMessageDB) -> Dict[str, Any]:
        try:
            payload = json.loads(row.payload_json or "{}")
        except (TypeError, ValueError):
            payload = {}
        return {
            "message_id": row.message_id,
            "message_ref": row.message_ref or "",
            "team_id": row.team_id,
            "kind": row.kind,
            "status": row.status,
            "goal": row.goal,
            "account_id": row.account_id,
            "evidence_ref": row.evidence_ref,
            "requested_action": row.requested_action,
            "summary": row.summary,
            "mode": row.mode,
            "payload": payload,
            "live_effect": "none",
            "created_at": row.created_at,
        }
