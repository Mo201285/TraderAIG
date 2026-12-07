"""Match-Trader venue retest tests (design §9).

Covers the new fetch script only: pagination against a fake transport,
the bar-to-CSV mapping, the lab invocation (generation guard + cost_r),
the median SL distance, the verdict rows, and the cleared-file shape.
The merge-rule cases live in test_merge_retest_verdicts.py; the
sl_dist flatten is covered in test_runner.py.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_retest_script():
    spec = importlib.util.spec_from_file_location(
        "run_retest_matchtrader_dec7",
        REPO_ROOT / "scripts" / "run_retest_matchtrader_dec7.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bars(n, start_ms, step_ms=60000):
    return [{
        "timestamp": start_ms + i * step_ms,
        "open": 1.0 + i * 0.001, "high": 1.01 + i * 0.001,
        "low": 0.99 + i * 0.001, "close": 1.0 + i * 0.001,
        "tickCount": 10 + i,
    } for i in range(n)]


def _fake_transport(all_bars, limit=750):
    """Mimic GET /v1/candles: bars with ts <= to, newest `limit`, ascending."""
    seen_to = []

    def transport(to_ms):
        seen_to.append(to_ms)
        eligible = [b for b in all_bars
                    if to_ms is None or b["timestamp"] <= to_ms]
        return eligible[-limit:]

    transport.seen_to = seen_to
    return transport


def test_fetch_pagination_chains_without_gaps_or_duplicates():
    mod = _load_retest_script()
    start = 1796085540000
    all_bars = _bars(2000, start)
    transport = _fake_transport(all_bars, limit=750)
    out = mod.fetch_asset("EURUSD", start, transport, pace_s=0)
    assert [b["timestamp"] for b in out["bars"]] == [
        b["timestamp"] for b in all_bars]
    assert len({b["timestamp"] for b in out["bars"]}) == 2000
    assert out["pages"] == 3
    assert out["rate_limits"] == 0
    # The 1ms step: each next `to` is exactly 1ms below the previous
    # page's oldest bar, so the inclusive `to` never repeats a bar.
    assert transport.seen_to[0] is None
    assert transport.seen_to[1] == all_bars[1250]["timestamp"] - 1
    assert transport.seen_to[2] == all_bars[500]["timestamp"] - 1


def test_fetch_stops_on_empty_page():
    mod = _load_retest_script()
    all_bars = _bars(100, 1796085540000)
    out = mod.fetch_asset("EURUSD", 1796085540000 - 600000,
                          _fake_transport(all_bars, limit=750), pace_s=0)
    assert len(out["bars"]) == 100
    assert out["pages"] == 1


def test_fetch_short_window_is_recorded_not_filled():
    mod = _load_retest_script()
    all_bars = _bars(100, 1796085540000)
    out = mod.fetch_asset("EURUSD", 1796085540000 - 86400000,
                          _fake_transport(all_bars, limit=750), pace_s=0)
    # Only 100 bars exist before the window start: the fetch returns
    # what exists and never invents the rest (the MIN_BARS refusal
    # lives in cmd_fetch, not here).
    assert len(out["bars"]) == 100
    assert out["first_ts"] == all_bars[0]["timestamp"]
    assert out["last_ts"] == all_bars[-1]["timestamp"]


def test_fetch_forming_bar_kept():
    mod = _load_retest_script()
    all_bars = _bars(10, 1796085540000)
    out = mod.fetch_asset("EURUSD", 1796085540000,
                          _fake_transport(all_bars, limit=750), pace_s=0)
    assert out["bars"][-1]["timestamp"] == all_bars[-1]["timestamp"]


def test_fetch_rate_limit_resumes_once_then_raises(monkeypatch):
    mod = _load_retest_script()
    monkeypatch.setattr(mod, "RATE_LIMIT_WAIT_S", 0)
    all_bars = _bars(10, 1796085540000)
    calls = {"n": 0}

    def flaky(to_ms):
        calls["n"] += 1
        if calls["n"] == 1:
            raise mod.RateLimited("429")
        return _fake_transport(all_bars, limit=750)(to_ms)

    out = mod.fetch_asset("EURUSD", 1796085540000, flaky, pace_s=0)
    assert len(out["bars"]) == 10
    assert out["rate_limits"] == 1

    def always_limited(to_ms):
        raise mod.RateLimited("429")

    with pytest.raises(mod.RateLimited):
        mod.fetch_asset("EURUSD", 1796085540000, always_limited, pace_s=0)


def test_write_csv_mapping_loads_via_load_csv(tmp_path):
    mod = _load_retest_script()
    spec = importlib.util.spec_from_file_location(
        "strategy_lab_run", REPO_ROOT / "scripts" / "strategy_lab_run.py")
    lab = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lab)
    bars = _bars(5, 1796085540000)
    csv_path = mod.write_csv("eurusd", bars, tmp_path / "eurusd_m1.csv")
    candles = lab.load_csv(csv_path, "EURUSD", "M1")
    assert len(candles) == 5
    assert candles[0].time == 1796085540000 / 1000.0
    assert candles[0].tick_volume == 10.0  # tickCount carried, not dropped
    assert candles[0].volume == 0.0  # no traded volume on these bars
    assert candles[-1].close == pytest.approx(1.004)


def test_lab_command_has_generation_guard_and_cost():
    mod = _load_retest_script()
    cmd = mod.lab_command("venv_py", "lab.py", "eurusd",
                          "x.csv", "out", cost_r=0.0)
    assert "--generation-guard" in cmd
    assert "--source" in cmd and "csv" in cmd
    assert "--cost-r" not in cmd
    assert "--venue" not in cmd  # no venue flag on main; the run is
    # MT5-flavoured by default (design §4.1)
    cmd = mod.lab_command("venv_py", "lab.py", "eurusd",
                          "x.csv", "out", cost_r=0.0125)
    assert "--cost-r" in cmd
    assert cmd[cmd.index("--cost-r") + 1] == "0.0125"


def test_median_sl_dist(tmp_path):
    mod = _load_retest_script()
    path = tmp_path / "observations_eurusd.jsonl"
    rows = [{"sl_dist": 0.0004}, {"sl_dist": 0.0006}, {"sl_dist": 0.0005},
            {"sl_dist": 0}, {"sl_dist": -1}, {"other": 1}]
    path.write_text("\n".join(json.dumps(r) for r in rows),
                    encoding="utf-8")
    assert mod.median_sl_dist(path) == pytest.approx(0.0005)
    assert mod.median_sl_dist(tmp_path / "missing.jsonl") is None
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert mod.median_sl_dist(empty) is None


def test_build_asset_results_requires_all_seven_gates():
    mod = _load_retest_script()
    report = {"strategy_id": "eurusd:ob_mitigation:v1", "samples": 30,
              "gates": {"sample_size": True, "positive_ev": True}}
    with pytest.raises(RuntimeError, match="gates missing keys"):
        mod.build_asset_results("EURUSD", [report], {}, "out", 5900)


def test_build_asset_results_variant_hash_match(tmp_path):
    mod = _load_retest_script()
    out_dir = tmp_path / "out-eurusd"
    out_dir.mkdir()
    (out_dir / "registry.json").write_text(json.dumps([
        {"strategy_id": "eurusd:ob_mitigation:v1", "variant_hash": "abc"},
        {"strategy_id": "eurusd:ob_mitigation:v2", "variant_hash": "zzz"},
    ]), encoding="utf-8")
    canonical = {"eurusd:ob_mitigation:v1": "abc",
                 "eurusd:ob_mitigation:v2": "yyy",
                 "eurusd:ob_mitigation:v3": "qqq"}
    gates = {k: True for k in mod.GATE_KEYS}
    reports = [
        {"strategy_id": "eurusd:ob_mitigation:v1", "samples": 30,
         "win_rate": 0.5, "expected_value": 0.2, "profit_factor": 1.5,
         "max_drawdown": 1.0, "oos_ev": 0.1, "walkforward_wins": 3,
         "walkforward_folds": 4, "monte_carlo_survival": 0.8,
         "gates": gates, "passed": True},
        {"strategy_id": "eurusd:ob_mitigation:v2", "samples": 30,
         "win_rate": 0.5, "expected_value": 0.2, "profit_factor": 1.5,
         "max_drawdown": 1.0, "oos_ev": 0.1, "walkforward_wins": 3,
         "walkforward_folds": 4, "monte_carlo_survival": 0.8,
         "gates": gates, "passed": True},
        {"strategy_id": "eurusd:ob_mitigation:v3", "samples": 30,
         "win_rate": 0.5, "expected_value": 0.2, "profit_factor": 1.5,
         "max_drawdown": 1.0, "oos_ev": 0.1, "walkforward_wins": 3,
         "walkforward_folds": 4, "monte_carlo_survival": 0.8,
         "gates": gates, "passed": True},
        {"strategy_id": "eurusd:ob_mitigation:v9", "samples": 30,
         "win_rate": 0.5, "expected_value": 0.2, "profit_factor": 1.5,
         "max_drawdown": 1.0, "oos_ev": 0.1, "walkforward_wins": 3,
         "walkforward_folds": 4, "monte_carlo_survival": 0.8,
         "gates": gates, "passed": True},
    ]
    rows = mod.build_asset_results("EURUSD", reports, canonical,
                                   str(out_dir), 5900)
    assert rows["eurusd:ob_mitigation:v1"]["variant_hash_match"] is True
    assert rows["eurusd:ob_mitigation:v2"]["variant_hash_match"] is False
    assert rows["eurusd:ob_mitigation:v3"]["variant_hash_match"] is None
    assert rows["eurusd:ob_mitigation:v9"]["variant_hash_match"] is None
    assert rows["eurusd:ob_mitigation:v1"]["walkforward"] == "3/4"
    assert rows["eurusd:ob_mitigation:v1"]["core_ok"] is True


def test_cleared_file_empty_valid_and_missing_is_empty(tmp_path):
    mod = _load_retest_script()
    assert mod.validate_cleared(mod.empty_cleared()) == []
    assert mod.load_cleared(tmp_path / "nope.json")["cleared"] == []
    bad = {"account": "999", "venue": "match-trader", "cleared": []}
    problems = mod.validate_cleared(bad)
    assert any("account" in p for p in problems)
    bad_entry = mod.empty_cleared()
    bad_entry["cleared"] = [{"strategy_id": "x", "status": "pending"}]
    problems = mod.validate_cleared(bad_entry)
    assert any("missing" in p for p in problems)
    assert any("status" in p for p in problems)
    good = mod.empty_cleared()
    good["cleared"] = [{
        "strategy_id": "usdcad:ict_liquidity_sweep_reversal:v7",
        "asset": "USDCAD", "family": "ict_liquidity_sweep_reversal",
        "venue": "match-trader", "status": "active",
        "cleared_at": "2026-12-07T00:00:00Z",
        "cleared_by": "governance (user decision)",
        "evidence": {"verdict_file": "retest_matchtrader_dec7.json"},
    }]
    assert mod.validate_cleared(good) == []
