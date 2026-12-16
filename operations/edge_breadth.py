"""Parallel edge-breadth generation (approved 2026-12-16).

Fastest safe breadth growth is more hypotheses tested in
parallel, never a weaker acceptance gate. Behind
``TRADERAIG_EDGE_BREADTH`` (default off):

* a breadth plan is cells of family x symbol x timeframe,
  interleaved deterministically so a truncated plan keeps family
  and symbol diversity instead of exhausting one family first;
  only M15/H1 cells exist -- a legacy M1 cell is refused by name;
* cells run in parallel through an injected runner (the lab seam)
  under hard caps: cells per run, variants per cell, total
  variants, concurrent workers, and simulation proposals per run;
  the agentic resource guard defers the whole run by name below
  150MB free or when memory is unmeasured -- generation never
  competes with execution (2026-12-13/14 choke lesson);
* a cell result counts only with timeframe-tagged, net-of-costs
  evidence matching its cell; anything else is rejected by name,
  never read as edge. A cell meeting the pre-registered floor
  (>=30 trades, EV>0, PF>1.1 net of costs) becomes a
  live-stream-simulation *proposal* only: the simulation gate is
  unchanged and still mandatory, then governance decides. This
  module writes no registry entry, promotes nothing, opens no
  clearance, and changes no risk limit; ``live_effect`` is always
  ``"none"`` and forbidden actions are refused by name;
* December-protected cells are monitor-only: never executed,
  never proposed, reported by name. Totals are never combined
  across accounts; a plan is account-scoped or research-scoped.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

from operations.agentic_team import resource_guard
from research.strategy_lab.contracts import StrategyFamily

__all__ = [
    "ENV_FLAG", "TIMEFRAMES", "FAMILIES", "EdgeBreadthError",
    "BreadthCaps", "EdgeBreadth", "plan_breadth",
    "edge_breadth_enabled_by_env",
]

ENV_FLAG = "TRADERAIG_EDGE_BREADTH"
TIMEFRAMES = ("M15", "H1")
FAMILIES = tuple(f.value for f in StrategyFamily)

FORBIDDEN_ACTIONS = (
    "stage_promotion", "clearance", "live_consent",
    "risk_limit_change", "real_money", "return_promise",
    "simulation_gate_waiver",
)

# Pre-registered candidate floor: same numbers the simulation
# gate demands downstream, applied here only to *propose* a
# simulation -- never to skip it.
CANDIDATE_MIN_TRADES = 30
CANDIDATE_MIN_PF = 1.1


def edge_breadth_enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0").strip().lower() in (
        "1", "true", "yes", "on")


class EdgeBreadthError(RuntimeError):
    """Named refusal: ``code`` is the machine-readable reason."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class BreadthCaps:
    """Hard caps, declared before the run, never tuned to it."""

    max_cells: int = 48
    variants_per_cell: int = 40
    max_total_variants: int = 480
    max_workers: int = 2
    max_simulation_proposals: int = 3


def _cell(family: str, symbol: str, timeframe: str,
          caps: BreadthCaps, december: bool) -> Dict[str, Any]:
    return {
        "cell_id": "%s|%s|%s" % (family, symbol, timeframe),
        "family": family,
        "symbol": symbol,
        "timeframe": timeframe,
        "variants_cap": caps.variants_per_cell,
        "net_of_costs_required": True,
        "simulation_gate_required": True,
        "mode": ("december_monitor_only" if december
                 else "propose_only"),
        "live_effect": "none",
    }


def plan_breadth(
        families: Sequence[str], symbols: Sequence[str],
        timeframes: Sequence[str] = TIMEFRAMES,
        caps: Optional[BreadthCaps] = None,
        december_protected_symbols: Sequence[str] = (),
        ) -> Dict[str, Any]:
    """Deterministic breadth plan (pure).

    Cells interleave round-robin over families, then symbols, so
    truncation at ``max_cells`` keeps diversity. Unknown families
    and non-M15/H1 timeframes are refused by name -- breadth never
    reopens the legacy M1 trigger.
    """
    caps = caps or BreadthCaps()
    fams = list(dict.fromkeys(str(f) for f in families))
    syms = list(dict.fromkeys(
        str(s).upper() for s in symbols if str(s).strip()))
    tfs = list(dict.fromkeys(
        str(t).upper() for t in timeframes))
    unknown = [f for f in fams if f not in FAMILIES]
    if unknown:
        raise EdgeBreadthError(
            "breadth_family_unknown",
            "unknown strategy families: %s" % ",".join(unknown))
    bad_tf = [t for t in tfs if t not in TIMEFRAMES]
    if bad_tf:
        raise EdgeBreadthError(
            "breadth_timeframe_refused",
            "breadth cells are M15/H1 only; refused: %s"
            % ",".join(bad_tf))
    if not fams or not syms or not tfs:
        raise EdgeBreadthError(
            "breadth_plan_empty",
            "families, symbols and timeframes are all required")
    protected = {str(s).upper()
                 for s in december_protected_symbols}
    # Round-robin by (symbol, timeframe) slice across families:
    # every family appears before any family repeats.
    ordered: List[Dict[str, Any]] = []
    for symbol in syms:
        for tf in tfs:
            for family in fams:
                ordered.append(_cell(
                    family, symbol, tf, caps,
                    symbol in protected))
    total_variants_cap = min(
        caps.max_total_variants,
        caps.max_cells * caps.variants_per_cell)
    cell_cap = min(caps.max_cells,
                   total_variants_cap // caps.variants_per_cell)
    cells = ordered[:cell_cap]
    return {
        "cells": cells,
        "cells_planned": len(cells),
        "cells_available": len(ordered),
        "truncated": len(ordered) > len(cells),
        "truncation_state": (
            "breadth_cell_cap" if len(ordered) > len(cells)
            else "complete"),
        "families": sorted({c["family"] for c in cells}),
        "symbols": sorted({c["symbol"] for c in cells}),
        "timeframes": sorted({c["timeframe"] for c in cells}),
        "variants_cap_total": len(cells) * caps.variants_per_cell,
        "net_of_costs_required": True,
        "simulation_gate": "unchanged_mandatory",
        "sunday_audit": "retained",
        "live_effect": "none",
    }


def _validate_evidence(cell: Dict[str, Any],
                       evidence: Any) -> Optional[str]:
    """None when the evidence counts; else the named rejection."""
    if not isinstance(evidence, dict):
        return "breadth_evidence_missing"
    if str(evidence.get("timeframe") or "").upper() \
            != cell["timeframe"]:
        return "breadth_evidence_timeframe_mismatch"
    if evidence.get("net_of_costs") is not True:
        return "breadth_evidence_not_net_of_costs"
    for key in ("trades", "ev_r", "pf"):
        value = evidence.get(key)
        if not isinstance(value, (int, float)) \
                or isinstance(value, bool):
            return "breadth_evidence_unmeasurable_named"
    return None


class EdgeBreadth:
    """Parallel breadth runner over an injected lab seam.

    ``enabled=None`` reads the env flag (default off). The runner
    receives one cell and returns its evidence dict; this class
    never writes a registry, clearance, or account state.
    """

    def __init__(self, enabled: Optional[bool] = None,
                 caps: Optional[BreadthCaps] = None) -> None:
        self._enabled = edge_breadth_enabled_by_env() \
            if enabled is None else bool(enabled)
        self._caps = caps or BreadthCaps()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def run(self, plan: Dict[str, Any],
            runner: Callable[[Dict[str, Any]], Dict[str, Any]],
            *, free_memory_mb: Optional[float] = None,
            active_shadow_agents: int = 0,
            requested_action: str = "") -> Dict[str, Any]:
        if not self._enabled:
            raise EdgeBreadthError(
                "edge_breadth_disabled",
                "parallel edge breadth is behind a flag and not "
                "activated")
        if requested_action in FORBIDDEN_ACTIONS:
            raise EdgeBreadthError(
                "breadth_forbidden_action",
                "breadth generation cannot request %s; governance "
                "alone decides" % requested_action)
        cells = list(plan.get("cells") or [])
        monitor = [c for c in cells
                   if c.get("mode") == "december_monitor_only"]
        runnable = [c for c in cells
                    if c.get("mode") != "december_monitor_only"]
        result: Dict[str, Any] = {
            "cells_planned": len(cells),
            "cells_monitor_only": len(monitor),
            "monitor_only_cells": [c["cell_id"] for c in monitor],
            "cells_run": 0,
            "deferred": None,
            "rejected": [],
            "measured": [],
            "simulation_proposals": [],
            "auto_promotion": False,
            "auto_clearance": False,
            "simulation_gate": "unchanged_mandatory",
            "sunday_audit": "retained",
            "live_effect": "none",
        }
        if not runnable:
            result["deferred"] = (
                "december_monitor_only" if monitor
                else "breadth_plan_empty")
            return result
        guard = resource_guard(
            "research", free_memory_mb, active_shadow_agents)
        result["resource_guard"] = guard
        if not guard["allowed"]:
            result["deferred"] = guard["state"]
            return result
        workers = max(1, min(self._caps.max_workers,
                             len(runnable)))

        def _one(cell: Dict[str, Any]) -> Dict[str, Any]:
            try:
                evidence = runner(cell)
            except Exception as exc:  # noqa: BLE001 -- named
                return {"cell": cell,
                        "rejection": "breadth_cell_failed",
                        "detail": getattr(
                            exc, "code", type(exc).__name__)}
            rejection = _validate_evidence(cell, evidence)
            return {"cell": cell, "evidence": evidence,
                    "rejection": rejection}

        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(_one, runnable))
        result["cells_run"] = len(outcomes)
        result["workers"] = workers
        candidates: List[Dict[str, Any]] = []
        for outcome in outcomes:
            cell = outcome["cell"]
            if outcome["rejection"]:
                rejected = {
                    "cell_id": cell["cell_id"],
                    "state": outcome["rejection"],
                }
                if outcome.get("detail"):
                    rejected["detail"] = outcome["detail"]
                result["rejected"].append(rejected)
                continue
            ev = outcome["evidence"]
            measured = {
                "cell_id": cell["cell_id"],
                "family": cell["family"],
                "symbol": cell["symbol"],
                "timeframe": cell["timeframe"],
                "trades": int(ev["trades"]),
                "ev_r": float(ev["ev_r"]),
                "pf": float(ev["pf"]),
                "net_of_costs": True,
                "live_effect": "none",
            }
            # Declared evidence identity rides through so a
            # persisted proposal names the exact variant/cycle
            # it came from; absent fields stay absent.
            for key in ("strategy_id", "cycle_id", "venue",
                        "selection", "family_variants",
                        "cost_model"):
                if ev.get(key) is not None:
                    measured[key] = ev[key]
            result["measured"].append(measured)
            if measured["trades"] >= CANDIDATE_MIN_TRADES \
                    and measured["ev_r"] > 0 \
                    and measured["pf"] > CANDIDATE_MIN_PF:
                candidates.append(measured)
        candidates.sort(key=lambda m: m["ev_r"], reverse=True)
        cap = self._caps.max_simulation_proposals
        for measured in candidates[:cap]:
            result["simulation_proposals"].append({
                **measured,
                "status": "proposed_for_simulation",
                "next_gate": "live_stream_simulation",
                "auto_promotion": False,
                "auto_clearance": False,
            })
        if len(candidates) > cap:
            result["proposals_over_cap"] = (
                len(candidates) - cap)
            result["proposals_over_cap_state"] = (
                "breadth_proposal_cap")
        return result
