"""Unit tests for the CEX venue retest (OKX spot, btcusdt/ethusdt).

Covers the config (CEX/OKX only, no account, no terminal), the
universe derivation (lab-leg table ∩ OKX discovery), OKX paging,
bar verification, CSV writing, the spread snapshot, the 7-gate
verdicts, the sensitivity attach, the clearance recommendation
(including the deliberate CEX rule that the cross-venue leg never
demotes), the cleared-file validation, the lab invocation
(--venue cex + --generation-guard), the evidence render, and the
fail-closed paths (bad config, no manifest, no venue bars).

The real OKX venue is never constructed here: the fetch tests
drive a fake venue (a simple namespace with the methods the
script calls), and the lab/merge invocations are never executed.
"""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

# The module under test lives in scripts/, next to the repo root; the
# contracts import resolves through the repo root on sys.path.
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

spec = importlib.util.spec_from_file_location(
    "run_retest_cex_dec9",
    SCRIPTS_DIR / "run_retest_cex_dec9.py")
retest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retest)


def _bar(ts, open_=90000.0, high=90100.0, low=89900.0, close=90050.0,
         volume=1.5, tick_volume=0.0):
    return SimpleNamespace(time=float(ts), open=open_, high=high,
                           low=low, close=close, volume=volume,
                           tick_volume=tick_volume)


def _bars(start_ts, count, step=60):
    return [_bar(start_ts + i * step,
                 open_=90000.0 + i, close=90050.0 + i)
            for i in range(count)]


class _FakeVenue:
    """A fake OKX venue with the methods the script calls.

    fetch_history_candles simulates OKX's `after` cursor: it
    returns the newest `count` bars strictly older than before_ms
    (or the newest overall when before_ms is None), newest first --
    exactly what the real endpoint returns per page.
    """

    def __init__(self, instruments, bars_by_inst, ticker=None):
        self._instruments = list(instruments)
        self._bars = {k: list(v) for k, v in bars_by_inst.items()}
        self._ticker = ticker or {"ok": True, "bid": 90000.0,
                                  "ask": 90001.0}
        self.history_calls = []

    def fetch_instruments(self):
        return [{"instId": i, "baseCcy": i.split("-")[0],
                 "quoteCcy": "USDT", "minSz": "0.001",
                 "tickSz": "0.1", "lotSz": "0.001"}
                for i in self._instruments]

    def fetch_history_candles(self, inst_id, timeframe, count,
                              before_ms=None):
        self.history_calls.append((inst_id, before_ms))
        bars = self._bars.get(inst_id, [])
        if before_ms is not None:
            bars = [b for b in bars if b.time * 1000 < before_ms]
        page = bars[-count:] if count else []
        return list(reversed(page))

    def fetch_ticker(self, inst_id):
        return dict(self._ticker)


def _config(tmp_path, **overrides):
    cfg = {"venue": "cex", "broker": "okx", "exchange": "okx",
           "window_start": "2026-12-01 00:00",
           "run_name": "retest_cex_dec9"}
    cfg.update(overrides)
    path = tmp_path / "cex_retest_config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def _registry(tmp_path, entries):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _report(sid="btcusdt:ict_liquidity_sweep_reversal:v1", passed=True,
            ev=0.489, pf=2.392, oos_ev=0.3, wf_wins=3, wf_folds=4,
            survival=0.9, dd=1.5, samples=44, win_rate=0.55,
            gates=None):
    if gates is None:
        gates = {k: True for k in retest.GATE_KEYS}
    return {"strategy_id": sid, "samples": samples, "win_rate": win_rate,
            "expected_value": ev, "profit_factor": pf,
            "max_drawdown": dd, "oos_ev": oos_ev,
            "walkforward_wins": wf_wins, "walkforward_folds": wf_folds,
            "monte_carlo_survival": survival, "gates": gates,
            "passed": passed}


def _row(sid="btcusdt:ict_liquidity_sweep_reversal:v1", passed=True,
         ev=0.489, pf=2.392, sens_ev=0.06, sens_pf=1.2,
         sens_core=True, cross_leg="not_tested"):
    return {"strategy_id": sid, "passed": passed,
            "expected_value": ev, "profit_factor": pf,
            "sensitivity": {"cost_r": 0.001, "core_ok": sens_core,
                            "expected_value": sens_ev,
                            "profit_factor": sens_pf},
            "cross_leg": cross_leg}


# ---------------------------------------------------------------------------
# Config: CEX/OKX only, no account, no terminal, no credential
# ---------------------------------------------------------------------------

def test_config_ships_cex_okx_with_no_account_fields(tmp_path):
    shipped = SCRIPTS_DIR / "cex_retest_config.json"
    cfg = retest.load_config(shipped)
    assert cfg["venue"] == "cex"
    assert cfg["broker"] == "okx"
    assert cfg["exchange"] == "okx"
    assert cfg["run_name"] == "retest_cex_dec9"
    assert cfg["window_start"] == "2026-12-01 00:00"
    assert "account" not in cfg
    assert "terminal_path" not in cfg
    assert "login" not in cfg


def test_config_missing_file_refuses(tmp_path):
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(tmp_path / "nope.json")
    assert excinfo.value.code == "config_missing"


def test_config_wrong_venue_refuses(tmp_path):
    path = _config(tmp_path, venue="mt5")
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(path)
    assert excinfo.value.code == "config_not_cex"


def test_config_wrong_broker_refuses(tmp_path):
    path = _config(tmp_path, broker="binance")
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(path)
    assert excinfo.value.code == "config_not_okx"


def test_config_wrong_exchange_refuses(tmp_path):
    path = _config(tmp_path, exchange="bybit")
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(path)
    assert excinfo.value.code == "config_not_okx"


def test_config_bad_window_refuses(tmp_path):
    path = _config(tmp_path, window_start="Dec 1")
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(path)
    assert excinfo.value.code == "config_malformed"


# ---------------------------------------------------------------------------
# Universe: lab-leg table ∩ OKX discovery (registry is not a gate)
# ---------------------------------------------------------------------------

def test_derive_universe_is_table_intersect_discovered(tmp_path):
    reg = _registry(tmp_path, [])
    venue = _FakeVenue(["BTC-USDT", "ETH-USDT", "SOL-USDT", "XRP-USDT"],
                       {})
    info = retest.derive_universe(venue, reg)
    assert info["universe"] == ["btcusdt", "ethusdt"]
    assert info["lab_leg_assets"] == ["btcusdt", "ethusdt"]
    assert info["discovered_instruments"] == 4
    assert info["offered_not_in_lab_leg"] == 2
    assert info["not_offered"] == []


def test_derive_universe_asset_not_listed_is_not_offered(tmp_path):
    reg = _registry(tmp_path, [])
    venue = _FakeVenue(["BTC-USDT"], {})
    info = retest.derive_universe(venue, reg)
    assert info["universe"] == ["btcusdt"]
    assert info["not_offered"] == ["ethusdt"]


def test_derive_universe_empty_discovery_refuses(tmp_path):
    reg = _registry(tmp_path, [])
    venue = _FakeVenue([], {})
    with pytest.raises(retest.FetchError) as excinfo:
        retest.derive_universe(venue, reg)
    assert "discovery_failed" in str(excinfo.value)


def test_derive_universe_registry_without_cex_still_derives(tmp_path):
    # The live registry holds no CEX entries yet (cycle 2 generates
    # them); the universe must still derive, with the note recorded.
    reg = _registry(tmp_path, [
        {"strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
         "asset": "audusd", "variant_hash": "abc"},
        {"strategy_id": "eurusd:ob_mitigation:v3",
         "asset": "eurusd", "variant_hash": "def"},
    ])
    venue = _FakeVenue(["BTC-USDT", "ETH-USDT"], {})
    info = retest.derive_universe(venue, reg)
    assert info["universe"] == ["btcusdt", "ethusdt"]
    assert info["registry_cex_entries"] == []
    assert "cycle 2" in info["registry_note"]


def test_derive_universe_registry_unreadable_degrades(tmp_path):
    venue = _FakeVenue(["BTC-USDT", "ETH-USDT"], {})
    info = retest.derive_universe(venue, tmp_path / "missing.json")
    assert info["universe"] == ["btcusdt", "ethusdt"]
    assert info["registry_cex_entries"] == []


# ---------------------------------------------------------------------------
# OKX fetch: backward paging, window trim, dedup, fail-closed
# ---------------------------------------------------------------------------

def test_fetch_pages_backward_to_window_start(tmp_path):
    from datetime import datetime, timezone
    # 700 M1 bars ending 2026-12-09 10:30 UTC; window starts Dec 1.
    start = int(datetime(2026, 12, 8, 22, 50,
                         tzinfo=timezone.utc).timestamp())
    bars = _bars(start, 700)
    venue = _FakeVenue(["BTC-USDT"], {"BTC-USDT": bars})
    from_s = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    to_s = datetime(2026, 12, 9, 10, 30, tzinfo=timezone.utc)
    out = retest.fetch_asset_okx(venue, "BTC-USDT", from_s, to_s,
                                 page_size=300, pacing_s=0.0)
    assert len(out["bars"]) == 700
    assert out["pages"] == 3
    assert out["first_ts"] == start
    assert out["bars"][0].time == float(start)
    assert [b.time for b in out["bars"]] == sorted(
        b.time for b in out["bars"])


def test_fetch_trims_bars_before_window_start(tmp_path):
    from datetime import datetime, timezone
    # Bars start Nov 30; the window starts Dec 1: the Nov 30 bars go.
    start = int(datetime(2026, 11, 30, 0, 0,
                         tzinfo=timezone.utc).timestamp())
    bars = _bars(start, 3000)
    venue = _FakeVenue(["BTC-USDT"], {"BTC-USDT": bars})
    from_s = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    to_s = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)
    out = retest.fetch_asset_okx(venue, "BTC-USDT", from_s, to_s,
                                 page_size=300, pacing_s=0.0)
    assert out["first_ts"] == int(from_s.timestamp())
    assert all(b.time >= from_s.timestamp() for b in out["bars"])
    # Dec 1 00:00 -> Dec 2 00:00 inclusive is 1,441 minute stamps.
    assert len(out["bars"]) == 1441


def test_fetch_dedups_boundary_overlap(tmp_path):
    from datetime import datetime, timezone
    # Pages overlap by construction (the fake returns newest-first
    # slices; the script's cursor excludes the boundary bar, but a
    # venue that repeats it must not duplicate the timestamp).
    start = int(datetime(2026, 12, 8, 0, 0,
                         tzinfo=timezone.utc).timestamp())
    bars = _bars(start, 650)
    venue = _FakeVenue(["BTC-USDT"], {"BTC-USDT": bars})
    from_s = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    to_s = datetime(2026, 12, 9, 10, 30, tzinfo=timezone.utc)
    out = retest.fetch_asset_okx(venue, "BTC-USDT", from_s, to_s,
                                 page_size=300, pacing_s=0.0)
    times = [b.time for b in out["bars"]]
    assert len(times) == len(set(times)) == 650


def test_fetch_empty_venue_returns_no_bars(tmp_path):
    from datetime import datetime, timezone
    venue = _FakeVenue(["BTC-USDT"], {"BTC-USDT": []})
    from_s = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    to_s = datetime(2026, 12, 9, 10, 30, tzinfo=timezone.utc)
    out = retest.fetch_asset_okx(venue, "BTC-USDT", from_s, to_s,
                                 page_size=300, pacing_s=0.0)
    assert out["bars"] == []
    assert out["first_ts"] is None


def test_fetch_paging_cap_refuses(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    # A venue that always returns a full page of recent bars never
    # converges: the cap must refuse, not loop forever.
    start = int(datetime(2026, 12, 9, 0, 0,
                         tzinfo=timezone.utc).timestamp())

    class _StuckVenue(_FakeVenue):
        def fetch_history_candles(self, inst_id, timeframe, count,
                                  before_ms=None):
            return list(reversed(_bars(start, 300)))

    venue = _StuckVenue(["BTC-USDT"], {})
    monkeypatch.setattr(retest, "OKX_MAX_PAGES", 3)
    from_s = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    to_s = datetime(2026, 12, 9, 10, 30, tzinfo=timezone.utc)
    with pytest.raises(retest.FetchError) as excinfo:
        retest.fetch_asset_okx(venue, "BTC-USDT", from_s, to_s,
                               page_size=300, pacing_s=0.0)
    assert "did not converge" in str(excinfo.value)


def test_verify_bars_accepts_clean_list():
    bars = [{"time": 1000}, {"time": 1060}, {"time": 1120}]
    assert retest.verify_bars(bars, 900, 2000, 1200) == []


def test_verify_bars_flags_non_increasing_and_future():
    bars = [{"time": 1000}, {"time": 1000}, {"time": 5000}]
    problems = retest.verify_bars(bars, 900, 2000, 1200)
    assert any("non-increasing" in p for p in problems)
    assert any("future" in p for p in problems)


# ---------------------------------------------------------------------------
# CSV (true UTC, no offset) and spread snapshot (public ticker)
# ---------------------------------------------------------------------------

def test_write_csv_uses_true_utc_no_offset(tmp_path):
    bars = _bars(1796083200, 3)  # 2026-12-01 00:00 UTC
    path = retest.write_csv("btcusdt", bars, tmp_path / "btcusdt_m1.csv")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "timestamp,open,high,low,close,volume,tick_volume"
    assert lines[1].split(",")[0] == "1796083200"
    assert lines[3].split(",")[0] == "1796083320"


def test_spread_snapshot_from_ticker():
    venue = _FakeVenue(["BTC-USDT"], {},
                       ticker={"ok": True, "bid": 90000.0,
                               "ask": 90001.5})
    snap = retest.spread_snapshot(venue, "BTC-USDT")
    assert snap["spread"] == 1.5
    assert snap["bid"] == 90000.0
    assert snap["ask"] == 90001.5
    assert snap["mid"] == 90000.75


def test_spread_snapshot_crossed_book_returns_none():
    venue = _FakeVenue(["BTC-USDT"], {},
                       ticker={"ok": True, "bid": 90002.0,
                               "ask": 90001.0})
    snap = retest.spread_snapshot(venue, "BTC-USDT")
    assert snap["spread"] is None
    assert "crossed" in snap["error"]


def test_spread_snapshot_failed_ticker_returns_none():
    venue = _FakeVenue(["BTC-USDT"], {},
                       ticker={"ok": False, "error": "boom"})
    snap = retest.spread_snapshot(venue, "BTC-USDT")
    assert snap["spread"] is None
    assert snap["error"] == "boom"


# ---------------------------------------------------------------------------
# Lab invocation: --venue cex + --generation-guard, always
# ---------------------------------------------------------------------------

def test_lab_command_carries_venue_cex_and_generation_guard(tmp_path):
    cmd = retest.lab_command("py", "lab.py", "btcusdt",
                             "btcusdt_m1.csv", "out-btcusdt")
    assert "--venue" in cmd and cmd[cmd.index("--venue") + 1] == "cex"
    assert "--generation-guard" in cmd
    assert "--source" in cmd and cmd[cmd.index("--source") + 1] == "csv"
    assert "--assets" in cmd and cmd[cmd.index("--assets") + 1] == "btcusdt"
    assert "--cost-r" not in cmd


def test_lab_command_adds_cost_r_only_when_positive(tmp_path):
    cmd = retest.lab_command("py", "lab.py", "ethusdt", "eth_m1.csv",
                             "out-ethusdt", cost_r=0.0015)
    assert "--cost-r" in cmd
    assert cmd[cmd.index("--cost-r") + 1] == "0.0015"
    cmd0 = retest.lab_command("py", "lab.py", "ethusdt", "eth_m1.csv",
                              "out-ethusdt", cost_r=0.0)
    assert "--cost-r" not in cmd0

# ---------------------------------------------------------------------------
# Median SL distance / OOS trade count (same rules as the other legs)
# ---------------------------------------------------------------------------

def test_median_sl_dist_uses_only_positive_distances(tmp_path):
    obs = tmp_path / "obs.jsonl"
    obs.write_text(
        "\n".join([
            json.dumps({"sl_dist": 500.0}),
            json.dumps({"sl_dist": 0}),
            json.dumps({"sl_dist": 700.0}),
            json.dumps({}),
            json.dumps({"sl_dist": 600.0}),
        ]), encoding="utf-8")
    assert retest.median_sl_dist(obs) == 600.0


def test_median_sl_dist_missing_file_returns_none(tmp_path):
    assert retest.median_sl_dist(tmp_path / "missing.jsonl") is None


def test_oos_trade_count_verified_against_oos_ev(tmp_path):
    # oos_ev is the MEAN of the OOS rows (0.5 + -0.2) / 2 = 0.15, not
    # their sum; the legacy True/"r" shape still reads via fallback.
    obs = tmp_path / "obs.jsonl"
    obs.write_text(
        "\n".join([
            json.dumps({"strategy_id": "s1", "oos_split": True, "r": 0.5}),
            json.dumps({"strategy_id": "s1", "oos_split": True, "r": -0.2}),
            json.dumps({"strategy_id": "s1", "oos_split": False, "r": 1.0}),
            json.dumps({"strategy_id": "s2", "oos_split": True, "r": 9.9}),
        ]), encoding="utf-8")
    assert retest.oos_trade_count(obs, "s1", 0.15) == 2
    assert retest.oos_trade_count(obs, "s1", 0.3) is None
    assert retest.oos_trade_count(obs, "s1", 0.9) is None
    # The s2 row must not leak into s1's count or mean.
    assert retest.oos_trade_count(obs, "s2", 9.9) == 1


# ---------------------------------------------------------------------------
# Verdicts: seven gates, hash match degrades to null on CEX
# ---------------------------------------------------------------------------

def test_build_asset_results_requires_all_seven_gates(tmp_path):
    rep = _report()
    rep["gates"] = {"sample_size": True}
    with pytest.raises(RuntimeError, match="gates missing keys"):
        retest.build_asset_results("BTCUSDT", [rep], {}, tmp_path, 12000)


def test_build_asset_results_marks_core_ok_and_passed(tmp_path):
    rows = retest.build_asset_results(
        "BTCUSDT", [_report()], {}, tmp_path, 12000)
    row = rows["btcusdt:ict_liquidity_sweep_reversal:v1"]
    assert row["passed"] is True
    assert row["core_ok"] is True
    assert row["bars"] == 12000
    assert "OKX venue bars" in row["reason"]
    assert row["cross_leg"] == "not_tested"


def test_build_asset_results_hash_match_null_without_registry_entry(tmp_path):
    # No CEX entries in the live registry yet: match is null, never
    # a false mismatch.
    rows = retest.build_asset_results(
        "BTCUSDT", [_report()], {}, tmp_path, 12000)
    row = rows["btcusdt:ict_liquidity_sweep_reversal:v1"]
    assert row["variant_hash_match"] is None


def test_build_asset_results_hash_match(tmp_path):
    canonical = {"btcusdt:ict_liquidity_sweep_reversal:v1": "hash1"}
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "registry.json").write_text(json.dumps([
        {"strategy_id": "btcusdt:ict_liquidity_sweep_reversal:v1",
         "variant_hash": "hash1"}]), encoding="utf-8")
    rows = retest.build_asset_results(
        "BTCUSDT", [_report()], canonical, out_dir, 12000)
    assert rows["btcusdt:ict_liquidity_sweep_reversal:v1"][
        "variant_hash_match"] is True


def test_attach_sensitivity_marks_missing_strategies(tmp_path):
    rows = retest.build_asset_results(
        "BTCUSDT", [_report()], {}, tmp_path, 12000)
    retest.attach_sensitivity(rows, [], 0.001)
    sens = rows["btcusdt:ict_liquidity_sweep_reversal:v1"]["sensitivity"]
    assert sens["missing"] is True
    assert sens["core_ok"] is False


def test_attach_sensitivity_keeps_primary_passed_untouched(tmp_path):
    rows = retest.build_asset_results(
        "BTCUSDT", [_report()], {}, tmp_path, 12000)
    retest.attach_sensitivity(rows, [_report(ev=0.06, pf=1.2)], 0.001)
    row = rows["btcusdt:ict_liquidity_sweep_reversal:v1"]
    assert row["passed"] is True
    assert row["sensitivity"]["expected_value"] == 0.06
    assert row["sensitivity"]["core_ok"] is True


# ---------------------------------------------------------------------------
# Recommendation: the CEX rule -- the cross-venue leg never demotes
# ---------------------------------------------------------------------------

def test_recommend_clear_needs_sens_ev_at_least_005():
    rec, _ = retest.recommend(_row(sens_ev=0.05))
    assert rec == "clear"
    rec, _ = retest.recommend(_row(sens_ev=0.0499))
    assert rec == "clear_with_conditions"


def test_recommend_thin_margin_is_conditioned_not_cleared():
    rec, reason = retest.recommend(_row(sens_ev=0.0345))
    assert rec == "clear_with_conditions"
    assert "thin" in reason


def test_recommend_cross_leg_fail_does_not_demote():
    # Deliberate CEX difference from the Wednesday rule: the MT5
    # BTCUSD leg is a different venue, so its failure is advisory
    # context only -- a clear on OKX bars stays a clear.
    rec, _ = retest.recommend(_row(sens_ev=0.06, cross_leg="fail"))
    assert rec == "clear"
    rec, _ = retest.recommend(
        _row(sens_ev=0.0345, cross_leg="fail"))
    assert rec == "clear_with_conditions"


def test_recommend_rejects_failed_gates_and_failed_sensitivity():
    rec, _ = retest.recommend(_row(passed=False))
    assert rec == "reject"
    rec, _ = retest.recommend(_row(sens_core=False))
    assert rec == "reject"
    rec, reason = retest.recommend(_row(sens_ev=None))
    assert rec == "reject"
    assert "missing" in reason


def test_load_cross_leg_maps_family_version(tmp_path):
    path = tmp_path / "mt5.json"
    path.write_text(json.dumps({"results": {
        "btcusd:ict_liquidity_sweep_reversal:v1": {"passed": True},
        "btcusd:ob_mitigation:v2": {"passed": False},
        "audusd:ict_liquidity_sweep_reversal:v1": {"passed": True},
    }}), encoding="utf-8")
    leg = retest.load_cross_leg(path)
    assert leg["ict_liquidity_sweep_reversal:v1"] == "pass"
    assert leg["ob_mitigation:v2"] == "fail"


def test_load_cross_leg_missing_file_is_empty(tmp_path):
    assert retest.load_cross_leg(tmp_path / "missing.json") == {}


# ---------------------------------------------------------------------------
# Cleared file: CEX draft shape (exchange okx, server null)
# ---------------------------------------------------------------------------

def test_empty_cleared_is_a_draft_with_null_account():
    doc = retest.empty_cleared()
    assert doc["draft"] is True
    assert doc["account"] is None
    assert doc["cleared"] == []
    assert doc["venue"] == "cex"
    assert doc["broker"] == "okx"
    assert doc["exchange"] == "okx"
    assert doc["server"] is None
    assert retest.validate_cleared(doc) == []


def test_validate_cleared_accepts_adopted_shape():
    doc = {"account": "okx-demo", "venue": "cex", "broker": "okx",
           "exchange": "okx", "server": None, "draft": False,
           "updated_at": "2026-12-09T10:00:00Z",
           "cleared": [{
               "strategy_id": "btcusdt:ict_liquidity_sweep_reversal:v1",
               "asset": "btcusdt",
               "family": "ict_liquidity_sweep_reversal",
               "venue": "cex", "broker": "okx", "exchange": "okx",
               "status": "active", "cleared_at": "2026-12-09T10:00:00Z",
               "cleared_by": "governance", "evidence": {}}]}
    assert retest.validate_cleared(doc) == []


def test_validate_cleared_rejects_wrong_venue():
    doc = retest.empty_cleared()
    doc["draft"] = False
    doc["account"] = "okx-demo"
    doc["venue"] = "mt5"
    problems = retest.validate_cleared(doc)
    assert any("venue" in p for p in problems)


def test_load_cleared_missing_file_returns_empty_draft(tmp_path):
    doc = retest.load_cleared(tmp_path / "missing.json")
    assert doc["draft"] is True and doc["cleared"] == []


# ---------------------------------------------------------------------------
# Evidence render: CEX consequence, tables, advisory section
# ---------------------------------------------------------------------------

def _merged(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    out_dir = run_dir / "out-btcusdt"
    out_dir.mkdir()
    (out_dir / "observations_btcusdt.jsonl").write_text(
        "\n".join(json.dumps(
            {"strategy_id": "btcusdt:ict_liquidity_sweep_reversal:v1",
             "oos_split": "oos", "r_multiple": 0.1})
                  for _ in range(8))
        + "\n"
        + "\n".join(json.dumps(
            {"strategy_id": "btcusdt:ict_liquidity_sweep_reversal:v1",
             "oos_split": "is", "r_multiple": 5.0})
                    for _ in range(5)), encoding="utf-8")
    row = _row()
    row.update({"asset": "BTCUSDT", "trades": 44, "win_rate": 0.55,
                "oos_ev": 0.1, "walkforward": "4/4",
                "monte_carlo_survival": 0.9, "max_drawdown": 1.5,
                "gates": {k: True for k in retest.GATE_KEYS},
                "passed": True, "core_ok": True,
                "recommendation": "clear",
                "recommendation_reason": "sensitivity EV >= +0.05R",
                "cross_leg": "fail"})
    row2 = _row(sid="ethusdt:ob_mitigation:v3", passed=False, ev=-0.1,
                pf=0.9, sens_ev=-0.2, sens_pf=0.8, sens_core=False)
    row2.update({"asset": "ETHUSDT", "trades": 30, "win_rate": 0.4,
                 "oos_ev": -0.3, "walkforward": "1/4",
                 "monte_carlo_survival": 0.2, "max_drawdown": 8.0,
                 "gates": {k: False for k in retest.GATE_KEYS},
                 "passed": False, "core_ok": False,
                 "recommendation": "reject",
                 "recommendation_reason": "fails one or more gates",
                 "cross_leg": "not_tested"})
    merged = {
        "run": "retest_cex_dec9", "at": "2026-12-09T10:00:00Z",
        "source": "OKX public history-candles (no keys, read-only)",
        "venue": "cex", "broker": "okx", "exchange": "okx",
        "scope": "cex-spot", "validation_run": "run_1796077996",
        "validation_run_end_utc": "2026-12-01 00:39",
        "results": {row["strategy_id"]: row,
                    row2["strategy_id"]: row2},
        "windows": {
            "BTCUSDT": {"fetched": 12000,
                        "fetched_range_utc": "2026-12-01 00:00 -> "
                                             "2026-12-09 10:30",
                        "rehearsal_span_days": 8.44,
                        "stamp_offset_seconds": 0,
                        "merge_decision": "accepted",
                        "overlap_fraction": 0.003,
                        "strategies_reported": 1},
            "ETHUSDT": {"fetched": 12000,
                        "fetched_range_utc": "2026-12-01 00:00 -> "
                                             "2026-12-09 10:30",
                        "rehearsal_span_days": 8.44,
                        "stamp_offset_seconds": 0,
                        "merge_decision": "accepted",
                        "overlap_fraction": 0.003,
                        "strategies_reported": 1},
        },
        "errors": {},
        "strategies_reported": 2, "passed": 1,
    }
    return merged, run_dir


def test_render_evidence_carries_gates_sensitivity_and_recommendation(tmp_path):
    merged, run_dir = _merged(tmp_path)
    doc = retest.render_evidence(merged, {}, run_dir)
    assert "# Clearance evidence — CEX venue retest" in doc
    assert "may RECOMMEND entry" in doc
    assert "no live consent on CEX" in doc
    assert "btcusdt:ict_liquidity_sweep_reversal:v1" in doc
    assert "ethusdt:ob_mitigation:v3" in doc
    assert "**Clear: 1**" in doc
    assert "**Clear with conditions: 0**" in doc
    assert "**Reject: 1**" in doc
    assert "Taker fees are NOT in this cost" in doc
    assert "Cross-venue advisory" in doc
    assert "never governs" in doc.lower() or "NEVER demote" in doc
    assert "| btcusdt:ict_liquidity_sweep_reversal:v1 |" in doc
    # The verified OOS count (8 "oos" lines × 0.1R = oos_ev 0.1 mean);
    # the 5 "is" lines (r_multiple 5.0) are excluded, never counted.
    assert "| btcusdt:ict_liquidity_sweep_reversal:v1 | 8 | 0.1000 |" in doc
    # Render fixes: tables carry headers, overlap reads as a percentage.
    assert "| Strategy | EV | PF | Sens EV | Sens PF | cost_r | Outcome |" in doc
    assert "| Strategy | Failed gates | EV | OOS EV | WF | Survival |" in doc
    assert "accepted (overlap 0.3%)" in doc
    # The sha256 is taken from the merged file in the run dir.
    import hashlib as _hashlib
    payload = json.dumps(merged, sort_keys=True).encode("utf-8")
    (run_dir / "retest_cex_dec9_merged.json").write_bytes(payload)
    doc = retest.render_evidence(merged, {}, run_dir)
    assert _hashlib.sha256(payload).hexdigest() in doc


def test_render_evidence_no_clears_says_none(tmp_path):
    merged, run_dir = _merged(tmp_path)
    for row in merged["results"].values():
        row["recommendation"] = "reject"
        row["passed"] = False
    doc = retest.render_evidence(merged, {}, run_dir)
    assert "**Clear: 0** — none" in doc
    assert "_No strategy is recommended for clearance._" in doc


def test_oos_trade_count_uses_real_schema_and_mean(tmp_path):
    # Real observations: oos_split is "oos"/"is", R is r_multiple,
    # and oos_ev is the MEAN of the OOS rows, not their sum.
    obs = tmp_path / "obs.jsonl"
    obs.write_text("\n".join([
        json.dumps({"strategy_id": "s1", "oos_split": "oos", "r_multiple": 0.2}),
        json.dumps({"strategy_id": "s1", "oos_split": "oos", "r_multiple": 0.4}),
        json.dumps({"strategy_id": "s1", "oos_split": "is", "r_multiple": 9.9}),
        json.dumps({"strategy_id": "s1", "oos_split": "out_of_sample", "r_multiple": 0.3}),
        json.dumps({"strategy_id": "s2", "oos_split": "oos", "r_multiple": 9.9}),
    ]), encoding="utf-8")
    assert retest.oos_trade_count(obs, "s1", 0.3) == 3


def test_oos_trade_count_mean_mismatch_is_not_documented(tmp_path):
    obs = tmp_path / "obs.jsonl"
    obs.write_text("\n".join([
        json.dumps({"strategy_id": "s1", "oos_split": "oos", "r_multiple": 0.2}),
        json.dumps({"strategy_id": "s1", "oos_split": "oos", "r_multiple": 0.4}),
    ]), encoding="utf-8")
    # Mean is 0.3; a verdict claiming 0.8 does not verify -- None,
    # never a guessed count.
    assert retest.oos_trade_count(obs, "s1", 0.8) is None
    assert retest.oos_trade_count(tmp_path / "missing.jsonl", "s1", 0.3) is None
    assert retest.oos_trade_count(obs, "s1", None) is None


# ---------------------------------------------------------------------------
# CLI fail-closed paths
# ---------------------------------------------------------------------------

def test_fetch_refuses_with_bad_config(tmp_path, capsys):
    cfg = _config(tmp_path, venue="mt5")
    run_dir = tmp_path / "run"
    args = retest.build_parser().parse_args(
        ["--config", str(cfg), "fetch", "--run-dir", str(run_dir)])
    assert retest.cmd_fetch(args) == retest.EXIT_REFUSED
    assert "config_not_cex" in capsys.readouterr().out


def test_evaluate_refuses_without_a_manifest(tmp_path, capsys):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    args = retest.build_parser().parse_args(
        ["evaluate", "--run-dir", str(run_dir)])
    assert retest.cmd_evaluate(args) == retest.EXIT_REFUSED
    assert "no_manifest" in capsys.readouterr().out


def test_merge_refuses_without_a_manifest(tmp_path, capsys):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    args = retest.build_parser().parse_args(
        ["merge", "--run-dir", str(run_dir)])
    assert retest.cmd_merge(args) == retest.EXIT_REFUSED
    assert "no_manifest" in capsys.readouterr().out


def test_report_refuses_without_verdicts(tmp_path, capsys):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    args = retest.build_parser().parse_args(
        ["report", "--run-dir", str(run_dir), "--verdicts",
         str(tmp_path / "missing.json"), "--output",
         str(tmp_path / "out.md")])
    assert retest.cmd_report(args) == retest.EXIT_REFUSED
    assert "no_verdicts" in capsys.readouterr().out


def test_fetch_dry_run_discovers_without_bars(monkeypatch, tmp_path):
    cfg = _config(tmp_path)
    reg = _registry(tmp_path, [])
    venue = _FakeVenue(["BTC-USDT", "ETH-USDT"], {})
    monkeypatch.setattr(retest, "_load_okx_venue", lambda: venue)
    run_dir = tmp_path / "run"
    args = retest.build_parser().parse_args(
        ["--config", str(cfg), "--canonical-registry", str(reg),
         "fetch", "--run-dir", str(run_dir), "--dry-run"])
    assert retest.cmd_fetch(args) == retest.EXIT_OK
    assert not (run_dir / "fetch_manifest.json").exists()
    assert not list(run_dir.glob("*_m1.csv"))
