"""Parallel edge-breadth generation (approved 2026-12-16).

More hypotheses in parallel, never a weaker gate: M15/H1
net-of-cost cells, caps, resource guard, simulation proposals
only, December monitor-only, behind TRADERAIG_EDGE_BREADTH.
"""
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.edge_breadth import (  # noqa: E402
    FAMILIES, BreadthCaps, EdgeBreadth, EdgeBreadthError,
    edge_breadth_enabled_by_env, plan_breadth)

FAM = list(FAMILIES[:3])
SYMS = ["BTCUSD", "EURUSD", "XAUUSD", "US100"]


def _evidence(cell, **over):
    ev = {"timeframe": cell["timeframe"], "net_of_costs": True,
          "trades": 40, "ev_r": 0.2, "pf": 1.4}
    ev.update(over)
    return ev


def test_flag_defaults_off_and_run_refuses(monkeypatch):
    monkeypatch.delenv("TRADERAIG_EDGE_BREADTH", raising=False)
    assert edge_breadth_enabled_by_env() is False
    plan = plan_breadth(FAM, SYMS)
    with pytest.raises(EdgeBreadthError) as exc:
        EdgeBreadth().run(plan, _evidence, free_memory_mb=500)
    assert exc.value.code == "edge_breadth_disabled"


def test_plan_interleaves_families_and_caps_cells():
    plan = plan_breadth(FAM, SYMS, caps=BreadthCaps(max_cells=6))
    assert plan["cells_planned"] == 6
    assert plan["truncated"] is True
    assert plan["truncation_state"] == "breadth_cell_cap"
    # Diversity first: all three families in the first slice.
    assert {c["family"] for c in plan["cells"][:3]} == set(FAM)
    assert plan["simulation_gate"] == "unchanged_mandatory"
    assert plan["live_effect"] == "none"


def test_legacy_m1_and_unknown_family_refused_by_name():
    with pytest.raises(EdgeBreadthError) as exc:
        plan_breadth(FAM, SYMS, timeframes=["M1"])
    assert exc.value.code == "breadth_timeframe_refused"
    with pytest.raises(EdgeBreadthError) as exc:
        plan_breadth(["invented_family"], SYMS)
    assert exc.value.code == "breadth_family_unknown"


def test_total_variant_cap_bounds_cells():
    caps = BreadthCaps(max_cells=48, variants_per_cell=40,
                       max_total_variants=120)
    plan = plan_breadth(FAM, SYMS, caps=caps)
    assert plan["cells_planned"] == 3
    assert plan["variants_cap_total"] == 120


def test_parallel_run_proposes_simulation_only():
    plan = plan_breadth(FAM[:2], SYMS[:2])
    seen_threads = set()
    barrier = threading.Barrier(2)

    def runner(cell):
        seen_threads.add(threading.get_ident())
        barrier.wait(timeout=5)
        return _evidence(cell)

    result = EdgeBreadth(enabled=True).run(
        plan, runner, free_memory_mb=500)
    assert result["cells_run"] == len(plan["cells"])
    assert len(seen_threads) >= 2  # genuinely parallel
    assert result["simulation_proposals"]
    for proposal in result["simulation_proposals"]:
        assert proposal["status"] == "proposed_for_simulation"
        assert proposal["next_gate"] == "live_stream_simulation"
        assert proposal["auto_promotion"] is False
        assert proposal["auto_clearance"] is False
    assert result["live_effect"] == "none"


def test_proposal_cap_and_candidate_floor():
    plan = plan_breadth(FAM, SYMS)
    result = EdgeBreadth(enabled=True).run(
        plan, _evidence, free_memory_mb=500)
    assert len(result["simulation_proposals"]) == 3
    assert result["proposals_over_cap_state"] == \
        "breadth_proposal_cap"
    weak = EdgeBreadth(enabled=True).run(
        plan, lambda c: _evidence(c, trades=29),
        free_memory_mb=500)
    assert weak["simulation_proposals"] == []
    assert weak["measured"]  # measured, just below the floor


def test_non_net_or_untagged_evidence_rejected_by_name():
    plan = plan_breadth(FAM[:1], SYMS[:1], timeframes=["M15"])
    gross = EdgeBreadth(enabled=True).run(
        plan, lambda c: _evidence(c, net_of_costs=False),
        free_memory_mb=500)
    assert gross["rejected"][0]["state"] == \
        "breadth_evidence_not_net_of_costs"
    assert gross["simulation_proposals"] == []
    wrong_tf = EdgeBreadth(enabled=True).run(
        plan, lambda c: _evidence(c, timeframe="H1"),
        free_memory_mb=500)
    assert wrong_tf["rejected"][0]["state"] == \
        "breadth_evidence_timeframe_mismatch"


def test_resource_guard_defers_by_name():
    plan = plan_breadth(FAM, SYMS)
    low = EdgeBreadth(enabled=True).run(
        plan, _evidence, free_memory_mb=80)
    assert low["deferred"] == "resource_guard_deferred"
    assert low["cells_run"] == 0
    unmeasured = EdgeBreadth(enabled=True).run(
        plan, _evidence, free_memory_mb=None)
    assert unmeasured["deferred"] == "unmeasurable_named"
    assert unmeasured["cells_run"] == 0


def test_december_cells_monitor_only_never_run():
    plan = plan_breadth(
        FAM[:1], ["BTCUSD", "EURUSD"],
        december_protected_symbols=["BTCUSD"])
    ran = []

    def runner(cell):
        ran.append(cell["symbol"])
        return _evidence(cell)

    result = EdgeBreadth(enabled=True).run(
        plan, runner, free_memory_mb=500)
    assert "BTCUSD" not in ran
    assert result["cells_monitor_only"] == 2
    assert all(p["symbol"] != "BTCUSD"
               for p in result["simulation_proposals"])


def test_forbidden_actions_refused_by_name():
    plan = plan_breadth(FAM, SYMS)
    for action in ("stage_promotion", "clearance",
                   "simulation_gate_waiver"):
        with pytest.raises(EdgeBreadthError) as exc:
            EdgeBreadth(enabled=True).run(
                plan, _evidence, free_memory_mb=500,
                requested_action=action)
        assert exc.value.code == "breadth_forbidden_action"


def test_cell_failure_named_not_fatal():
    plan = plan_breadth(FAM[:1], SYMS[:2], timeframes=["M15"])

    def runner(cell):
        if cell["symbol"] == "BTCUSD":
            raise RuntimeError("boom")
        return _evidence(cell)

    result = EdgeBreadth(enabled=True).run(
        plan, runner, free_memory_mb=500)
    assert result["rejected"][0]["state"] == "breadth_cell_failed"
    assert len(result["measured"]) == 1
