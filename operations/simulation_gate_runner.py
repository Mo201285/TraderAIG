"""Live-stream simulation gate runner for one proposal (2026-12-20).

The gate itself (``operations.live_stream_simulation``) existed
with no production caller: a ``proposed_for_simulation`` row sat
idle, read for display by the governance board, and nothing ran
the simulation or wrote its result back as evidence. This runner
is that caller, measurement only:

* scope is restricted to the proposal's own school + pattern
  (ICT / ``liquidity_sweep_reversal`` for the EURUSD H1 v3
  proposal), so the whole-board selection is never measured
  under one strategy's name; an out-of-scope selection is a
  named refusal, not a trade;
* criteria are the pre-registered defaults, unweakened -- there
  is deliberately no parameter to loosen them;
* shortages are named, never zeroed: free memory below the
  150MB guard (or unmeasured), missing venue bars, a bar window
  shorter than the registered 90 days, or a non-venue bar source
  each block the run by name and are recorded as a blocked
  attempt, leaving the gate pending rather than failed;
* a completed run (pass or criteria failure) is written back
  onto the proposal row's ``evidence_json`` under
  ``live_stream_simulation`` -- the exact shape the governance
  board and ``validate_simulation_evidence`` read -- preserving
  every pre-existing evidence key;
* status and next_gate never change here. No promotion, no
  clearance, no consent, no execution: ``live_effect`` is
  ``"none"`` and governance alone decides after the gate.

CLI (device, repo venv python, measurement only):

    python -m operations.simulation_gate_runner \
        --strategy-id eurusd:ict_liquidity_sweep_reversal:v3:h1 \
        --bars-file venue_bars.json [--write-evidence]

The bars file is JSON: either a list of bar dicts
(``time/open/high/low/close`` [+ ``spread``]) or an object
``{"bars": [...], "bar_source": "venue", "venue": "mt5"}``.
Without ``--write-evidence`` nothing is written anywhere.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Sequence

from operations.live_stream_simulation import (
    VENUE_BARS_REQUIRED, VENUE_SOURCES, SimulationCriteria,
    run_live_stream_simulation)

__all__ = [
    "FAMILY_SCOPE",
    "MIN_FREE_MB",
    "RestrictedBoard",
    "SimulationGateRunnerError",
    "main",
    "record_gate_evidence",
    "run_gate_for_proposal",
]

#: Resource guard, same floor as edge breadth / Agentic shadow.
MIN_FREE_MB = 150.0

#: Strategy family -> (school_id, pattern) measurement scope.
#: A family with no declared scope is refused by name; the
#: runner never falls back to measuring the whole board.
FAMILY_SCOPE = {
    "ict_liquidity_sweep_reversal": ("ict", "liquidity_sweep_reversal"),
    "channel_breakout": ("channel_breakout", None),
}


class SimulationGateRunnerError(Exception):
    """Named refusal; ``code`` is the stable machine name."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


class RestrictedBoard:
    """Board wrapper measuring one school + pattern only.

    Confirmation and gate schools still run inside the wrapped
    board; only the SOURCE voices are filtered (via
    ``allowed_source_ids``) and a selection outside the declared
    pattern is blocked by name so the simulation counts it as a
    named refusal, never as a trade for this strategy.
    """

    def __init__(self, board: Any, school_id: str,
                 pattern: Optional[str]) -> None:
        self._board = board
        self.school_id = school_id
        self.pattern = pattern

    def deliberate(self, candles, symbol, now=None):
        delib = self._board.deliberate(candles, symbol, now=now)
        selected = getattr(delib, "selected", None)
        if selected is None or getattr(delib, "blocked", False):
            return delib
        if (str(getattr(selected, "school_id", "")) != self.school_id
                or (self.pattern is not None
                    and str(getattr(selected, "pattern", ""))
                    != self.pattern)):
            return SimpleNamespace(
                selected=selected, blocked=True,
                blocked_by="pattern_outside_measurement_scope")
        return delib


def _family_of(strategy_id: str) -> str:
    parts = str(strategy_id or "").split(":")
    return parts[1] if len(parts) >= 4 else ""


def _symbol_of(strategy_id: str) -> str:
    parts = str(strategy_id or "").split(":")
    return parts[0].upper() if parts and parts[0] else ""


def _bar_times(bars: Sequence[Any]) -> List[float]:
    times = []
    for raw in bars:
        value = raw.get("time") if isinstance(raw, dict) \
            else getattr(raw, "time", None)
        try:
            times.append(float(value))
        except (TypeError, ValueError):
            continue
    return sorted(times)


def _attempt(state: str, reason: Optional[str], scope: Dict[str, Any],
             extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    record = {
        "state": state,
        "reason": reason,
        "scope": scope,
        "criteria": {
            "min_trades": SimulationCriteria().min_trades,
            "min_ev_r": SimulationCriteria().min_ev_r,
            "min_pf": SimulationCriteria().min_pf,
            "max_drawdown_pct":
                SimulationCriteria().max_drawdown_pct,
            "min_window_days": SimulationCriteria().min_window_days,
            "min_oos_days": SimulationCriteria().min_oos_days,
            "max_stale_executions":
                SimulationCriteria().max_stale_executions,
        },
        "live_effect": "none",
        "auto_promotion": False,
        "auto_clearance": False,
    }
    if extra:
        record.update(extra)
    return record


def run_gate_for_proposal(
        *, strategy_id: str, bars: Sequence[Any],
        bar_source: str = "venue", venue: str = "mt5",
        board: Any = None,
        free_memory_mb: Optional[float] = None,
        memory_probe: Optional[Callable[[], Optional[float]]] = None,
        bar_provenance: Optional[Dict[str, Any]] = None,
        now: Optional[float] = None) -> Dict[str, Any]:
    """Measure one proposal through the gate; write nothing.

    Returns ``{"state": "measured"|"blocked_named", ...}``. A
    blocked result names the shortage (memory / venue bars /
    window / scope) and carries no simulation report, so the
    gate stays pending. A measured result carries the full
    ``live_stream_simulation`` report under ``report``.
    """
    family = _family_of(strategy_id)
    scope_decl = FAMILY_SCOPE.get(family)
    scope = {
        "strategy_id": str(strategy_id),
        "family": family,
        "school_id": scope_decl[0] if scope_decl else None,
        "pattern": scope_decl[1] if scope_decl else None,
    }
    if scope_decl is None:
        return {
            "state": "blocked_named",
            "reason": "simulation_scope_unmapped",
            "attempt": _attempt(
                "blocked_named", "simulation_scope_unmapped", scope),
            "report": None,
            "live_effect": "none",
        }

    memory = free_memory_mb
    if memory is None:
        probe = memory_probe
        if probe is None:
            from operations.generation_sync import free_memory_mb as probe
        memory = probe()
    if memory is None:
        return {
            "state": "blocked_named",
            "reason": "free_memory_unmeasured",
            "attempt": _attempt(
                "blocked_named", "free_memory_unmeasured", scope,
                {"min_free_mb": MIN_FREE_MB}),
            "report": None,
            "live_effect": "none",
        }
    if float(memory) < MIN_FREE_MB:
        return {
            "state": "blocked_named",
            "reason": "resource_guard_deferred",
            "attempt": _attempt(
                "blocked_named", "resource_guard_deferred", scope,
                {"free_memory_mb": float(memory),
                 "min_free_mb": MIN_FREE_MB}),
            "report": None,
            "live_effect": "none",
        }

    source = str(bar_source or "").strip().lower()
    if source not in VENUE_SOURCES:
        return {
            "state": "blocked_named",
            "reason": VENUE_BARS_REQUIRED,
            "attempt": _attempt(
                "blocked_named", VENUE_BARS_REQUIRED, scope,
                {"bar_source": source}),
            "report": None,
            "live_effect": "none",
        }
    times = _bar_times(bars)
    if not times:
        return {
            "state": "blocked_named",
            "reason": "venue_bars_missing",
            "attempt": _attempt(
                "blocked_named", "venue_bars_missing", scope,
                {"bars": 0}),
            "report": None,
            "live_effect": "none",
        }
    window_days = (times[-1] - times[0]) / 86400.0
    required = SimulationCriteria().min_window_days
    if window_days < required:
        return {
            "state": "blocked_named",
            "reason": "venue_bars_window_short",
            "attempt": _attempt(
                "blocked_named", "venue_bars_window_short", scope,
                {"bars": len(times),
                 "window_days": round(window_days, 4),
                 "required_window_days": required}),
            "report": None,
            "live_effect": "none",
        }

    if board is None:
        from research.strategy_lab.cost_model import (
            timeframe_of_strategy_id)
        from schools.board import SchoolBoard

        timeframe = timeframe_of_strategy_id(strategy_id) or "H1"
        board = SchoolBoard(
            timeframe=timeframe,
            allowed_source_ids={scope_decl[0]})
    restricted = RestrictedBoard(board, scope_decl[0], scope_decl[1])
    # Spread provenance is named, never hidden: bars carrying no
    # recorded spread are costed at the registered reference
    # spread stressed 1.5x inside the gate (SimulationConfig).
    has_spread = any(
        (raw.get("spread") if isinstance(raw, dict)
         else getattr(raw, "spread", None))
        for raw in bars)
    report = run_live_stream_simulation(
        strategy_id=strategy_id, symbol=_symbol_of(strategy_id),
        venue=venue, bars=bars, bar_source=source,
        criteria=SimulationCriteria(), board=restricted, now=now)
    return {
        "state": "measured",
        "reason": report.get("reason"),
        "passed": bool(report.get("passed")),
        "attempt": _attempt(
            "measured", report.get("reason"), scope,
            {"free_memory_mb": float(memory),
             "bars": len(times),
             "window_days": round(window_days, 4),
             "spread_source": (
                 "recorded_on_bars" if has_spread
                 else "reference_spread_stressed_1.5x"),
             "bar_provenance": bar_provenance}),
        "report": report,
        "live_effect": "none",
    }


def _evidence_report(report: Dict[str, Any]) -> Dict[str, Any]:
    """Report as stored on the row: full verdict, trades hashed.

    The governance board and ``validate_simulation_evidence``
    read checks/metrics/criteria/injected/validity; the trade
    list itself is replaced by its count + SHA-256 so the row
    stays lean while the measurement stays traceable.
    """
    stored = {k: v for k, v in report.items() if k != "trades"}
    trades = report.get("trades") or []
    stored["trades_recorded"] = len(trades)
    stored["trades_sha256"] = hashlib.sha256(
        json.dumps(trades, sort_keys=True).encode()).hexdigest()
    return stored


def record_gate_evidence(session, *, strategy_id: str,
                         outcome: Dict[str, Any]) -> Dict[str, Any]:
    """Write the runner outcome onto the proposal row's evidence.

    Preserves every pre-existing evidence key and the row's
    status/next_gate. A blocked attempt is recorded under
    ``simulation_gate_runner`` only, leaving any earlier
    ``live_stream_simulation`` verdict untouched and the gate
    pending; a measured run also sets ``live_stream_simulation``.
    """
    from persistence.models import EdgeBreadthSimulationProposalDB

    row = (session.query(EdgeBreadthSimulationProposalDB)
           .filter(EdgeBreadthSimulationProposalDB.strategy_id
                   == str(strategy_id))
           .order_by(
               EdgeBreadthSimulationProposalDB.created_at.desc())
           .first())
    if row is None:
        raise SimulationGateRunnerError(
            "proposal_not_found", str(strategy_id))
    try:
        evidence = json.loads(row.evidence_json or "{}")
    except (TypeError, ValueError):
        evidence = {}
    if not isinstance(evidence, dict):
        evidence = {}
    attempt = dict(outcome.get("attempt") or {})
    attempt["recorded_at"] = float(time.time())
    evidence["simulation_gate_runner"] = attempt
    if outcome.get("state") == "measured" and outcome.get("report"):
        evidence["live_stream_simulation"] = _evidence_report(
            outcome["report"])
    row.evidence_json = json.dumps(evidence)
    session.commit()
    return {
        "proposal_id": row.proposal_id,
        "strategy_id": row.strategy_id,
        "status": row.status,
        "next_gate": row.next_gate,
        "state": outcome.get("state"),
        "reason": outcome.get("reason"),
        "passed": outcome.get("passed"),
        "evidence_keys": sorted(evidence.keys()),
        "live_effect": "none",
    }


def _load_bars_file(path: str):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return (raw.get("bars") or [],
                str(raw.get("bar_source") or "venue"),
                str(raw.get("venue") or "mt5"))
    return raw, "venue", "mt5"


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI: measure one proposal; write evidence only on request."""
    parser = argparse.ArgumentParser(
        description=(
            "Live-stream simulation gate runner for one "
            "proposed_for_simulation row: ICT/pattern-restricted, "
            "pre-registered criteria unweakened, measurement "
            "only, live_effect none"))
    parser.add_argument("--strategy-id", required=True)
    parser.add_argument("--bars-file", required=True,
                        help="JSON venue bars (list or object)")
    parser.add_argument("--write-evidence", action="store_true",
                        help="write the outcome onto the proposal "
                             "row's evidence_json")
    args = parser.parse_args(argv)

    bars, bar_source, venue = _load_bars_file(args.bars_file)
    outcome = run_gate_for_proposal(
        strategy_id=args.strategy_id, bars=bars,
        bar_source=bar_source, venue=venue)
    summary: Dict[str, Any] = {
        "strategy_id": args.strategy_id,
        "state": outcome["state"],
        "reason": outcome.get("reason"),
        "passed": outcome.get("passed"),
        "attempt": outcome.get("attempt"),
        "live_effect": "none",
    }
    if outcome.get("report"):
        report = outcome["report"]
        summary["checks"] = report.get("checks")
        summary["metrics"] = report.get("metrics")
        summary["refusals"] = report.get("refusals")
        summary["injected"] = report.get("injected")
    if args.write_evidence:
        # Load the repo .env before persistence binds its engine
        # (the 2026-12-16 shadow-pass lesson).
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parents[1] / ".env",
                    override=False)
        import core.config  # noqa: F401
        from persistence.db import SessionLocal

        session = SessionLocal()
        try:
            summary["recorded"] = record_gate_evidence(
                session, strategy_id=args.strategy_id,
                outcome=outcome)
        except SimulationGateRunnerError as exc:
            summary["recorded"] = {"state": exc.code,
                                   "live_effect": "none"}
            print(json.dumps(summary, ensure_ascii=False))
            return 2
        finally:
            session.close()
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
