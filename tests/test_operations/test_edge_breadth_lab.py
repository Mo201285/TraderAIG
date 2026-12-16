"""Edge-breadth lab wiring (approved 2026-12-16).

The injected executor is now the real lab cycle seam and
simulation proposals persist propose-only -- behind
TRADERAIG_EDGE_BREADTH (default off), resource guard first,
December monitor-only at every layer. Tests drive a fake cycle
writing the real archive shape; the live registry/DB are never
touched.
"""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.edge_breadth import (  # noqa: E402
    FAMILIES, BreadthCaps, EdgeBreadthError)
from operations.edge_breadth_lab import (  # noqa: E402
    LabCycleExecutor, SimulationProposalStore,
    run_edge_breadth_lab)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import (  # noqa: E402
    EdgeBreadthSimulationProposalDB)

NOW = 1767225600.0
FAM = "structure_bos_continuation"
FAM2 = "ict_fvg_continuation"


@pytest.fixture()
def session():
    s = bind_test_session()
    s.query(EdgeBreadthSimulationProposalDB).delete()
    s.commit()
    yield s
    s.query(EdgeBreadthSimulationProposalDB).delete()
    s.commit()
    s.close()


def _report(symbol, family, tf, version, samples=40, ev=0.2,
            pf=1.4):
    return {
        "strategy_id": "%s:%s:v%d:%s" % (
            symbol.lower(), family, version, tf.lower()),
        "asset": symbol, "timeframe": tf, "samples": samples,
        "expected_value": ev, "profit_factor": pf,
        "passed": False, "gates": {},
    }


class FakeCycle:
    """The run_cycle seam: archives results.json per frame."""

    def __init__(self, reports=None, frame_status="evaluated",
                 cost_model="per_trade_spread_r"):
        self.calls = []
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()
        self._reports = reports
        self._frame_status = frame_status
        self._cost_model = cost_model

    def __call__(self, data_dir, repo_root, venv_python,
                 assets=None, count=3000):
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(0.02)  # widen any race window
            symbol = assets[0].upper()
            self.calls.append(symbol)
            cycle_id = "20261216-180000"
            per_frame = {}
            for tf in ("M15", "H1"):
                per_frame[tf] = {
                    "status": self._frame_status,
                    "reason": "" if self._frame_status
                    == "evaluated" else "feed stale",
                    "timeframe": tf}
                if self._frame_status != "evaluated":
                    continue
                dest = (Path(data_dir) / "autogen" / cycle_id
                        / symbol.lower() / tf.lower())
                dest.mkdir(parents=True, exist_ok=True)
                reports = self._reports
                if reports is None:
                    reports = [
                        _report(symbol, FAM, tf, 0, ev=0.1),
                        _report(symbol, FAM, tf, 1, ev=0.25),
                        _report(symbol, FAM2, tf, 0, ev=-0.1,
                                pf=0.8),
                    ]
                (dest / "results.json").write_text(json.dumps({
                    "cycle_id": cycle_id, "timeframe": tf,
                    "cost_model": {"venue": "mt5",
                                   "model": self._cost_model},
                    "validation_reports": reports,
                }), encoding="utf-8")
            summary = {
                "cycle_id": cycle_id,
                "assets": {symbol.lower(): {
                    "status": self._frame_status,
                    "timeframes": per_frame}},
            }
            return (0 if self._frame_status == "evaluated"
                    else 2), summary
        finally:
            with self._lock:
                self.active -= 1


def _run(session, tmp_path, cycle, **over):
    kwargs = dict(
        families=[FAM, FAM2], symbols=["EURUSD", "XAUUSD"],
        data_dir=tmp_path, cycle_fn=cycle, enabled=True,
        free_memory_mb_override=500, now=NOW)
    kwargs.update(over)
    return run_edge_breadth_lab(session, **kwargs)


def test_flag_off_refuses_before_any_lab_work(session, tmp_path,
                                               monkeypatch):
    monkeypatch.delenv("TRADERAIG_EDGE_BREADTH", raising=False)
    cycle = FakeCycle()
    with pytest.raises(EdgeBreadthError) as exc:
        run_edge_breadth_lab(
            session, families=[FAM], symbols=["EURUSD"],
            data_dir=tmp_path, cycle_fn=cycle,
            free_memory_mb_override=500)
    assert exc.value.code == "edge_breadth_disabled"
    assert cycle.calls == []
    assert session.query(
        EdgeBreadthSimulationProposalDB).count() == 0


def test_wired_run_measures_persists_and_names_variant(
        session, tmp_path):
    cycle = FakeCycle()
    result = _run(session, tmp_path, cycle)
    # One real cycle per symbol, cached across families/frames.
    assert sorted(cycle.calls) == ["EURUSD", "XAUUSD"]
    assert result["lab"]["lab_cycles_run"] == 2
    assert result["lab"]["lab_cache_hits"] >= 2
    assert result["lab"]["registry_write"] == \
        "research_candidate_only_generation_guard"
    # Best-EV variant declared, identity carried to the proposal.
    proposals = result["simulation_proposals"]
    assert proposals
    for proposal in proposals:
        assert proposal["family"] == FAM
        assert proposal["strategy_id"].endswith(":v1:m15") or \
            proposal["strategy_id"].endswith(":v1:h1")
        assert proposal["selection"] == \
            "best_ev_variant_declared"
        assert proposal["status"] == "proposed_for_simulation"
        assert proposal["auto_promotion"] is False
        assert proposal["auto_clearance"] is False
    persisted = result["persisted_proposals"]
    assert len(persisted) == len(proposals)
    assert session.query(
        EdgeBreadthSimulationProposalDB).count() == \
        len(proposals)
    rows = SimulationProposalStore(
        session, enabled=True).list()
    assert {r["cell_id"] for r in rows} == \
        {p["cell_id"] for p in proposals}
    assert all(r["next_gate"] == "live_stream_simulation"
               and r["live_effect"] == "none" for r in rows)
    assert result["live_effect"] == "none"


def test_persistence_idempotent_on_same_evidence(session,
                                                 tmp_path):
    cycle = FakeCycle()
    first = _run(session, tmp_path, cycle)
    second = _run(session, tmp_path, cycle)
    assert first["persisted_proposals"]
    assert second["persisted_proposals"] == []
    assert len(second["duplicate_proposals"]) == \
        len(first["persisted_proposals"])
    assert all(d["already_recorded"]
               for d in second["duplicate_proposals"])
    assert session.query(
        EdgeBreadthSimulationProposalDB).count() == \
        len(first["persisted_proposals"])


def test_lab_cycles_serialized_single_writer(session, tmp_path):
    cycle = FakeCycle()
    _run(session, tmp_path, cycle,
         symbols=["EURUSD", "XAUUSD", "GBPUSD", "AUDUSD"],
         caps=BreadthCaps(max_total_variants=1920))
    # Parallel cells, but the shared registry is single-writer.
    assert cycle.max_active == 1
    assert len(cycle.calls) == 4


def test_december_never_reaches_executor(session, tmp_path):
    cycle = FakeCycle()
    result = _run(session, tmp_path, cycle,
                  symbols=["BTCUSD", "EURUSD"])
    assert "BTCUSD" not in cycle.calls
    assert result["cells_monitor_only"] == 4
    assert all(p["symbol"] != "BTCUSD"
               for p in result["persisted_proposals"])
    executor = LabCycleExecutor(tmp_path, cycle_fn=cycle)
    with pytest.raises(EdgeBreadthError) as exc:
        executor({"family": FAM, "symbol": "USDCAD",
                  "timeframe": "M15"})
    assert exc.value.code == "december_monitor_only"


def test_ungenerated_family_and_outside_symbol_named(
        session, tmp_path):
    cycle = FakeCycle()
    result = _run(session, tmp_path, cycle,
                  families=["wyckoff_spring"],
                  symbols=["EURUSD"])
    assert result["simulation_proposals"] == []
    assert result["persisted_proposals"] == []
    assert {r["detail"] for r in result["rejected"]} == \
        {"breadth_family_not_generated"}
    executor = LabCycleExecutor(tmp_path, cycle_fn=cycle)
    with pytest.raises(EdgeBreadthError) as exc:
        executor({"family": FAM, "symbol": "US100",
                  "timeframe": "M15"})
    assert exc.value.code == "breadth_symbol_outside_lab_set"


def test_skipped_frame_and_gross_costs_rejected_by_name(
        session, tmp_path):
    skipped = _run(session, tmp_path,
                   FakeCycle(frame_status="skipped"),
                   symbols=["EURUSD"])
    assert skipped["simulation_proposals"] == []
    assert {r["detail"] for r in skipped["rejected"]} == \
        {"breadth_lab_skipped"}
    gross = _run(session, tmp_path,
                 FakeCycle(cost_model="undeclared"),
                 symbols=["EURUSD"])
    assert gross["simulation_proposals"] == []
    assert {r["state"] for r in gross["rejected"]} == \
        {"breadth_evidence_not_net_of_costs"}


def test_resource_guard_defers_before_lab(session, tmp_path,
                                          monkeypatch):
    cycle = FakeCycle()
    low = _run(session, tmp_path, cycle,
               free_memory_mb_override=80)
    assert low["deferred"] == "resource_guard_deferred"
    assert cycle.calls == []
    monkeypatch.setattr(
        "operations.edge_breadth_lab._probe_mb", lambda: None)
    unmeasured = run_edge_breadth_lab(
        session, families=[FAM], symbols=["EURUSD"],
        data_dir=tmp_path, cycle_fn=cycle, enabled=True,
        now=NOW)
    assert unmeasured["deferred"] == "unmeasurable_named"
    assert cycle.calls == []


def test_dry_run_writes_nothing(session, tmp_path):
    cycle = FakeCycle()
    result = _run(session, tmp_path, cycle, dry_run=True)
    assert result["dry_run"] is True
    assert result["lab_cycles_run"] == 0
    assert cycle.calls == []
    assert session.query(
        EdgeBreadthSimulationProposalDB).count() == 0


def test_forbidden_action_and_store_flag_refused(session,
                                                 tmp_path):
    cycle = FakeCycle()
    with pytest.raises(EdgeBreadthError) as exc:
        _run(session, tmp_path, cycle,
             requested_action="clearance")
    assert exc.value.code == "breadth_forbidden_action"
    assert cycle.calls == []
    store = SimulationProposalStore(session, enabled=False)
    with pytest.raises(EdgeBreadthError) as exc:
        store.record([{"cell_id": "x"}])
    assert exc.value.code == "edge_breadth_disabled"
    assert set(FAMILIES)  # plan vocabulary unchanged
