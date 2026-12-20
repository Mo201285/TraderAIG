"""Simulation gate runner (2026-12-20): the missing caller.

A proposed_for_simulation row sat idle because nothing ran the
live-stream simulation or wrote its result back as evidence.
The runner measures one proposal restricted to its own school
+ pattern, under the pre-registered criteria unweakened, names
memory / venue-bar shortages instead of zeroing them, and
writes the outcome onto the row's evidence -- measurement only,
status unchanged, no promotion/clearance/consent/execution.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection  # noqa: E402
from operations.governance_board import gate_state  # noqa: E402
from operations.live_stream_simulation import (  # noqa: E402
    SimulationCriteria, validate_simulation_evidence)
from operations.simulation_gate_runner import (  # noqa: E402
    RestrictedBoard, SimulationGateRunnerError,
    record_gate_evidence, run_gate_for_proposal)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import EdgeBreadthSimulationProposalDB  # noqa: E402

SID = "eurusd:ict_liquidity_sweep_reversal:v3:h1"
BASE = 1767225600.0  # 2026-01-01T00:00:00Z
NOW = BASE + 200 * 86400


class StubBoard:
    """Board-shaped stub selecting a fixed school/pattern."""

    def __init__(self, school_id="ict",
                 pattern="liquidity_sweep_reversal"):
        self.school_id = school_id
        self.pattern = pattern
        self.calls = 0

    def deliberate(self, candles, symbol, now=None):
        self.calls += 1
        close = candles[-1].close
        selected = SimpleNamespace(
            school_id=self.school_id, pattern=self.pattern,
            direction=TradeDirection.LONG,
            stop_loss=close - 0.0010,
            take_profit=[close + 0.0012])
        return SimpleNamespace(selected=selected, blocked=False,
                               blocked_by="")


def _bars(days=95):
    bars = []
    for i in range(days * 24):
        close = 1.10 + (i % 20) * 0.0002
        bars.append({
            "time": BASE + i * 3600, "open": close,
            "high": close + 0.002, "low": close - 0.00005,
            "close": close})
    return bars


def _run(bars=None, board=None, **overrides):
    kwargs = dict(
        strategy_id=SID, bars=_bars() if bars is None else bars,
        board=board or StubBoard(), free_memory_mb=500.0, now=NOW)
    kwargs.update(overrides)
    return run_gate_for_proposal(**kwargs)


@pytest.fixture()
def session():
    s = bind_test_session()
    s.query(EdgeBreadthSimulationProposalDB).delete()
    s.commit()
    yield s
    s.query(EdgeBreadthSimulationProposalDB).delete()
    s.commit()
    s.close()


def _seed(session, evidence=None):
    session.add(EdgeBreadthSimulationProposalDB(
        proposal_id="p-eurusd-h1", evidence_key="e-eurusd-h1",
        cell_id="ict_liquidity_sweep_reversal:EURUSD:H1",
        family="ict_liquidity_sweep_reversal", symbol="EURUSD",
        timeframe="H1", strategy_id=SID, trades=77,
        ev_r=0.0792, pf=1.1283,
        status="proposed_for_simulation",
        next_gate="live_stream_simulation",
        evidence_json=json.dumps(evidence or {
            "cycle_id": "c1", "venue": "mt5",
            "selection": "best_ev_variant_declared"}),
        created_at=NOW))
    session.commit()


# -- scope restriction ----------------------------------------------------

def test_restricted_board_blocks_out_of_scope_pattern_by_name():
    board = RestrictedBoard(
        StubBoard(pattern="fvg_continuation"),
        "ict", "liquidity_sweep_reversal")
    delib = board.deliberate(
        [SimpleNamespace(close=1.10)], "EURUSD", now=NOW)
    assert delib.blocked is True
    assert delib.blocked_by == "pattern_outside_measurement_scope"


def test_measured_run_counts_only_ict_sweep_trades():
    outcome = _run()
    assert outcome["state"] == "measured", outcome
    report = outcome["report"]
    assert report["criteria"]["min_trades"] == 30
    assert report["criteria"]["min_pf"] == 1.1
    assert report["criteria"]["max_drawdown_pct"] == 8.0
    assert report["criteria"]["min_window_days"] == 90.0
    assert report["trades"]
    assert {t["school_id"] for t in report["trades"]} == {"ict"}
    assert {t["pattern"] for t in report["trades"]} == {
        "liquidity_sweep_reversal"}
    assert outcome["attempt"]["scope"]["school_id"] == "ict"
    # No recorded spread on these bars: the stressed reference
    # assumption is named in the attempt, never hidden.
    assert outcome["attempt"]["spread_source"] == (
        "reference_spread_stressed_1.5x")
    assert outcome["live_effect"] == "none"


def test_other_ict_pattern_is_refused_not_measured_as_v3():
    outcome = _run(board=StubBoard(pattern="breaker_mitigation"))
    report = outcome["report"]
    assert report["metrics"]["trades"] == 0
    assert report["refusals"][
        "pattern_outside_measurement_scope"] >= 1
    assert report["passed"] is False


def test_unmapped_family_is_blocked_by_name():
    outcome = _run(strategy_id="eurusd:wyckoff_spring:v1:h1")
    assert outcome["state"] == "blocked_named"
    assert outcome["reason"] == "simulation_scope_unmapped"
    assert outcome["report"] is None


# -- named shortages --------------------------------------------------------

def test_memory_shortage_defers_by_name_without_measuring():
    board = StubBoard()
    outcome = _run(board=board, free_memory_mb=93.0)
    assert outcome["state"] == "blocked_named"
    assert outcome["reason"] == "resource_guard_deferred"
    assert outcome["attempt"]["free_memory_mb"] == 93.0
    assert outcome["attempt"]["min_free_mb"] == 150.0
    assert board.calls == 0


def test_unmeasured_memory_is_named_not_read_as_headroom():
    outcome = _run(free_memory_mb=None,
                   memory_probe=lambda: None)
    assert outcome["reason"] == "free_memory_unmeasured"


def test_short_venue_window_is_named_with_actual_and_required():
    outcome = _run(bars=_bars(days=12))
    assert outcome["state"] == "blocked_named"
    assert outcome["reason"] == "venue_bars_window_short"
    assert outcome["attempt"]["required_window_days"] == 90.0
    assert outcome["attempt"]["window_days"] < 90.0
    assert outcome["attempt"]["bars"] == 12 * 24


def test_non_venue_bars_and_missing_bars_are_named():
    assert _run(bar_source="cloud")["reason"] == (
        "venue_bars_required")
    assert _run(bars=[])["reason"] == "venue_bars_missing"


# -- evidence write-back ----------------------------------------------------

def test_measured_outcome_writes_evidence_preserving_row(session):
    _seed(session)
    outcome = _run()
    recorded = record_gate_evidence(
        session, strategy_id=SID, outcome=outcome)
    assert recorded["status"] == "proposed_for_simulation"
    assert recorded["next_gate"] == "live_stream_simulation"
    row = session.query(EdgeBreadthSimulationProposalDB).one()
    evidence = json.loads(row.evidence_json)
    # Pre-existing lab evidence preserved, gate evidence added.
    assert evidence["cycle_id"] == "c1"
    assert evidence["selection"] == "best_ev_variant_declared"
    sim = evidence["live_stream_simulation"]
    assert sim["strategy_id"] == SID
    assert sim["criteria"]["min_trades"] == (
        SimulationCriteria().min_trades)
    assert sim["trades_recorded"] == sim["metrics"]["trades"]
    assert len(sim["trades_sha256"]) == 64
    assert "trades" not in sim
    assert evidence["simulation_gate_runner"]["state"] == "measured"
    # The board/validator read exactly this shape.
    state = gate_state(evidence)
    assert state["state"] in ("gate_passed", "gate_failed")
    if sim["passed"]:
        assert validate_simulation_evidence(
            evidence, SID, now=NOW)["ok"] is True


def test_blocked_attempt_keeps_gate_pending(session):
    _seed(session)
    outcome = _run(bars=_bars(days=12))
    record_gate_evidence(session, strategy_id=SID, outcome=outcome)
    row = session.query(EdgeBreadthSimulationProposalDB).one()
    evidence = json.loads(row.evidence_json)
    assert "live_stream_simulation" not in evidence
    attempt = evidence["simulation_gate_runner"]
    assert attempt["state"] == "blocked_named"
    assert attempt["reason"] == "venue_bars_window_short"
    assert gate_state(evidence)["state"] == "gate_pending"
    assert row.status == "proposed_for_simulation"


def test_missing_proposal_row_is_named(session):
    with pytest.raises(SimulationGateRunnerError) as exc:
        record_gate_evidence(
            session, strategy_id=SID, outcome=_run())
    assert exc.value.code == "proposal_not_found"
