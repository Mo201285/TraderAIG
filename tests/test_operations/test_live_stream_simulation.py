"""Live-stream simulation gate (design adopted 2026-12-15).

The gate replays the live pipeline over venue bars only, bar by
bar, with stressed costs and injected stale/gap bars, against
pre-registered criteria. A NEW clearance without a passing
simulation in its evidence is refused; December's already-active
entries are protected.
"""
import json
import sys
from types import SimpleNamespace

sys.path.insert(0, ".")

from core.contracts import TradeDirection  # noqa: E402
from operations import lab_cycle_hook as hook  # noqa: E402
from operations.live_stream_simulation import (  # noqa: E402
    SimulationConfig, SimulationCriteria, run_live_stream_simulation,
    validate_simulation_evidence)

SID = "eurusd:ict_liquidity_sweep_reversal:v1:m15"
BASE = 1767225600.0  # 2026-01-01T00:00:00Z
NOW = BASE + 200 * 86400


class StubBoard:
    """Board-shaped stub: always long, records what it was shown."""

    def __init__(self, blocked_by=None):
        self.calls = []
        self.blocked_by = blocked_by

    def deliberate(self, candles, symbol, now=None):
        self.calls.append((candles[-1].time, len(candles), now))
        close = candles[-1].close
        selected = SimpleNamespace(
            school_id="ict", pattern="stub_long",
            direction=TradeDirection.LONG,
            stop_loss=close - 0.001,
            take_profit=[close + 0.0012])
        return SimpleNamespace(
            selected=selected, blocked=bool(self.blocked_by),
            blocked_by=self.blocked_by or "")


def _bars(count, step=900):
    bars = []
    for i in range(count):
        close = 1.10 + (i % 20) * 0.0002
        bars.append({
            "time": BASE + i * step, "open": close,
            "high": close + 0.002, "low": close - 0.00005,
            "close": close})
    return bars


def _run(bars, board=None, **overrides):
    kwargs = dict(strategy_id=SID, symbol="EURUSD", venue="mt5",
                  bars=bars, board=board or StubBoard(), now=NOW,
                  config=SimulationConfig(warmup_bars=5))
    kwargs.update(overrides)
    return run_live_stream_simulation(**kwargs)


def _sim_evidence(strategy_id=SID, **overrides):
    sim = {
        "passed": True, "strategy_id": strategy_id,
        "bar_source": "venue", "valid_until": "2099-01-01T00:00:00Z",
        "criteria": {"min_trades": 30, "min_ev_r": 0.0,
                     "min_pf": 1.1, "max_drawdown_pct": 8.0,
                     "min_window_days": 90.0, "min_oos_days": 30.0,
                     "max_stale_executions": 0},
        "metrics": {"trades": 40, "ev_r": 0.2, "pf": 1.5,
                    "max_drawdown_pct": 3.0, "window_days": 95.0},
        "injected": {"stale": 2, "gap": 2,
                     "executions_on_injected": 0},
    }
    sim.update(overrides)
    return sim


def _evidence(sim=None):
    ev = {
        "bars_m1": 3000, "trades": 46, "win_rate": 0.587,
        "ev_r": 0.2985, "pf": 1.657, "max_drawdown_r": 0.0,
        "oos_ev": 0.148, "walkforward": "3/4", "survival": 0.9495,
        "gates_passed": "7/7",
        "sensitivity": {"core_ok": True, "cost_r": 0.1561,
                        "ev_r": 0.1424, "pf": 1.2745},
        "variant_hash_match": None,
        "verdicts_file": "hidden_files/x.json",
        "verdicts_sha256": "a" * 64,
        "window_utc": "3000 M15 bars",
    }
    if sim is not None:
        ev["live_stream_simulation"] = sim
    return ev


# -- the harness -------------------------------------------------------------

def test_passing_run_meets_preregistered_criteria():
    report = _run(_bars(95 * 96))
    assert report["passed"] is True, report["checks"]
    assert report["metrics"]["trades"] >= 30
    assert report["metrics"]["ev_r"] > 0
    assert report["metrics"]["window_days"] >= 90
    assert report["injected"]["stale"] > 0
    assert report["injected"]["gap"] > 0
    assert report["injected"]["executions_on_injected"] == 0
    assert report["refusals"]["bars_stale"] >= 1
    assert report["refusals"]["bars_gap"] >= 1
    assert report["valid_until"] > report["generated_at"]


def test_no_lookahead_and_next_bar_open_fill():
    board = StubBoard()
    bars = _bars(300)
    report = _run(bars, board=board,
                  criteria=SimulationCriteria(min_trades=1,
                                              min_window_days=0,
                                              min_oos_days=0))
    # The board only ever saw closed bars up to the current one.
    for last_time, _count, now in board.calls:
        assert last_time == now - 900
    times = [c[0] for c in board.calls]
    assert times == sorted(times)
    assert report["trades"]
    first = report["trades"][0]
    assert first["entry_time"] > first["signal_time"]
    # Fill is next bar open + slippage, never the signal close.
    signal_index = next(
        i for i, b in enumerate(bars)
        if abs(b["time"] - (BASE + 5 * 900)) < 1)
    assert first["entry"] != bars[signal_index]["close"]


def test_injected_stale_bars_are_refused_not_deliberated():
    board = StubBoard()
    bars = _bars(120)
    report = _run(
        bars, board=board,
        config=SimulationConfig(warmup_bars=2, inject_every_n_bars=10),
        criteria=SimulationCriteria(min_trades=1, min_window_days=0,
                                    min_oos_days=0))
    assert report["injected"]["stale"] + report["injected"]["gap"] >= 10
    assert report["injected"]["executions_on_injected"] == 0
    assert len(board.calls) < len(bars)


def test_cloud_bars_are_refused():
    report = _run(_bars(100), bar_source="cloud")
    assert report["passed"] is False
    assert report["reason"] == "venue_bars_required"


def test_legacy_strategy_is_refused():
    report = _run(_bars(100),
                  strategy_id="eurusd:ict_liquidity_sweep_reversal:v1")
    assert report["passed"] is False
    assert "legacy_m1_trigger" in report["reason"]


def test_missing_spread_reference_fails_closed():
    report = _run(_bars(200), symbol="USDCNH",
                  strategy_id="usdcnh:ict_liquidity_sweep_reversal:v1:m15")
    assert report["refusals"].get("spread_reference_missing", 0) >= 1
    assert report["metrics"]["trades"] == 0


def test_board_block_is_a_named_refusal():
    report = _run(_bars(200), board=StubBoard(blocked_by="macro"))
    assert report["refusals"].get("macro", 0) >= 1
    assert report["metrics"]["trades"] == 0


def test_short_window_fails_criteria_not_silently():
    report = _run(_bars(10 * 96))
    assert report["passed"] is False
    failed = {c["name"] for c in report["checks"] if not c["passed"]}
    assert "window_days" in failed


# -- adoption block ----------------------------------------------------------

def _write_doc(path, entries):
    doc = {"account": "1556265", "accounts": ["1556265"],
           "program": "december", "broker": "FTTrading",
           "server": "FTTrading-Server", "venue": "mt5",
           "draft": False, "updated_at": "2026-12-15T00:00:00Z",
           "cleared": entries}
    path.write_text(json.dumps(doc), encoding="utf-8")


def _entry(evidence, strategy_id=SID):
    return hook.build_clearance_entry(
        strategy_id=strategy_id, asset="EURUSD",
        family="ict_liquidity_sweep_reversal", decision="cleared",
        cleared_at="2026-12-15T00:00:00Z",
        cleared_by="governance (user decision)", evidence=evidence,
        venue="mt5")


def test_new_clearance_without_simulation_is_refused(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    result = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=_entry(_evidence()),
        root=tmp_path)
    assert result["ok"] is False
    assert "live_stream_simulation_missing" in result["reason"]
    assert json.loads(path.read_text())["cleared"] == []


def test_new_clearance_with_passing_simulation_is_added(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    result = hook.adopt_clearance_entry(
        clearance_file="cleared.json",
        entry=_entry(_evidence(_sim_evidence())), root=tmp_path)
    assert result["ok"] is True and result["action"] == "added"


def test_failed_expired_or_weakened_simulation_is_refused(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    for sim, code in (
            (_sim_evidence(passed=False), "live_stream_simulation_failed"),
            (_sim_evidence(valid_until="2020-01-01T00:00:00Z"),
             "live_stream_simulation_expired"),
            (_sim_evidence(criteria={"min_trades": 5, "min_pf": 1.1,
                                     "max_drawdown_pct": 8.0,
                                     "min_window_days": 90.0,
                                     "min_oos_days": 30.0,
                                     "max_stale_executions": 0}),
             "live_stream_simulation_criteria_weakened")):
        result = hook.adopt_clearance_entry(
            clearance_file="cleared.json",
            entry=_entry(_evidence(sim)), root=tmp_path)
        assert result["ok"] is False
        assert code in result["reason"], result


def test_december_active_entry_update_is_protected(tmp_path):
    # Already active (December): updating evidence in place needs
    # no simulation -- the gate blocks becoming cleared only.
    path = tmp_path / "cleared.json"
    stored = _entry(_evidence())
    _write_doc(path, [stored])
    updated = _entry(_evidence())
    updated["evidence"]["trades"] = 47
    result = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=updated, root=tmp_path)
    assert result["ok"] is True and result["action"] == "updated"


def test_simulation_evidence_strategy_mismatch():
    verdict = validate_simulation_evidence(
        _evidence(_sim_evidence("btcusd:x:v1:m15")), SID, now=NOW)
    assert verdict["ok"] is False
    assert verdict["reason"] == (
        "live_stream_simulation_strategy_mismatch")
