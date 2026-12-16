"""Edge-breadth lab wiring (approved 2026-12-16).

The parallel breadth runner (``operations.edge_breadth``) shipped
with an injected lab seam and returned simulation proposals in
memory only. This module is the wiring that seam lacked, behind
the same ``TRADERAIG_EDGE_BREADTH`` flag (default off):

* :class:`LabCycleExecutor` is the real executor: one breadth cell
  (family x symbol x timeframe) is measured by the real lab
  generation cycle (``scripts/run_lab_autogen.run_cycle``, the
  Sunday AutoGen loop) for that symbol, and the cell's evidence is
  extracted from the cycle's archived ``results.json`` validation
  reports. The lab registry/results files are single-writer, so
  cycle runs are serialized behind a lock and cached per symbol --
  cells still plan and evaluate in parallel, but generation never
  races the registry. The generation guard stays on inside the
  cycle: registry writes stop at research/candidate, governed
  entries are untouched, and this wiring promotes nothing, opens
  no clearance, and changes no risk limit;
* evidence is honest by construction: a family the lab matrix
  does not generate (e.g. wyckoff) is refused by name, a skipped
  or failed frame is refused by name, net-of-costs is read from
  the cycle's declared cost model (never assumed), and the
  variant a cell reports is the family's best-EV variant,
  declared as such in the evidence -- selection is named, never
  hidden, and the live-stream simulation gate downstream is
  unchanged and still mandatory;
* simulation proposals persist in
  ``edge_breadth_simulation_proposals`` (additive migration),
  idempotent by evidence key: the same cell evidence re-measured
  is the same proposal, not a second voice. A persisted row is a
  proposal for simulation only -- ``live_effect`` is always
  ``"none"`` and governance decides after the gate;
* December-protected symbols are monitor-only at every layer:
  the plan never runs their cells, and the executor itself
  refuses them by name if handed one directly. The resource
  guard defers the whole run by name below 150MB free or when
  memory is unmeasured, before any lab cycle starts.

CLI (device, repo venv python):
    python -m operations.edge_breadth_lab --symbols EURUSD,XAUUSD
        [--families a,b] [--dry-run]
``--dry-run`` measures flag, plan, and memory and writes nothing
-- no lab cycle, no proposal row. Run as a CLI, the repo ``.env``
loads before any persistence-touching import binds the engine
(the 2026-12-16 shadow-pass lesson).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
import uuid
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

from operations.agentic_team import resource_guard  # noqa: E402
from operations.edge_breadth import (  # noqa: E402
    FAMILIES, TIMEFRAMES, BreadthCaps, EdgeBreadth,
    EdgeBreadthError, edge_breadth_enabled_by_env, plan_breadth)
from operations.generation_sync import (  # noqa: E402
    free_memory_mb as _probe_mb)
from persistence.models import (  # noqa: E402
    EdgeBreadthSimulationProposalDB)
from scripts.run_lab_autogen import (  # noqa: E402
    BAR_COUNT, CEX_ASSETS, LOOP_ASSETS, run_cycle)

__all__ = [
    "DECEMBER_PROTECTED_SYMBOLS",
    "LabCycleExecutor",
    "SimulationProposalStore",
    "main",
    "run_edge_breadth_lab",
]

#: December programme symbols: monitor-only, never generated
#: against, never proposed. The caller may declare a wider set;
#: it may not narrow this one away inside the executor.
DECEMBER_PROTECTED_SYMBOLS = ("BTCUSD", "USDCAD")

_LAB_SYMBOLS = frozenset(
    [s.upper() for s in LOOP_ASSETS]
    + [s.upper() for s in CEX_ASSETS])

# Cost models the lab declares when its numbers are net of costs
# (MT5 per-trade spread_R, CEX per-trade fee_R). Anything else --
# or a missing declaration -- is not net evidence.
_NET_COST_MODELS = ("per_trade_spread_r", "per_trade_fee_r")


def _default_data_dir(repo_root: Path) -> Path:
    return repo_root / "research" / "strategy_lab" / "data"


class LabCycleExecutor:
    """Real lab-cycle executor for breadth cells.

    ``cycle_fn`` defaults to the Sunday AutoGen ``run_cycle``; it
    is injectable so tests exercise the wiring against a fake
    cycle writing the same archive shape, never the live
    registry. One cycle per symbol per executor (both M15/H1
    frames, all matrix families), serialized single-writer and
    cached: a 48-cell plan over 6 symbols runs 6 cycles, not 48.
    """

    def __init__(self, data_dir: Any,
                 repo_root: Any = None,
                 venv_python: Any = None,
                 cycle_fn: Optional[Callable] = None,
                 december_protected_symbols: Sequence[str] = (),
                 count: int = BAR_COUNT) -> None:
        self._data_dir = Path(data_dir)
        self._repo_root = Path(repo_root) if repo_root else \
            Path(__file__).resolve().parents[1]
        self._venv_python = Path(venv_python) if venv_python \
            else Path(sys.executable)
        self._cycle_fn = cycle_fn or run_cycle
        self._protected = frozenset(
            [s.upper() for s in DECEMBER_PROTECTED_SYMBOLS]
            + [str(s).upper()
               for s in december_protected_symbols])
        self._count = int(count)
        self._lock = threading.Lock()
        self._cache: Dict[str, Dict[str, Any]] = {}
        self.cycles_run = 0
        self.cache_hits = 0

    @property
    def stats(self) -> Dict[str, Any]:
        return {
            "lab_cycles_run": self.cycles_run,
            "lab_cache_hits": self.cache_hits,
            "lab_serialized_single_writer": True,
            "registry_write": (
                "research_candidate_only_generation_guard"),
            "live_effect": "none",
        }

    def _cycle_for(self, symbol: str) -> Dict[str, Any]:
        """The symbol's cycle summary, run once, then cached.

        The lock is held across the cycle itself: the lab writes
        one shared registry/results pair, so a second concurrent
        cycle would race it. Parallel cells queue here by design.
        """
        with self._lock:
            if symbol in self._cache:
                self.cache_hits += 1
                return self._cache[symbol]
            _exit, summary = self._cycle_fn(
                self._data_dir, self._repo_root,
                self._venv_python,
                assets=[symbol.lower()], count=self._count)
            self.cycles_run += 1
            self._cache[symbol] = summary
            return summary

    def __call__(self, cell: Dict[str, Any]) -> Dict[str, Any]:
        symbol = str(cell.get("symbol") or "").upper()
        family = str(cell.get("family") or "")
        timeframe = str(cell.get("timeframe") or "").upper()
        if symbol in self._protected:
            raise EdgeBreadthError(
                "december_monitor_only",
                "%s is December-protected: monitor-only, never "
                "generated against" % symbol)
        if symbol not in _LAB_SYMBOLS:
            raise EdgeBreadthError(
                "breadth_symbol_outside_lab_set",
                "%s is outside the lab generation set; no bars "
                "are invented for it" % symbol)
        summary = self._cycle_for(symbol)
        asset = (summary.get("assets") or {}).get(
            symbol.lower()) or {}
        frame = (asset.get("timeframes") or {}).get(
            timeframe) or {}
        if frame.get("status") != "evaluated":
            raise EdgeBreadthError(
                "breadth_lab_%s" % (frame.get("status")
                                     or "unmeasured_named"),
                "lab cycle frame %s %s did not evaluate: %s"
                % (symbol, timeframe,
                   frame.get("reason") or "no reason recorded"))
        archive = (self._data_dir / "autogen"
                   / str(summary.get("cycle_id") or "")
                   / symbol.lower() / timeframe.lower()
                   / "results.json")
        try:
            results = json.loads(
                archive.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EdgeBreadthError(
                "breadth_lab_results_unreadable",
                "archived lab results for %s %s unreadable: %s"
                % (symbol, timeframe, type(exc).__name__))
        reports = [
            r for r in results.get("validation_reports") or []
            if isinstance(r, dict)
            and str(r.get("asset") or "").upper() == symbol
            and str(r.get("timeframe") or "").upper() == timeframe
            and len(str(r.get("strategy_id") or "").split(":")) >= 4
            and str(r.get("strategy_id")).split(":")[1] == family]
        if not reports:
            raise EdgeBreadthError(
                "breadth_family_not_generated",
                "the lab matrix generates no %s variants; the "
                "cell is unmeasured, never read as zero edge"
                % family)
        cost = results.get("cost_model") or {}
        if isinstance(cost, dict):
            model = str(cost.get("model") or "")
        else:
            model = ""
        venue = "cex" if symbol.lower() in CEX_ASSETS else "mt5"
        measured = [r for r in reports
                    if isinstance(r.get("samples"), (int, float))
                    and r["samples"] > 0]
        base: Dict[str, Any] = {
            "timeframe": timeframe,
            "net_of_costs": model in _NET_COST_MODELS,
            "cost_model": model or "undeclared_named",
            "venue": venue,
            "cycle_id": summary.get("cycle_id"),
            "family_variants": len(reports),
            "selection": "best_ev_variant_declared",
        }
        if not measured:
            # Generated, but no variant traded: measured zero,
            # below the candidate floor by construction.
            return dict(base, trades=0, ev_r=0.0, pf=0.0,
                        strategy_id="")
        best = max(measured,
                   key=lambda r: float(
                       r.get("expected_value") or 0.0))
        return dict(
            base,
            trades=int(best["samples"]),
            ev_r=float(best.get("expected_value") or 0.0),
            pf=float(best.get("profit_factor") or 0.0),
            strategy_id=str(best.get("strategy_id") or ""))


class SimulationProposalStore:
    """Persisted simulation-proposal register (propose-only).

    Idempotent by evidence key over cell + strategy + measured
    numbers: re-running breadth over the same lab evidence is
    the same proposal. A row proposes a live-stream simulation;
    it promotes nothing and opens no clearance.
    """

    def __init__(self, session: Session,
                 enabled: Optional[bool] = None) -> None:
        self._session = session
        self._enabled = edge_breadth_enabled_by_env() \
            if enabled is None else bool(enabled)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise EdgeBreadthError(
                "edge_breadth_disabled",
                "parallel edge breadth is behind a flag and not "
                "activated")

    @staticmethod
    def _evidence_key(proposal: Dict[str, Any]) -> str:
        raw = "%s|%s|%d|%.6f|%.6f" % (
            proposal.get("cell_id") or "",
            proposal.get("strategy_id") or "",
            int(proposal.get("trades") or 0),
            float(proposal.get("ev_r") or 0.0),
            float(proposal.get("pf") or 0.0))
        return hashlib.sha256(raw.encode()).hexdigest()

    def record(self, proposals: Sequence[Dict[str, Any]],
               now: Optional[float] = None) -> Dict[str, Any]:
        self._require_enabled()
        moment = float(now if now is not None else time.time())
        recorded: List[Dict[str, Any]] = []
        duplicates: List[Dict[str, Any]] = []
        for proposal in proposals:
            key = self._evidence_key(proposal)
            existing = self._session.execute(
                select(EdgeBreadthSimulationProposalDB).where(
                    EdgeBreadthSimulationProposalDB.evidence_key
                    == key)).scalars().first()
            if existing is not None:
                duplicates.append(self._row(
                    existing, already_recorded=True))
                continue
            row = EdgeBreadthSimulationProposalDB(
                proposal_id=uuid.uuid4().hex,
                evidence_key=key,
                cell_id=str(proposal.get("cell_id") or ""),
                family=str(proposal.get("family") or ""),
                symbol=str(proposal.get("symbol") or ""),
                timeframe=str(proposal.get("timeframe") or ""),
                strategy_id=str(
                    proposal.get("strategy_id") or ""),
                trades=int(proposal.get("trades") or 0),
                ev_r=float(proposal.get("ev_r") or 0.0),
                pf=float(proposal.get("pf") or 0.0),
                status="proposed_for_simulation",
                next_gate="live_stream_simulation",
                evidence_json=json.dumps({
                    k: proposal.get(k) for k in (
                        "cycle_id", "venue", "selection",
                        "family_variants", "cost_model")
                    if proposal.get(k) is not None}),
                created_at=moment)
            self._session.add(row)
            self._session.commit()
            recorded.append(self._row(row))
        return {"recorded": recorded, "duplicates": duplicates,
                "live_effect": "none"}

    def list(self, status: str = "proposed_for_simulation",
             limit: int = 100) -> List[Dict[str, Any]]:
        self._require_enabled()
        rows = self._session.execute(
            select(EdgeBreadthSimulationProposalDB).where(
                EdgeBreadthSimulationProposalDB.status == status)
            .order_by(
                EdgeBreadthSimulationProposalDB.created_at.desc())
            .limit(max(1, int(limit)))).scalars().all()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row: EdgeBreadthSimulationProposalDB,
             already_recorded: bool = False) -> Dict[str, Any]:
        return {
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
            "evidence": json.loads(row.evidence_json or "{}"),
            "auto_promotion": False,
            "auto_clearance": False,
            "live_effect": "none",
            "created_at": row.created_at,
            "already_recorded": already_recorded,
        }


def run_edge_breadth_lab(
        session: Session, *,
        families: Sequence[str],
        symbols: Sequence[str],
        timeframes: Sequence[str] = TIMEFRAMES,
        december_protected_symbols: Sequence[str] = (),
        data_dir: Any = None,
        repo_root: Any = None,
        venv_python: Any = None,
        cycle_fn: Optional[Callable] = None,
        caps: Optional[BreadthCaps] = None,
        enabled: Optional[bool] = None,
        free_memory_mb_override: Optional[float] = None,
        active_shadow_agents: int = 0,
        requested_action: str = "",
        now: Optional[float] = None,
        dry_run: bool = False) -> Dict[str, Any]:
    """One wired breadth run: plan -> real lab cycles -> proposals.

    Flag off refuses by name before any plan or lab work. The
    resource guard is evaluated by the runner before the first
    cell, so a deferred run starts no lab cycle. ``dry_run``
    measures flag/plan/memory only: no lab cycle, no row.
    """
    breadth = EdgeBreadth(enabled=enabled, caps=caps)
    if not breadth.enabled:
        raise EdgeBreadthError(
            "edge_breadth_disabled",
            "parallel edge breadth is behind a flag and not "
            "activated")
    protected = tuple(dict.fromkeys(
        [s.upper() for s in DECEMBER_PROTECTED_SYMBOLS]
        + [str(s).upper()
           for s in december_protected_symbols]))
    plan = plan_breadth(
        families, symbols, timeframes=timeframes, caps=caps,
        december_protected_symbols=protected)
    memory = free_memory_mb_override \
        if free_memory_mb_override is not None else _probe_mb()
    if dry_run:
        guard = resource_guard(
            "research", memory, active_shadow_agents)
        return {
            "dry_run": True,
            "cells_planned": plan["cells_planned"],
            "cells_monitor_only": sum(
                1 for c in plan["cells"]
                if c["mode"] == "december_monitor_only"),
            "resource_guard": guard,
            "deferred": None if guard["allowed"]
            else guard["state"],
            "lab_cycles_run": 0,
            "persisted_proposals": [],
            "simulation_gate": "unchanged_mandatory",
            "live_effect": "none",
        }
    root = Path(repo_root) if repo_root else \
        Path(__file__).resolve().parents[1]
    executor = LabCycleExecutor(
        data_dir if data_dir is not None
        else _default_data_dir(root),
        repo_root=root, venv_python=venv_python,
        cycle_fn=cycle_fn,
        december_protected_symbols=protected)
    result = breadth.run(
        plan, executor, free_memory_mb=memory,
        active_shadow_agents=active_shadow_agents,
        requested_action=requested_action)
    result["lab"] = executor.stats
    result["persisted_proposals"] = []
    result["duplicate_proposals"] = []
    if result["simulation_proposals"]:
        store = SimulationProposalStore(session, enabled=True)
        outcome = store.record(
            result["simulation_proposals"], now=now)
        result["persisted_proposals"] = outcome["recorded"]
        result["duplicate_proposals"] = outcome["duplicates"]
    return result


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI: one wired breadth run (owner wiring decision).

    Usage (on the device, repo venv python):
        python -m operations.edge_breadth_lab
            --symbols EURUSD,XAUUSD [--families a,b] [--dry-run]
    Exit 0 on a completed run (deferrals are named states, not
    failure); exit 2 when the run itself is refused (flag off,
    bad plan). December symbols are always monitor-only.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Parallel edge breadth wired to the real lab cycle: "
            "M15/H1 net-of-cost cells, simulation proposals "
            "persisted propose-only, live_effect none"))
    parser.add_argument(
        "--symbols", required=True,
        help="comma-separated lab symbols, e.g. EURUSD,XAUUSD")
    parser.add_argument(
        "--families", default=",".join(FAMILIES),
        help="comma-separated strategy families "
             "(default: all lab families)")
    parser.add_argument(
        "--data-dir", default=None,
        help="lab data dir (default: research/strategy_lab/data)")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="measure flag/plan/memory, write nothing")
    args = parser.parse_args(argv)

    # .env already loaded at module top under __main__, before
    # the persistence imports bound the engine.
    import core.config  # noqa: F401
    from persistence.db import SessionLocal

    session = SessionLocal()
    try:
        result = run_edge_breadth_lab(
            session,
            families=[f.strip() for f in
                      args.families.split(",") if f.strip()],
            symbols=[s.strip() for s in
                     args.symbols.split(",") if s.strip()],
            data_dir=args.data_dir,
            dry_run=args.dry_run)
    except EdgeBreadthError as exc:
        print(json.dumps(
            {"state": exc.code, "detail": str(exc),
             "live_effect": "none"}, ensure_ascii=False))
        return 2
    finally:
        session.close()
    print(json.dumps({
        "dry_run": bool(result.get("dry_run")),
        "cells_planned": result.get("cells_planned"),
        "cells_run": result.get("cells_run", 0),
        "cells_monitor_only": result.get("cells_monitor_only"),
        "deferred": result.get("deferred"),
        "measured": len(result.get("measured") or []),
        "rejected": result.get("rejected") or [],
        "simulation_proposals": len(
            result.get("simulation_proposals") or []),
        "persisted_proposals": len(
            result.get("persisted_proposals") or []),
        "duplicate_proposals": len(
            result.get("duplicate_proposals") or []),
        "lab": result.get("lab"),
        "live_effect": "none",
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
