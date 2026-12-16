"""Generation sync with per-execution learning (design phase 4).

Design adopted 2026-12-16 (per-execution-learning/design.md §5,
profitability-market-trust/plan.md §1): generation is triggered by
pre-registered scorecard evidence, not by the Sunday cycle alone --
and the Sunday cycle remains as the comprehensive audit, never
replaced. Behind ``TRADERAIG_GENERATION_SYNC`` (default off):

* triggers are evidence thresholds over ONE account's scorecards
  for one strategy/symbol family: >=30 closed tagged trades since
  the last generation touching the family, executed-cost deviation
  over the model in >=10 trades, or a registered gate-rejection
  ratio over evaluated signals. Below threshold the state is
  ``insufficient_sample`` -- named, never raised as evidence;
* a fired trigger records a generation *proposal/job* only. It
  runs no lab cycle itself, writes no registry entry, promotes
  nothing, opens no clearance, and changes no risk limit:
  ``live_effect`` is always ``"none"`` and any requested
  promotion/clearance action is refused by name. Generated output,
  when governance later runs it, still enters research and passes
  M15/H1 net-of-cost validation, live-stream simulation, and a
  governance decision -- in that order, however urgent the trigger;
* hard caps: a minimum interval between proposals touching the
  same family, a daily proposal cap, a declared compute cap per
  proposal, and the agentic resource guard (generation never
  competes with execution for the device's memory -- the
  2026-12-13/14 choke lesson). Deferral is named, never silent;
* December-clearance accounts are monitor-only: scorecards from a
  December-protected account never fire a generation proposal that
  could replace their execution;
* totals are never combined across accounts or users, and there
  is no cross-user learning here.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from operations.agentic_team import resource_guard
from persistence.models import ExecutionScorecardDB, GenerationProposalDB

__all__ = [
    "ENV_FLAG",
    "TRIGGERS",
    "GenerationSyncError",
    "GenerationThresholds",
    "GenerationSync",
    "evaluate_triggers",
    "free_memory_mb",
    "generation_sync_enabled_by_env",
]

ENV_FLAG = "TRADERAIG_GENERATION_SYNC"

TRIGGER_CLOSED_TRADES = "closed_trades_threshold"
TRIGGER_COST_DEVIATION = "cost_deviation_threshold"
TRIGGER_GATE_REJECTION = "gate_rejection_threshold"
TRIGGERS = (TRIGGER_CLOSED_TRADES, TRIGGER_COST_DEVIATION,
            TRIGGER_GATE_REJECTION)

# Actions a generation proposal may never request (design §5,
# profitability plan §0): governance alone decides these.
FORBIDDEN_ACTIONS = (
    "stage_promotion", "clearance", "live_consent",
    "risk_limit_change", "real_money", "return_promise",
)


def generation_sync_enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0").strip().lower() in (
        "1", "true", "yes", "on")


def free_memory_mb() -> Optional[float]:
    """Free physical memory in MB, stdlib only; None when the
    measurement is unavailable -- named unmeasurable by the
    resource guard, never read as headroom."""
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return float(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    try:
        import ctypes

        class _MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = _MemoryStatus()
        status.dwLength = ctypes.sizeof(_MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(
                ctypes.byref(status)):
            return status.ullAvailPhys / (1024.0 * 1024.0)
    except Exception:  # noqa: BLE001 -- unmeasurable is named
        pass
    return None


class GenerationSyncError(RuntimeError):
    """Named refusal: ``code`` is the machine-readable reason."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class GenerationThresholds:
    """Pre-registered thresholds (design §5): set before seeing the
    outcome, changed only with a documented reason and a new
    baseline -- never tuned to the result."""

    closed_trades_min: int = 30
    cost_deviation_min_trades: int = 10
    gate_rejection_ratio: float = 0.8
    gate_min_signals: int = 10
    min_interval_seconds: float = 86400.0    # one day per family
    daily_proposal_cap: int = 3
    compute_cap_variants: int = 40           # declared, per proposal


def _family_key(account_id: str, strategy_id: str,
                symbol: str) -> str:
    return "%s|%s|%s" % (account_id, strategy_id, symbol)


def evaluate_triggers(
        scorecards: Sequence[Dict[str, Any]],
        thresholds: Optional[GenerationThresholds] = None,
        ) -> Dict[str, Any]:
    """Which evidence triggers fire over one family's cards (pure).

    Cards must belong to one account and one strategy/symbol
    family; combining accounts is refused by name. December
    monitor-only cards never fire. ``tagged`` counts cards whose
    signal stage carries a timeframe -- untagged legacy evidence
    cannot trigger tagged generation.
    """
    th = thresholds or GenerationThresholds()
    accounts = {str(c.get("account_id") or "") for c in scorecards}
    if len(accounts) > 1:
        raise GenerationSyncError(
            "generation_never_combined",
            "generation evidence is per account; totals never "
            "combine")
    families = {(str(c.get("strategy_id") or ""),
                 str(c.get("symbol") or "")) for c in scorecards}
    if len(families) > 1:
        raise GenerationSyncError(
            "generation_family_required",
            "evaluate one strategy/symbol family at a time")
    december = any(c.get("mode") == "december_monitor_only"
                   for c in scorecards)
    tagged = 0
    cost_hits = 0
    gate_signals = 0.0
    gate_rejections = 0
    for card in scorecards:
        stages = card.get("stages") or {}
        signal_ev = (stages.get("signal") or {}).get(
            "evidence") or {}
        if str(signal_ev.get("timeframe") or ""):
            tagged += 1
        if "cost_model_underestimate" in (
                card.get("deviations") or []):
            cost_hits += 1
        gates_ev = (stages.get("gates") or {}).get(
            "evidence") or {}
        signals = gates_ev.get("signals_evaluated")
        if isinstance(signals, (int, float)) \
                and not isinstance(signals, bool):
            gate_signals += float(signals)
            gate_rejections += len(
                gates_ev.get("rejections") or [])
    gate_ratio = (gate_rejections / gate_signals
                  if gate_signals > 0 else None)
    fired: List[str] = []
    if not december:
        if tagged >= th.closed_trades_min:
            fired.append(TRIGGER_CLOSED_TRADES)
        if cost_hits >= th.cost_deviation_min_trades:
            fired.append(TRIGGER_COST_DEVIATION)
        if gate_signals >= th.gate_min_signals \
                and gate_ratio is not None \
                and gate_ratio > th.gate_rejection_ratio:
            fired.append(TRIGGER_GATE_REJECTION)
    strategy_id, symbol = next(iter(families), ("", ""))
    return {
        "account_id": next(iter(accounts), ""),
        "strategy_id": strategy_id,
        "symbol": symbol,
        "mode": ("december_monitor_only" if december
                 else "propose_only"),
        "cards_in_window": len(scorecards),
        "tagged_closed_trades": tagged,
        "cost_deviation_trades": cost_hits,
        "gate_signals_evaluated": gate_signals,
        "gate_rejection_ratio": gate_ratio,
        "triggers_fired": fired,
        "sample_state": ("december_monitor_only" if december
                         else "sufficient" if fired
                         else "insufficient_sample"),
        "sunday_audit": "retained",
        "live_effect": "none",
    }


class GenerationSync:
    """Proposal register over one DB session, behind the flag.

    ``enabled=None`` reads the env flag (default off). Tests pass
    ``enabled=True`` explicitly; production callers must not -- the
    flag is the activation decision, and it is not taken yet.
    """

    def __init__(self, session: Session,
                 enabled: Optional[bool] = None,
                 thresholds: Optional[GenerationThresholds] = None,
                 ) -> None:
        self._session = session
        self._enabled = generation_sync_enabled_by_env() \
            if enabled is None else bool(enabled)
        self._thresholds = thresholds or GenerationThresholds()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise GenerationSyncError(
                "generation_sync_disabled",
                "generation sync is behind a flag and not "
                "activated")

    def evaluate_account_family(
            self, account_id: str, strategy_id: str, symbol: str,
            *, free_memory_mb: Optional[float] = None,
            active_shadow_agents: int = 0,
            requested_action: str = "",
            now: Optional[float] = None) -> Dict[str, Any]:
        """Evaluate one family's scorecards; record a proposal if
        a trigger fires and every cap/guard allows. Never raises
        for a deferral -- deferral is a named state in the result.
        """
        self._require_enabled()
        if requested_action in FORBIDDEN_ACTIONS:
            raise GenerationSyncError(
                "generation_forbidden_action",
                "a generation proposal cannot request %s; "
                "governance alone decides" % requested_action)
        rows = self._session.execute(
            select(ExecutionScorecardDB).where(
                ExecutionScorecardDB.account_id == account_id,
                ExecutionScorecardDB.strategy_id == strategy_id,
                ExecutionScorecardDB.symbol == symbol)
            .order_by(ExecutionScorecardDB.created_at.asc())
        ).scalars().all()
        cards = [{
            "account_id": r.account_id,
            "strategy_id": r.strategy_id, "symbol": r.symbol,
            "mode": r.mode,
            "stages": json.loads(r.stages_json or "{}"),
            "deviations": json.loads(r.deviations_json or "[]"),
            "created_at": r.created_at,
        } for r in rows]
        verdict = evaluate_triggers(cards, self._thresholds)
        result: Dict[str, Any] = {
            **verdict, "proposal": None, "deferred": None,
            "auto_promotion": False, "auto_clearance": False,
        }
        if verdict["mode"] == "december_monitor_only":
            result["deferred"] = "december_monitor_only"
            return result
        if not verdict["triggers_fired"]:
            return result
        moment = float(now if now is not None else time.time())
        family = _family_key(account_id, strategy_id, symbol)
        evidence_key = hashlib.sha256(
            ("%s|%s|%d|%d" % (
                family, ",".join(verdict["triggers_fired"]),
                verdict["tagged_closed_trades"],
                verdict["cost_deviation_trades"])
             ).encode()).hexdigest()
        existing = self._session.execute(
            select(GenerationProposalDB).where(
                GenerationProposalDB.evidence_key == evidence_key)
        ).scalars().first()
        if existing is not None:
            result["proposal"] = self._proposal(
                existing, already_recorded=True)
            return result
        guard = resource_guard(
            "research", free_memory_mb, active_shadow_agents)
        if not guard["allowed"]:
            result["deferred"] = guard["state"]
            result["resource_guard"] = guard
            return result
        recent = self._session.execute(
            select(GenerationProposalDB).where(
                GenerationProposalDB.family_key == family)
            .order_by(GenerationProposalDB.created_at.desc())
        ).scalars().first()
        if recent is not None and moment - recent.created_at \
                < self._thresholds.min_interval_seconds:
            result["deferred"] = "generation_min_interval"
            return result
        day_start = moment - (moment % 86400.0)
        today = self._session.execute(
            select(GenerationProposalDB).where(
                GenerationProposalDB.created_at >= day_start)
        ).scalars().all()
        if len(today) >= self._thresholds.daily_proposal_cap:
            result["deferred"] = "generation_daily_cap"
            return result
        row = GenerationProposalDB(
            proposal_id=uuid.uuid4().hex,
            evidence_key=evidence_key,
            family_key=family,
            account_id=account_id,
            strategy_id=strategy_id,
            symbol=symbol,
            triggers_json=json.dumps(verdict["triggers_fired"]),
            evidence_json=json.dumps({
                k: verdict[k] for k in (
                    "cards_in_window", "tagged_closed_trades",
                    "cost_deviation_trades",
                    "gate_signals_evaluated",
                    "gate_rejection_ratio")}),
            status="proposed",
            compute_cap_variants=(
                self._thresholds.compute_cap_variants),
            created_at=moment,
        )
        self._session.add(row)
        self._session.commit()
        result["proposal"] = self._proposal(row)
        result["resource_guard"] = guard
        return result

    def proposals_for_account(
            self, account_id: str,
            limit: int = 100) -> List[Dict[str, Any]]:
        """One account's proposals, newest first. There is
        deliberately no cross-account read."""
        self._require_enabled()
        rows = self._session.execute(
            select(GenerationProposalDB).where(
                GenerationProposalDB.account_id == account_id)
            .order_by(GenerationProposalDB.created_at.desc())
            .limit(max(1, int(limit)))).scalars().all()
        return [self._proposal(r) for r in rows]

    @staticmethod
    def _proposal(row: GenerationProposalDB,
                  already_recorded: bool = False,
                  ) -> Dict[str, Any]:
        return {
            "proposal_id": row.proposal_id,
            "account_id": row.account_id,
            "strategy_id": row.strategy_id,
            "symbol": row.symbol,
            "triggers": json.loads(row.triggers_json or "[]"),
            "evidence": json.loads(row.evidence_json or "{}"),
            "status": row.status,
            "compute_cap_variants": row.compute_cap_variants,
            "sunday_audit": "retained",
            "auto_promotion": False,
            "auto_clearance": False,
            "live_effect": "none",
            "created_at": row.created_at,
            "already_recorded": already_recorded,
        }
