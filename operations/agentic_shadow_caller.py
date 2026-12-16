"""Agentic shadow caller: the live caller the shadow phase lacked.

Design adopted 2026-12-16 (agentic-ai-team/design.md): the six
teams observe real registers and write a documented log with no
live effect. This caller is that observation pass, behind the
same ``TRADERAIG_AGENTIC_TEAM`` flag (default off):

* it READS four existing registers -- per-execution scorecards,
  risk vetoes, a system-health snapshot handed in by the caller,
  and generation proposals -- and REGISTERS shadow messages/tasks
  through :class:`operations.agentic_team.AgenticTeam` only. It
  trades nothing, promotes nothing, opens no clearance, changes
  no limit, starts no worker, and governs nothing (the cloud
  never governs); ``live_effect`` is always ``"none"`` and no
  message carries a requested action;
* noise is capped by the design's own rules: a safety alert on a
  scorecard is one event and records at once, deviation patterns
  need the per-execution pattern threshold (>=10 cards or 3
  consecutive identical deviations) and are otherwise named
  ``insufficient_sample`` in the pass result, vetoes group by
  account + reason code, health records only active-mode
  non-Healthy components (by-design-off is a deployment fact,
  not an alert), and a per-pass plus per-team daily cap bound
  the log -- a team that floods the owner is a failed team;
* December-protected accounts (named by their scorecards' mode)
  are monitor-only: their scorecard/veto evidence records as
  observation/alert/veto in ``december_monitor_only`` mode, and
  a generation proposal naming such an account is skipped by
  name, never turned into a decision pack touching execution;
* totals are never combined: scorecard and veto evidence groups
  per account, one account per message, and the health pass
  carries component states, never an account figure;
* the resource guard defers non-priority teams by name under
  memory pressure (execution/risk keep priority); deferral is a
  named state in the result, never a silent skip, and missing
  memory measurement is ``unmeasurable_named``;
* re-running a pass over the same evidence is idempotent:
  message refs are deterministic over the source evidence, so
  the same evidence is the same message, not a second voice.

The cadence wiring (owner decision 2026-12-16) is the CLI
below: ``python -m operations.agentic_shadow_caller`` fetches
the loopback ``/system/health`` snapshot (full report on
loopback by design), runs one pass, and prints a counts-only
JSON summary. ``--dry-run`` measures flag, health, memory, and
source-row counts and writes nothing. Run as a CLI, the repo
``.env`` loads before any persistence-touching import binds
the engine (the first scheduled pass, 2026-12-16, bound the
SQLite fallback instead of PostgreSQL and failed by name).
Any expansion past shadow remains a separate gated decision
behind recorded criteria.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

if __name__ == "__main__":
    # CLI entry only: load the repo .env (flag + POSTGRES_*)
    # BEFORE the operations/persistence imports below create
    # the engine at import time. Imported as a library (the
    # backend, tests) this module loads no .env and changes
    # no binding; the importing process owns its environment.
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env",
                override=False)

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from operations.agentic_team import (  # noqa: E402
    AgenticError, AgenticTeam, agentic_enabled_by_env,
    resource_guard)
from operations.generation_sync import (  # noqa: E402
    free_memory_mb as _probe_mb)
from operations.per_execution_learning import (  # noqa: E402
    pattern_alerts)
from persistence.models import (  # noqa: E402
    AgenticMessageDB, EdgeBreadthSimulationProposalDB,
    ExecutionScorecardDB, GenerationProposalDB, VetoRecordDB)

__all__ = [
    "CallerCaps",
    "fetch_health_snapshot",
    "main",
    "run_shadow_pass",
]

DEFAULT_HEALTH_URL = "http://127.0.0.1:8000/system/health"

# Message-ref prefix marking caller-written rows (daily-cap count
# and audit attribution); human/other writers never use it.
_REF_PREFIX = "caller:"


@dataclass(frozen=True)
class CallerCaps:
    """Pre-registered noise caps (design section 3)."""

    lookback_seconds: float = 86400.0     # evidence window
    max_messages_per_pass: int = 20
    daily_cap_per_team: int = 50
    source_row_limit: int = 500


def _ref(*parts: Any) -> str:
    digest = hashlib.sha256(
        "|".join(str(p) for p in parts).encode()).hexdigest()[:24]
    return _REF_PREFIX + digest


def _loads(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


class _Pass:
    """One shadow pass: collect candidate messages, then record
    them under guard + caps, naming every deferral."""

    def __init__(self, session: Session, caps: CallerCaps,
                 free_mb: Optional[float], now: float) -> None:
        self._session = session
        self._caps = caps
        self._free_mb = free_mb
        self._now = now
        self._team = AgenticTeam(session, enabled=True)
        self.recorded: List[Dict[str, Any]] = []
        self.deferred: List[Dict[str, Any]] = []
        self.notes: List[Dict[str, Any]] = []
        self._day_start = now - (now % 86400.0)
        self._daily_counts: Dict[str, int] = {}

    def _daily_count(self, team_id: str) -> int:
        if team_id not in self._daily_counts:
            rows = self._session.execute(
                select(AgenticMessageDB).where(
                    AgenticMessageDB.team_id == team_id,
                    AgenticMessageDB.created_at >= self._day_start,
                    AgenticMessageDB.message_ref.like(
                        _REF_PREFIX + "%"))
            ).scalars().all()
            self._daily_counts[team_id] = len(rows)
        return self._daily_counts[team_id]

    def offer(self, message: Dict[str, Any]) -> None:
        """Record one candidate message, or name why not."""
        team_id = message["team_id"]
        if len(self.recorded) >= self._caps.max_messages_per_pass:
            self.deferred.append({
                "team_id": team_id, "state": "caller_pass_cap",
                "evidence_ref": message["evidence_ref"]})
            return
        guard = resource_guard(team_id, self._free_mb)
        if not guard["allowed"]:
            self.deferred.append({
                "team_id": team_id, "state": guard["state"],
                "reason": guard["reason"],
                "evidence_ref": message["evidence_ref"]})
            return
        if self._daily_count(team_id) \
                >= self._caps.daily_cap_per_team:
            self.deferred.append({
                "team_id": team_id, "state": "caller_daily_cap",
                "evidence_ref": message["evidence_ref"]})
            return
        try:
            row = self._team.record(message, now=self._now)
        except AgenticError as exc:
            # A named refusal (e.g. December monitor-only) is a
            # result, never a crash of the pass.
            self.deferred.append({
                "team_id": team_id, "state": exc.code,
                "evidence_ref": message["evidence_ref"]})
            return
        self._daily_counts[team_id] = \
            self._daily_count(team_id) + 1
        self.recorded.append(row)


def _scorecard_messages(pass_: _Pass, session: Session,
                        caps: CallerCaps, since: float,
                        ) -> set:
    """Learning-team messages from scorecards, per account.
    Returns the December-protected account ids seen."""
    rows = session.execute(
        select(ExecutionScorecardDB).where(
            ExecutionScorecardDB.created_at >= since)
        .order_by(ExecutionScorecardDB.created_at.asc())
        .limit(caps.source_row_limit)).scalars().all()
    by_account: Dict[str, List[ExecutionScorecardDB]] = {}
    for row in rows:
        by_account.setdefault(row.account_id, []).append(row)
    december_accounts = set()
    for account_id, cards in sorted(by_account.items()):
        december = any(c.mode == "december_monitor_only"
                       for c in cards)
        if december:
            december_accounts.add(account_id)
        safety = [c for c in cards
                  if _loads(c.alerts_json, [])]
        latest = cards[-1]
        if safety:
            codes = sorted({
                str(a.get("code") or a.get("deviation_code") or "")
                for c in safety
                for a in _loads(c.alerts_json, [])
                if isinstance(a, dict)} - {""})
            pass_.offer({
                "team_id": "learning", "kind": "alert",
                "status": "proposed",
                "goal": "early_error_detection",
                "account_id": account_id,
                "evidence_ref": "scorecard:%s" % latest.scorecard_id,
                "message_ref": _ref(
                    "scorecard-safety", account_id,
                    latest.scorecard_id, len(safety),
                    ",".join(codes)),
                "summary": (
                    "%d scorecard(s) with safety alerts (%s); "
                    "visibility only, no stop authority"
                    % (len(safety), ", ".join(codes) or "named")),
                "december_protected": december,
                "payload": {"cards_in_window": len(cards),
                            "safety_cards": len(safety),
                            "alert_codes": codes},
            })
            continue
        verdict = pattern_alerts([{
            "account_id": c.account_id,
            "deviations": _loads(c.deviations_json, []),
        } for c in cards])
        if verdict["alerts"]:
            codes = sorted({str(a.get("code") or "")
                            for a in verdict["alerts"]} - {""})
            pass_.offer({
                "team_id": "learning", "kind": "observation",
                "status": "proposed",
                "goal": "early_error_detection",
                "account_id": account_id,
                "evidence_ref": "scorecard:%s" % latest.scorecard_id,
                "message_ref": _ref(
                    "scorecard-pattern", account_id,
                    latest.scorecard_id, len(cards),
                    ",".join(codes)),
                "summary": (
                    "deviation pattern over %d card(s) (%s); "
                    "propose-only evidence"
                    % (len(cards), ", ".join(codes))),
                "december_protected": december,
                "payload": {"cards_in_window": len(cards),
                            "pattern_codes": codes},
            })
        elif any(_loads(c.deviations_json, []) for c in cards):
            pass_.notes.append({
                "team_id": "learning",
                "state": "insufficient_sample",
                "account_id": account_id,
                "cards_in_window": len(cards)})
    return december_accounts


def _veto_messages(pass_: _Pass, session: Session,
                   caps: CallerCaps, since: float,
                   december_accounts: set) -> None:
    """Risk-team veto messages, grouped account + reason code."""
    rows = session.execute(
        select(VetoRecordDB).where(
            VetoRecordDB.recorded_at >= since)
        .order_by(VetoRecordDB.recorded_at.asc())
        .limit(caps.source_row_limit)).scalars().all()
    groups: Dict[Any, List[VetoRecordDB]] = {}
    for row in rows:
        key = (row.account_id or "", row.reason_code or row.kind)
        groups.setdefault(key, []).append(row)
    for (account_id, reason), vetoes in sorted(groups.items()):
        latest = vetoes[-1]
        pass_.offer({
            "team_id": "risk", "kind": "veto",
            "status": "proposed",
            "goal": "documented_veto",
            "account_id": account_id,
            "evidence_ref": "veto:%s" % latest.decision_id,
            "message_ref": _ref(
                "veto", account_id, reason,
                latest.decision_id, len(vetoes)),
            "summary": (
                "%d veto(es) %s; documented refusal, no limit "
                "raised and no veto overridden"
                % (len(vetoes), reason)),
            "december_protected": account_id in december_accounts,
            "payload": {"vetoes_in_window": len(vetoes),
                        "reason_code": reason,
                        "strategy_id": latest.strategy_id or "",
                        "symbol": latest.symbol or ""},
        })


def _health_messages(pass_: _Pass,
                     health: Optional[Dict[str, Any]],
                     now: float) -> None:
    """Product/ops ground alerts from a health snapshot dict
    (the /system/health shape). Absent snapshot is named."""
    if not health:
        pass_.notes.append({
            "team_id": "product_ops",
            "state": "unmeasurable_named",
            "reason": "health_snapshot_absent"})
        return
    components = health.get("components") or {}
    day = int(now // 86400)
    for label, comp in sorted(components.items()):
        if not isinstance(comp, dict):
            continue
        if comp.get("mode", "active") != "active":
            continue    # by-design-off: deployment fact, no alert
        status = str(comp.get("status") or "")
        if status == "Healthy" or comp.get("ok"):
            continue
        pass_.offer({
            "team_id": "product_ops", "kind": "alert",
            "status": "proposed",
            "goal": "ground_health",
            "account_id": "",
            "evidence_ref": "health:%s:%s" % (label, status),
            "message_ref": _ref("health", label, status, day),
            "summary": (
                "component %s is %s (%s); ground alert only, "
                "no owner application stopped"
                % (label, status, comp.get("detail") or "")),
            "payload": {"component": label, "status": status},
        })


def _proposal_messages(pass_: _Pass, session: Session,
                       caps: CallerCaps,
                       december_accounts: set) -> None:
    """Governance decision packs from generation proposals.

    A proposal is evidence for the owner's queue, never a lab
    run: the pack awaits the owner's tap and requests no action.
    """
    rows = session.execute(
        select(GenerationProposalDB).where(
            GenerationProposalDB.status == "proposed")
        .order_by(GenerationProposalDB.created_at.asc())
        .limit(caps.source_row_limit)).scalars().all()
    for row in rows:
        if row.account_id in december_accounts:
            pass_.notes.append({
                "team_id": "governance",
                "state": "december_monitor_only",
                "evidence_ref": "generation-proposal:%s"
                                % row.proposal_id})
            continue
        triggers = _loads(row.triggers_json, [])
        pass_.offer({
            "team_id": "governance", "kind": "decision_pack",
            "status": "awaiting_owner",
            "goal": "generation_proposal_review",
            "account_id": row.account_id,
            "evidence_ref": "generation-proposal:%s"
                            % row.proposal_id,
            "message_ref": _ref("proposal-pack", row.proposal_id),
            "summary": (
                "generation proposal for %s/%s on evidence "
                "trigger(s) %s, compute cap %d variants; "
                "awaiting owner tap, nothing runs"
                % (row.strategy_id, row.symbol,
                   ", ".join(str(t) for t in triggers),
                   row.compute_cap_variants)),
            "payload": {"triggers": triggers,
                        "compute_cap_variants":
                            row.compute_cap_variants,
                        "sunday_audit": "retained"},
        })


def _breadth_messages(pass_: _Pass, session: Session,
                      caps: CallerCaps) -> None:
    """Edge-breadth scout: simulation proposals awaiting owner.

    December symbols never persist as breadth proposals, and a
    row is propose-only evidence for the live-stream simulation
    gate -- the scout requests no action, promotes nothing and
    opens no clearance; governance decides after simulation.
    """
    try:
        rows = session.execute(
            select(EdgeBreadthSimulationProposalDB).where(
                EdgeBreadthSimulationProposalDB.status
                == "proposed_for_simulation")
            .order_by(
                EdgeBreadthSimulationProposalDB.created_at.asc())
            .limit(caps.source_row_limit)).scalars().all()
    except Exception:  # noqa: BLE001 -- pre-migration named
        session.rollback()
        pass_.notes.append({
            "team_id": "research",
            "state": "unmeasurable_named",
            "reason": "edge_breadth_table_absent",
            "specialist_id": "edge_breadth_scout"})
        return
    for row in rows[:3]:  # edge_breadth_scout max_per_pass
        pass_.offer({
            "team_id": "research", "kind": "proposal",
            "status": "awaiting_owner",
            "goal": "edge_breadth_simulation",
            "account_id": "",
            "evidence_ref": "edge-breadth-proposal:%s"
                            % row.proposal_id,
            "message_ref": _ref("breadth-scout", row.proposal_id),
            "summary": (
                "edge-breadth cell %s/%s %s: %d trades EV %.3fR "
                "PF %.2f net of costs; simulation gate next, "
                "awaiting owner tap, nothing promoted"
                % (row.family, row.symbol, row.timeframe,
                   row.trades, row.ev_r, row.pf)),
            "payload": {"specialist_id": "edge_breadth_scout",
                        "cell_id": row.cell_id,
                        "next_gate": row.next_gate,
                        "trades": row.trades},
        })
    if len(rows) > 3:
        pass_.notes.append({
            "team_id": "research",
            "state": "specialist_cap_overflow",
            "specialist_id": "edge_breadth_scout",
            "overflow": len(rows) - 3})



def run_shadow_pass(
        session: Session,
        *,
        health: Optional[Dict[str, Any]] = None,
        free_memory_mb: Optional[float] = None,
        caps: Optional[CallerCaps] = None,
        enabled: Optional[bool] = None,
        now: Optional[float] = None,
        memory_probe: Optional[Callable[[], Optional[float]]] = None,
        ) -> Dict[str, Any]:
    """One shadow observation pass over the real registers.

    Flag off returns the named disabled state and touches
    nothing. ``health`` is a /system/health-shaped snapshot the
    caller supplies (this module never calls the API in-process);
    absent health is named ``unmeasurable_named``, never healthy.
    Free memory defaults to the stdlib probe; an unmeasured value
    defers non-priority teams by name.
    """
    if enabled is None:
        enabled = agentic_enabled_by_env()
    if not enabled:
        return {"enabled": False,
                "state": "agentic_team_disabled",
                "recorded": [], "deferred": [], "notes": [],
                "live_effect": "none"}
    caps = caps or CallerCaps()
    moment = float(now if now is not None else time.time())
    free_mb = free_memory_mb
    if free_mb is None:
        probe = memory_probe or _probe_mb
        try:
            free_mb = probe()
        except Exception:  # noqa: BLE001 -- named unmeasurable
            free_mb = None
    pass_ = _Pass(session, caps, free_mb, moment)
    since = moment - caps.lookback_seconds
    december_accounts = _scorecard_messages(
        pass_, session, caps, since)
    _veto_messages(pass_, session, caps, since, december_accounts)
    _health_messages(pass_, health, moment)
    _proposal_messages(pass_, session, caps, december_accounts)
    _breadth_messages(pass_, session, caps)
    return {
        "enabled": True,
        "state": "shadow",
        "recorded": pass_.recorded,
        "recorded_count": len(pass_.recorded),
        "deferred": pass_.deferred,
        "notes": pass_.notes,
        "free_memory_mb": free_mb,
        "caps": {
            "max_messages_per_pass": caps.max_messages_per_pass,
            "daily_cap_per_team": caps.daily_cap_per_team,
            "lookback_seconds": caps.lookback_seconds,
        },
        "live_effect": "none",
        "note": ("shadow caller observes registers and writes "
                 "the documented log only; learning proposes, "
                 "governance alone decides, December is "
                 "monitor-only, and no scheduler is activated "
                 "by this pass"),
    }


def fetch_health_snapshot(
        url: str = DEFAULT_HEALTH_URL,
        timeout: float = 10.0,
        opener: Optional[Callable[..., Any]] = None,
        ) -> Optional[Dict[str, Any]]:
    """Loopback /system/health snapshot, or None when unmeasured.

    Loopback receives the full component report by design; any
    transport/parse failure returns None so the pass names the
    health source ``unmeasurable_named`` instead of assuming
    healthy. Never raises.
    """
    try:
        open_url = opener or urllib.request.urlopen
        with open_url(url, timeout=timeout) as response:
            payload = json.loads(
                response.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 -- named unmeasurable
        return None
    if not isinstance(payload, dict):
        return None
    if not isinstance(payload.get("components"), dict):
        return None
    return payload


def _counts_summary(result: Dict[str, Any]) -> Dict[str, Any]:
    """Counts-only CLI summary: no account figure, no summary
    text, totals never combined (messages counted per team)."""
    by_team: Dict[str, int] = {}
    for row in result.get("recorded") or []:
        team = str(row.get("team_id") or "")
        by_team[team] = by_team.get(team, 0) + 1
    deferred_states: Dict[str, int] = {}
    for row in result.get("deferred") or []:
        state = str(row.get("state") or "")
        deferred_states[state] = deferred_states.get(state, 0) + 1
    note_states: Dict[str, int] = {}
    for row in result.get("notes") or []:
        state = str(row.get("state") or "")
        note_states[state] = note_states.get(state, 0) + 1
    return {
        "enabled": bool(result.get("enabled")),
        "state": result.get("state"),
        "recorded_count": int(result.get("recorded_count") or 0),
        "recorded_by_team": by_team,
        "deferred_states": deferred_states,
        "note_states": note_states,
        "free_memory_mb": result.get("free_memory_mb"),
        "live_effect": "none",
    }


def _breadth_count(session: Session, caps: CallerCaps) -> int:
    """Breadth proposals count; absent table is -1 named in the
    dry-run summary, never a crashed pass."""
    try:
        return len(session.execute(
            select(EdgeBreadthSimulationProposalDB).where(
                EdgeBreadthSimulationProposalDB.status
                == "proposed_for_simulation")
            .limit(caps.source_row_limit)).scalars().all())
    except Exception:  # noqa: BLE001 -- pre-migration named
        session.rollback()
        return -1


def _dry_run_summary(session: Session,
                     health: Optional[Dict[str, Any]],
                     ) -> Dict[str, Any]:
    """Measure flag/health/memory/source rows; write nothing."""
    caps = CallerCaps()
    since = time.time() - caps.lookback_seconds
    try:
        free_mb: Optional[float] = _probe_mb()
    except Exception:  # noqa: BLE001 -- named unmeasurable
        free_mb = None

    def _count(model: Any, column: Any) -> int:
        return len(session.execute(
            select(model).where(column >= since)
            .limit(caps.source_row_limit)).scalars().all())

    components = (health or {}).get("components") or {}
    return {
        "dry_run": True,
        "enabled": agentic_enabled_by_env(),
        "state": ("shadow" if agentic_enabled_by_env()
                  else "agentic_team_disabled"),
        "health_snapshot": ("present" if health
                            else "unmeasurable_named"),
        "health_components": len(components),
        "free_memory_mb": free_mb,
        "source_rows_in_window": {
            "scorecards": _count(
                ExecutionScorecardDB,
                ExecutionScorecardDB.created_at),
            "vetoes": _count(
                VetoRecordDB, VetoRecordDB.recorded_at),
            "generation_proposals_proposed": len(
                session.execute(
                    select(GenerationProposalDB).where(
                        GenerationProposalDB.status == "proposed")
                    .limit(caps.source_row_limit)).scalars().all()),
            "edge_breadth_proposals_proposed":
                _breadth_count(session, caps),
            "agentic_messages_existing": len(
                session.execute(
                    select(AgenticMessageDB)
                    .limit(caps.source_row_limit)).scalars().all()),
        },
        "live_effect": "none",
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI: one daily shadow pass (owner cadence decision).

    Usage (on the device, repo venv python):
        python -m operations.agentic_shadow_caller [--dry-run]
            [--health-url URL] [--timeout SECONDS]
    Exit 0 on a completed pass (deferrals are named states, not
    failure); exit 2 when the pass itself cannot run. The flag
    off state is a named result, never a silent zero.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Agentic shadow caller: one observation pass over "
            "scorecards/vetoes/health/generation proposals, "
            "shadow messages only, live_effect none"))
    parser.add_argument(
        "--dry-run", action="store_true",
        help="measure flag/health/memory/source rows, write "
             "nothing")
    parser.add_argument(
        "--health-url", default=DEFAULT_HEALTH_URL,
        help="loopback /system/health URL "
             "(default: %(default)s)")
    parser.add_argument(
        "--timeout", type=float, default=10.0,
        help="health fetch timeout seconds (default: 10)")
    args = parser.parse_args(argv)

    # .env already loaded at module top under __main__, before
    # the persistence imports bound the engine; core.config is
    # imported for its settings side effects only.
    import core.config  # noqa: F401
    from persistence.db import SessionLocal

    health = fetch_health_snapshot(
        args.health_url, timeout=args.timeout)
    session = SessionLocal()
    try:
        if args.dry_run:
            summary = _dry_run_summary(session, health)
        else:
            summary = _counts_summary(
                run_shadow_pass(session, health=health))
            summary["health_snapshot"] = (
                "present" if health else "unmeasurable_named")
    except Exception as exc:  # noqa: BLE001 -- named failure
        print(json.dumps({
            "state": "shadow_pass_failed",
            "error": "%s: %s" % (type(exc).__name__, exc),
            "live_effect": "none"}, sort_keys=True))
        return 2
    finally:
        session.close()
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
