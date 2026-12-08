"""Unit tests for the Wednesday venue retest.

Covers the config + universe derivation, the stamp offset, bar
verification, CSV writing, median SL distance, the 7-gate verdicts,
the sensitivity attach, the clearance recommendation, the cleared-file
validation, the lab invocation, the evidence render, and the
fail-closed paths (no login, no terminal, no manifest, no venue bars).

The real MetaTrader5 module is never imported here: the fetch tests
drive a fake mt5 module (a simple namespace with the methods the
script calls), and the lab/merge invocations are never executed.
"""

import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

# The module under test lives in scripts/, next to the repo root; the
# pairs provider import resolves through the repo root on sys.path.
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

spec = importlib.util.spec_from_file_location(
    "run_retest_wednesday_dec9",
    SCRIPTS_DIR / "run_retest_wednesday_dec9.py")
retest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retest)


def _bar(ts, open_=1.0, high=1.1, low=0.9, close=1.05, volume=0.0,
         tick_volume=10):
    return {"time": ts, "open": open_, "high": high, "low": low,
            "close": close, "real_volume": volume,
            "tick_volume": tick_volume}


def _fake_mt5(symbols=None, rates=None, account=None, init=True):
    """A fake mt5 module with the methods the script calls."""
    fake = SimpleNamespace(
        TIMEFRAME_M1=1,
        _symbols=symbols or {},
        _rates=rates or {},
        _account=account,
        _init=init,
        _selected=set(),
        _last_error=(0, "ok"),
        initialize_calls=[],
        shutdown_calls=0,
    )

    def initialize(path=None):
        fake.initialize_calls.append(path)
        return fake._init

    def last_error():
        return fake._last_error

    def account_info():
        return fake._account

    def symbols_get():
        return [SimpleNamespace(name=n) for n in fake._symbols]

    def symbol_info(name):
        return fake._symbols.get(name)

    def symbol_select(name, enable):
        fake._selected.add(name)
        return name in fake._symbols

    def symbol_info_tick(name):
        info = fake._symbols.get(name)
        if info is None:
            return None
        return SimpleNamespace(bid=info.bid, ask=info.ask)

    def copy_rates_from_pos(symbol, timeframe, start, count):
        # MT5 semantics: position 0 is the LATEST bar, so the call
        # returns the last `count` bars, newest last.
        rates = fake._rates.get(symbol, [])
        return rates[-count:] if count else []

    def copy_rates_range(symbol, timeframe, from_dt, to_dt):
        return fake._rates.get(symbol, [])

    def shutdown():
        fake.shutdown_calls += 1
        return True

    fake.initialize = initialize
    fake.last_error = last_error
    fake.account_info = account_info
    fake.symbols_get = symbols_get
    fake.symbol_info = symbol_info
    fake.symbol_select = symbol_select
    fake.symbol_info_tick = symbol_info_tick
    fake.copy_rates_from_pos = copy_rates_from_pos
    fake.copy_rates_range = copy_rates_range
    fake.shutdown = shutdown
    return fake


def _config(tmp_path, login="1234567", server="FTTrading-Server",
            broker="ForTraders", terminal="C:/projac/TraderAIG/"
            "mt5-wed1234567/terminal64.exe", scope="forex",
            active="1234567"):
    cfg = {
        "active_account": active,
        "accounts": {
            login: {"broker": broker, "server": server,
                    "terminal_path": terminal, "venue": "mt5",
                    "login": login}
        },
        "broker": broker,
        "server": server,
        "venue": "mt5",
        "scope": scope,
        "window_start": "2026-12-01 00:00",
        "run_name": "retest_wednesday_dec9",
        "run_dir": None,
    }
    path = tmp_path / "wednesday_retest_config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def _registry(tmp_path, entries):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _report(sid="audusd:ict_liquidity_sweep_reversal:v1", passed=True,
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


# ---------------------------------------------------------------------------
# Config: dynamic account, refuses before touching any terminal
# ---------------------------------------------------------------------------

def test_config_ships_with_no_account(tmp_path):
    path = tmp_path / "wednesday_retest_config.json"
    path.write_text('{"active_account": null, "accounts": {}}',
                    encoding="utf-8")
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(path)
    assert excinfo.value.code == "no_login_configured"


def test_config_missing_file_refuses(tmp_path):
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(tmp_path / "nope.json")
    assert excinfo.value.code == "config_missing"


def test_config_active_account_without_entry_refuses(tmp_path):
    path = _config(tmp_path, active="9999999")
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(path)
    assert excinfo.value.code == "account_not_configured"


def test_config_missing_terminal_path_refuses(tmp_path):
    path = _config(tmp_path, terminal="")
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(path)
    assert excinfo.value.code == "terminal_path_missing"


def test_config_unknown_scope_refuses(tmp_path):
    path = _config(tmp_path, scope="commodities")
    with pytest.raises(retest.ConfigError) as excinfo:
        retest.load_config(path)
    assert excinfo.value.code == "scope_unknown"


def test_config_resolves_dynamic_account(tmp_path):
    cfg = retest.load_config(_config(tmp_path))
    assert cfg["login"] == "1234567"
    assert cfg["server"] == "FTTrading-Server"
    assert cfg["broker"] == "ForTraders"
    assert cfg["venue"] == "mt5"
    assert cfg["terminal_path"].endswith("terminal64.exe")
    assert cfg["scope"] == "forex"


def test_default_config_path_is_the_repo_config():
    assert retest.default_config_path().name == \
        "wednesday_retest_config.json"
    assert retest.default_config_path().parent.name == "scripts"


# ---------------------------------------------------------------------------
# Universe derivation: registry ∩ offered ∩ scope class, never hardcoded
# ---------------------------------------------------------------------------

def test_load_registry_assets_reads_strategy_ids(tmp_path):
    path = _registry(tmp_path, [
        {"strategy_id": "audusd:ict_liquidity_sweep_reversal:v1"},
        {"strategy_id": "nzdusd:ict_liquidity_sweep_reversal:v0"},
        {"strategy_id": "usdcad:ict_liquidity_sweep_reversal:v7"},
        {"strategy_id": "btcusd:ict_liquidity_sweep_reversal:v1"},
    ])
    assert retest.load_registry_assets(path) == {
        "audusd", "nzdusd", "usdcad", "btcusd"}


def test_load_registry_assets_unreadable_refuses(tmp_path):
    with pytest.raises(retest.RegistryError):
        retest.load_registry_assets(tmp_path / "missing.json")


def test_scope_symbols_uses_the_pairs_provider(tmp_path):
    pairs = retest.scope_symbols("forex", REPO_ROOT / "operations"
                                 / "pairs.yaml")
    assert "AUDUSD" in pairs and "NZDUSD" in pairs
    assert "BTCUSD" not in pairs
    assert "XAUUSD" not in pairs


def test_scope_all_means_no_class_filter():
    assert retest.scope_symbols("all") == set()


def test_derive_universe_is_registry_intersect_offered_intersect_scope(
        tmp_path):
    mt5 = _fake_mt5(symbols={
        "AUDUSD": SimpleNamespace(name="AUDUSD", bid=0.65, ask=0.6501),
        "NZDUSD": SimpleNamespace(name="NZDUSD", bid=0.59, ask=0.5901),
        "BTCUSD": SimpleNamespace(name="BTCUSD", bid=47000, ask=47001),
        "EURUSD": SimpleNamespace(name="EURUSD", bid=1.08, ask=1.0801),
    })
    registry = {"audusd", "nzdusd", "usdcad", "btcusd"}
    info = retest.derive_universe(mt5, registry, "forex",
                                  REPO_ROOT / "operations" / "pairs.yaml")
    assert info["universe"] == ["audusd", "nzdusd"]
    assert info["excluded_by_scope"] == ["BTCUSD"]
    assert info["registry_not_offered"] == ["USDCAD"]
    assert info["offered_not_in_registry"] == ["EURUSD"]
    assert info["scope"] == "forex"


def test_derive_universe_scope_all_reincludes_crypto(tmp_path):
    mt5 = _fake_mt5(symbols={
        "BTCUSD": SimpleNamespace(name="BTCUSD", bid=47000, ask=47001),
        "XAUUSD": SimpleNamespace(name="XAUUSD", bid=3769, ask=3769.5),
    })
    info = retest.derive_universe(mt5, {"btcusd", "xauusd"}, "all")
    assert info["universe"] == ["btcusd", "xauusd"]
    assert info["excluded_by_scope"] == []


def test_derive_universe_empty_when_terminal_offers_nothing_in_scope():
    mt5 = _fake_mt5(symbols={})
    info = retest.derive_universe(mt5, {"audusd"}, "forex",
                                  REPO_ROOT / "operations" / "pairs.yaml")
    assert info["universe"] == []
    assert info["registry_not_offered"] == ["AUDUSD"]


# ---------------------------------------------------------------------------
# Terminal attach: path-only, login-checked
# ---------------------------------------------------------------------------

def test_connect_refuses_missing_terminal_file(tmp_path):
    cfg = retest.load_config(_config(tmp_path, terminal=str(
        tmp_path / "missing" / "terminal64.exe")))
    mt5 = _fake_mt5()
    with pytest.raises(retest.FetchError) as excinfo:
        retest.connect(mt5, cfg)
    assert "terminal_not_found" in str(excinfo.value)


def test_connect_refuses_failed_initialize(tmp_path):
    terminal = tmp_path / "terminal64.exe"
    terminal.write_bytes(b"fake")
    cfg = retest.load_config(_config(tmp_path, terminal=str(terminal)))
    mt5 = _fake_mt5(init=False)
    with pytest.raises(retest.FetchError) as excinfo:
        retest.connect(mt5, cfg)
    assert "terminal_not_attached" in str(excinfo.value)


def test_connect_refuses_wrong_account(tmp_path):
    terminal = tmp_path / "terminal64.exe"
    terminal.write_bytes(b"fake")
    cfg = retest.load_config(_config(tmp_path, terminal=str(terminal)))
    mt5 = _fake_mt5(account=SimpleNamespace(login="9999999",
                                            server="FTTrading-Server"))
    with pytest.raises(retest.FetchError) as excinfo:
        retest.connect(mt5, cfg)
    assert "wrong_account" in str(excinfo.value)


def test_connect_accepts_correct_account_and_normalises_server_space(
        tmp_path):
    terminal = tmp_path / "terminal64.exe"
    terminal.write_bytes(b"fake")
    cfg = retest.load_config(_config(tmp_path, terminal=str(terminal)))
    mt5 = _fake_mt5(account=SimpleNamespace(login="1234567",
                                            server="FTTrading- Server"))
    info = retest.connect(mt5, cfg)
    assert info.login == "1234567"
    assert mt5.initialize_calls == [str(terminal)]


# ---------------------------------------------------------------------------
# Stamp offset, bar verification, CSV writing
# ---------------------------------------------------------------------------

def test_stamp_offset_measured_not_assumed():
    # Last bar stamped at 12:00 server time; UTC is 11:00 -> offset +3600.
    last_bar = 1796080800  # 2026-12-01 12:00:00 UTC
    now_utc = 1796077200.0  # 2026-12-01 11:00:00 UTC
    assert retest.measure_stamp_offset(last_bar, now_utc) == 3600


def test_stamp_offset_utc2_is_7200():
    last_bar = 1796084400  # 2026-12-01 13:00:00 UTC
    now_utc = 1796077200.0  # 2026-12-01 11:00:00 UTC
    assert retest.measure_stamp_offset(last_bar, now_utc) == 7200


def test_verify_bars_accepts_clean_list():
    base = 1796073600
    bars = [_bar(base + 60 * i) for i in range(5)]
    assert retest.verify_bars(bars, base, base + 600, base + 600) == []


def test_verify_bars_flags_non_increasing_and_future():
    base = 1796073600
    bars = [_bar(base), _bar(base), _bar(base + 100000)]
    problems = retest.verify_bars(bars, base, base + 600, base + 600)
    assert any("non-increasing" in p for p in problems)
    assert any("future" in p for p in problems)


def test_write_csv_maps_server_stamps_to_utc(tmp_path):
    csv_path = tmp_path / "audusd_m1.csv"
    bars = [_bar(1796080800, volume=0.0, tick_volume=7),
            _bar(1796080860, volume=0.0, tick_volume=9)]
    retest.write_csv("audusd", bars, csv_path, offset_s=3600)
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "timestamp,open,high,low,close,volume,tick_volume"
    assert lines[1].split(",")[0] == "1796077200"
    assert lines[1].split(",")[5] == "0.0"
    assert lines[2].split(",")[6] == "9.0"


# ---------------------------------------------------------------------------
# Median SL distance, OOS count verification
# ---------------------------------------------------------------------------

def test_median_sl_dist_uses_only_positive_distances(tmp_path):
    obs = tmp_path / "observations_audusd.jsonl"
    obs.write_text("\n".join([
        json.dumps({"sl_dist": 0.0015}),
        json.dumps({"sl_dist": 0.0025}),
        json.dumps({"sl_dist": 0}),
        json.dumps({"sl_dist": None}),
        json.dumps({"no_sl": 1}),
    ]), encoding="utf-8")
    assert retest.median_sl_dist(obs) == pytest.approx(0.002)


def test_median_sl_dist_missing_file_returns_none(tmp_path):
    assert retest.median_sl_dist(tmp_path / "nope.jsonl") is None


def test_oos_trade_count_verified_against_oos_ev(tmp_path):
    obs = tmp_path / "observations_audusd.jsonl"
    obs.write_text("\n".join([
        json.dumps({"oos_split": True, "r": 0.5}),
        json.dumps({"oos_split": True, "r": -0.2}),
        json.dumps({"oos_split": False, "r": 1.0}),
    ]), encoding="utf-8")
    assert retest.oos_trade_count(obs, 0.3) == 2
    assert retest.oos_trade_count(obs, 0.4) is None
    assert retest.oos_trade_count(obs, None) is None


# ---------------------------------------------------------------------------
# Verdicts: the seven gates, hash match, sensitivity, recommendation
# ---------------------------------------------------------------------------

def test_build_asset_results_requires_all_seven_gates(tmp_path):
    rep = _report()
    del rep["gates"]["survivability"]
    with pytest.raises(RuntimeError, match="gates missing keys"):
        retest.build_asset_results("audusd", [rep], {}, tmp_path, 3000)


def test_build_asset_results_marks_core_ok_and_passed(tmp_path):
    rows = retest.build_asset_results(
        "audusd", [_report(), _report(
            sid="usdcad:ict_liquidity_sweep_reversal:v7", passed=False,
            ev=-0.12, oos_ev=-0.1198, wf_wins=2, survival=0.58,
            gates={k: (k not in ("positive_ev", "oos_pass",
                                 "walkforward", "survivability"))
                   for k in retest.GATE_KEYS})],
        {}, tmp_path, 3000)
    aud = rows["audusd:ict_liquidity_sweep_reversal:v1"]
    assert aud["passed"] is True and aud["core_ok"] is True
    assert aud["walkforward"] == "3/4"
    assert aud["variant_hash_match"] is None
    usd = rows["usdcad:ict_liquidity_sweep_reversal:v7"]
    assert usd["passed"] is False and usd["core_ok"] is False


def test_build_asset_results_hash_match(tmp_path):
    out_dir = tmp_path / "out-audusd"
    out_dir.mkdir()
    (out_dir / "registry.json").write_text(json.dumps([
        {"strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
         "variant_hash": "abc"}]), encoding="utf-8")
    canonical = {"audusd:ict_liquidity_sweep_reversal:v1": "abc"}
    rows = retest.build_asset_results("audusd", [_report()], canonical,
                                      out_dir, 3000)
    assert rows["audusd:ict_liquidity_sweep_reversal:v1"][
        "variant_hash_match"] is True
    rows2 = retest.build_asset_results(
        "audusd", [_report()], {"audusd:ict_liquidity_sweep_reversal:v1":
                                "different"}, out_dir, 3000)
    assert rows2["audusd:ict_liquidity_sweep_reversal:v1"][
        "variant_hash_match"] is False


def test_attach_sensitivity_marks_missing_strategies(tmp_path):
    rows = retest.build_asset_results("audusd", [_report()], {}, tmp_path,
                                      3000)
    retest.attach_sensitivity(rows, [], cost_r=0.01)
    sens = rows["audusd:ict_liquidity_sweep_reversal:v1"]["sensitivity"]
    assert sens["missing"] is True and sens["core_ok"] is False


def test_attach_sensitivity_keeps_primary_passed_untouched(tmp_path):
    rows = retest.build_asset_results("audusd", [_report()], {}, tmp_path,
                                      3000)
    retest.attach_sensitivity(
        rows, [_report(ev=0.0345, pf=1.2)], cost_r=0.01)
    row = rows["audusd:ict_liquidity_sweep_reversal:v1"]
    assert row["passed"] is True
    assert row["sensitivity"]["core_ok"] is True
    assert row["sensitivity"]["expected_value"] == pytest.approx(0.0345)
    assert row["sensitivity"]["cost_r"] == 0.01


def _row_for_recommendation(passed=True, sens_ev=0.1, sens_core=True,
                            mt5_leg="not_tested"):
    return {"passed": passed,
            "sensitivity": {"core_ok": sens_core,
                            "expected_value": sens_ev,
                            "profit_factor": 1.5},
            "mt5_leg": mt5_leg}


def test_recommend_clear_needs_sens_ev_at_least_005():
    rec, _ = retest.recommend(_row_for_recommendation(sens_ev=0.05))
    assert rec == "clear"
    rec, _ = retest.recommend(_row_for_recommendation(sens_ev=0.0499))
    assert rec == "clear_with_conditions"


def test_recommend_thin_margin_is_conditioned_not_cleared():
    rec, reason = retest.recommend(_row_for_recommendation(sens_ev=0.0345))
    assert rec == "clear_with_conditions"
    assert "thin" in reason


def test_recommend_opposing_mt5_leg_is_conditioned():
    rec, _ = retest.recommend(_row_for_recommendation(sens_ev=0.5,
                                                      mt5_leg="fail"))
    assert rec == "clear_with_conditions"


def test_recommend_rejects_failed_gates_and_failed_sensitivity():
    rec, _ = retest.recommend(_row_for_recommendation(passed=False))
    assert rec == "reject"
    rec, _ = retest.recommend(_row_for_recommendation(sens_core=False))
    assert rec == "reject"
    rec, _ = retest.recommend(_row_for_recommendation(sens_ev=None))
    assert rec == "reject"


def test_load_mt5_leg_maps_pass_fail(tmp_path):
    path = tmp_path / "mt5.json"
    path.write_text(json.dumps({"results": {
        "audusd:ict_liquidity_sweep_reversal:v1": {"passed": True},
        "usdcad:ict_liquidity_sweep_reversal:v7": {"passed": False},
    }}), encoding="utf-8")
    leg = retest.load_mt5_leg(path)
    assert leg["audusd:ict_liquidity_sweep_reversal:v1"] == "pass"
    assert leg["usdcad:ict_liquidity_sweep_reversal:v7"] == "fail"


def test_load_mt5_leg_missing_file_is_not_tested(tmp_path):
    assert retest.load_mt5_leg(tmp_path / "nope.json") == {}


# ---------------------------------------------------------------------------
# Cleared file: draft is empty; adoption must name the account
# ---------------------------------------------------------------------------

def test_empty_cleared_is_a_draft_with_null_account():
    data = retest.empty_cleared(None, "mt5", "ForTraders",
                                "FTTrading-Server")
    assert data["draft"] is True
    assert data["account"] is None
    assert data["cleared"] == []
    assert retest.validate_cleared(data, "1234567", "mt5", "ForTraders",
                                   "FTTrading-Server") == []


def test_validate_cleared_accepts_a_named_account():
    data = {"account": "1234567", "venue": "mt5", "broker": "ForTraders",
            "server": "FTTrading-Server", "draft": False,
            "cleared": [{
                "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
                "asset": "audusd", "family": "ict_liquidity_sweep_reversal",
                "venue": "mt5", "broker": "ForTraders",
                "server": "FTTrading-Server", "status": "active",
                "cleared_at": "2026-12-09T14:00:00Z",
                "cleared_by": "user",
                "evidence": "retest_wednesday_dec9.json"}]}
    assert retest.validate_cleared(data, "1234567", "mt5", "ForTraders",
                                   "FTTrading-Server") == []


def test_validate_cleared_rejects_wrong_account_and_venue():
    data = retest.empty_cleared("9999999", "mt5", "ForTraders",
                                "FTTrading-Server")
    data["draft"] = False
    problems = retest.validate_cleared(data, "1234567", "mt5",
                                       "ForTraders", "FTTrading-Server")
    assert any("account" in p for p in problems)
    data["account"] = "1234567"
    data["venue"] = "match-trader"
    problems = retest.validate_cleared(data, "1234567", "mt5",
                                       "ForTraders", "FTTrading-Server")
    assert any("venue" in p for p in problems)


def test_load_cleared_missing_file_returns_empty_draft(tmp_path):
    data = retest.load_cleared(tmp_path / "cleared_strategies.json",
                               None, "mt5", "ForTraders",
                               "FTTrading-Server")
    assert data["draft"] is True and data["cleared"] == []


# ---------------------------------------------------------------------------
# Lab invocation: generation guard is mandatory; cost_r only when set
# ---------------------------------------------------------------------------

def test_lab_command_always_carries_the_generation_guard():
    cmd = retest.lab_command("python.exe", "strategy_lab_run.py", "audusd",
                             "audusd_m1.csv", "out-audusd")
    assert "--generation-guard" in cmd
    assert "--source" in cmd and "csv" in cmd
    assert "--cost-r" not in cmd


def test_lab_command_adds_cost_r_only_when_positive():
    cmd = retest.lab_command("python.exe", "strategy_lab_run.py", "audusd",
                             "audusd_m1.csv", "out-audusd", cost_r=0.0125)
    assert cmd[-2:] == ["--cost-r", "0.0125"]


# ---------------------------------------------------------------------------
# Evidence render: same shape as the FundedNext clearance-evidence.md
# ---------------------------------------------------------------------------

def test_render_evidence_carries_gates_sensitivity_and_recommendation(
        tmp_path):
    merged = {
        "run": "retest_wednesday_dec9",
        "at": "2026-12-09T12:00:00Z",
        "source": "Wednesday venue bars",
        "venue": "mt5", "broker": "ForTraders",
        "server": "FTTrading-Server", "account": "1234567",
        "terminal": "C:/projac/TraderAIG/mt5-wed1234567/terminal64.exe",
        "scope": "forex",
        "validation_run": "run_1796077996",
        "validation_run_end_utc": "2026-12-01 00:39",
        "strategies_reported": 2,
        "passed": 1,
        "results": {
            "audusd:ict_liquidity_sweep_reversal:v1": {
                "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
                "asset": "audusd", "trades": 44, "expected_value": 0.489,
                "profit_factor": 2.392, "oos_ev": 0.3,
                "walkforward": "3/4", "monte_carlo_survival": 0.9,
                "max_drawdown": 1.5, "passed": True,
                "gates": {k: True for k in retest.GATE_KEYS},
                "sensitivity": {"cost_r": 0.01, "core_ok": True,
                                "expected_value": 0.0345,
                                "profit_factor": 1.2},
                "recommendation": "clear_with_conditions",
                "recommendation_reason": "thin sensitivity margin",
            },
            "usdcad:ict_liquidity_sweep_reversal:v7": {
                "strategy_id": "usdcad:ict_liquidity_sweep_reversal:v7",
                "asset": "usdcad", "trades": 30, "expected_value": -0.12,
                "profit_factor": 0.8, "oos_ev": -0.1198,
                "walkforward": "2/4", "monte_carlo_survival": 0.58,
                "max_drawdown": 2.0, "passed": False,
                "gates": {k: False for k in retest.GATE_KEYS},
                "sensitivity": {"cost_r": 0.01, "core_ok": False,
                                "expected_value": -0.2,
                                "profit_factor": 0.7},
                "recommendation": "reject",
                "recommendation_reason": "fails one or more gates",
            },
        },
        "windows": {
            "AUDUSD": {"fetched": 3000,
                       "fetched_range_utc": "2026-12-01 00:00 -> "
                                            "2026-12-08 11:00",
                       "rehearsal_span_days": 7.46,
                       "stamp_offset_seconds": 3600,
                       "merge_decision": "accepted",
                       "overlap_fraction": 0.004,
                       "strategies_reported": 1},
        },
        "errors": {},
    }
    doc = retest.render_evidence(merged, {}, tmp_path)
    assert "Wednesday Clash" in doc
    assert "FTTrading-Server" in doc
    assert "AUTO execution" in doc
    assert "clear_with_conditions" in doc
    assert "audusd:ict_liquidity_sweep_reversal:v1" in doc
    assert "usdcad:ict_liquidity_sweep_reversal:v7" in doc
    assert "Strategies reported: 2" in doc
    assert "Passed all seven gates: 1" in doc


# ---------------------------------------------------------------------------
# Fail-closed: the CLI refuses cleanly with a named reason and exit 2/3,
# and never touches a terminal or the cloud when it refuses.
# ---------------------------------------------------------------------------

def _args(**kwargs):
    defaults = {"config": "nope.json", "run_dir": None,
                "canonical_registry": "registry.json",
                "pairs_file": None, "venv_py": "python.exe",
                "command": "fetch", "assets": None, "dry_run": False,
                "output": None, "mt5_leg": "mt5.json",
                "verdicts": "verdicts.json"}
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_fetch_refuses_with_no_login_configured(tmp_path, capsys):
    cfg_path = tmp_path / "wednesday_retest_config.json"
    cfg_path.write_text('{"active_account": null, "accounts": {}}',
                        encoding="utf-8")
    code = retest.cmd_fetch(_args(config=str(cfg_path),
                                  run_dir=str(tmp_path / "run")))
    assert code == 2
    assert "no_login_configured" in capsys.readouterr().out


def test_fetch_refuses_when_terminal_file_is_missing(monkeypatch, tmp_path,
                                                     capsys):
    cfg_path = _config(tmp_path, terminal=str(
        tmp_path / "missing" / "terminal64.exe"))
    # The fake is injected: on this Linux VM the real MetaTrader5
    # module does not exist, and the refusal under test happens in
    # connect(), after the import.
    monkeypatch.setattr(retest, "_load_mt5", lambda: _fake_mt5())
    code = retest.cmd_fetch(_args(
        config=str(cfg_path), run_dir=str(tmp_path / "run"),
        canonical_registry=str(tmp_path / "registry.json")))
    assert code == 2
    assert "terminal_not_found" in capsys.readouterr().out


def test_evaluate_refuses_without_a_manifest(tmp_path, capsys):
    code = retest.cmd_evaluate(_args(run_dir=str(tmp_path / "run")))
    assert code == 2
    assert "no_manifest" in capsys.readouterr().out


def test_merge_refuses_without_a_manifest(tmp_path, capsys):
    code = retest.cmd_merge(_args(run_dir=str(tmp_path / "run")))
    assert code == 2
    assert "no_manifest" in capsys.readouterr().out


def test_report_refuses_without_verdicts(tmp_path, capsys):
    code = retest.cmd_report(_args(
        run_dir=str(tmp_path / "run"),
        verdicts=str(tmp_path / "verdicts.json"),
        output=str(tmp_path / "clearance-evidence.md")))
    assert code == 2
    assert "no_verdicts" in capsys.readouterr().out


def test_fetch_connected_refuses_empty_universe(monkeypatch, tmp_path,
                                               capsys):
    terminal = tmp_path / "terminal64.exe"
    terminal.write_bytes(b"fake")
    cfg_path = _config(tmp_path, terminal=str(terminal))
    registry = _registry(tmp_path, [
        {"strategy_id": "audusd:ict_liquidity_sweep_reversal:v1"}])
    mt5 = _fake_mt5(symbols={}, account=SimpleNamespace(
        login="1234567", server="FTTrading-Server",
        balance=100000.0, equity=100000.0))
    monkeypatch.setattr(retest, "_load_mt5", lambda: mt5)
    args = _args(config=str(cfg_path), run_dir=str(tmp_path / "run"),
                 canonical_registry=str(registry))
    code = retest.cmd_fetch(args)
    assert code == 3
    assert "no_venue_bars" in capsys.readouterr().out


def test_fetch_writes_manifest_with_universe_and_spread(monkeypatch,
                                                       tmp_path):
    terminal = tmp_path / "terminal64.exe"
    terminal.write_bytes(b"fake")
    cfg_path = _config(tmp_path, terminal=str(terminal))
    registry = _registry(tmp_path, [
        {"strategy_id": "audusd:ict_liquidity_sweep_reversal:v1"},
        {"strategy_id": "nzdusd:ict_liquidity_sweep_reversal:v0"},
    ])
    # 1300 bars: above FIRST_DAY_MIN_BARS (1200), so the cold-cache
    # first-day retry (3 x 60s) never triggers in this test. The bars
    # are server-stamped (UTC+1: last stamp is now + 3600s) and end at
    # the current minute, so the measured stamp offset is +3600 and
    # every bar falls inside the fetch window.
    now_minute = (int(time.time()) // 60) * 60
    last_server = now_minute + 3600
    bars = [_bar(last_server - 60 * (1299 - i)) for i in range(1300)]
    mt5 = _fake_mt5(
        symbols={
            "AUDUSD": SimpleNamespace(name="AUDUSD", bid=0.65,
                                      ask=0.6502, volume_min=0.01,
                                      trade_contract_size=100000),
            "NZDUSD": SimpleNamespace(name="NZDUSD", bid=0.59,
                                      ask=0.5902, volume_min=0.01,
                                      trade_contract_size=100000),
        },
        rates={"AUDUSD": bars, "NZDUSD": bars},
        account=SimpleNamespace(login="1234567",
                                server="FTTrading-Server",
                                balance=100000.0, equity=100000.0))
    monkeypatch.setattr(retest, "_load_mt5", lambda: mt5)
    run_dir = tmp_path / "run"
    args = _args(config=str(cfg_path), run_dir=str(run_dir),
                 canonical_registry=str(registry),
                 pairs_file=str(REPO_ROOT / "operations" / "pairs.yaml"))
    code = retest.cmd_fetch(args)
    assert code == 0
    manifest = json.loads(
        (run_dir / "fetch_manifest.json").read_text(encoding="utf-8"))
    assert manifest["universe"]["universe"] == ["audusd", "nzdusd"]
    assert manifest["assets"]["AUDUSD"]["fetched"] == 1300
    assert manifest["assets"]["AUDUSD"]["stamp_offset_seconds"] == 3600
    assert manifest["assets"]["AUDUSD"]["spread"] == pytest.approx(0.0002)
    assert (run_dir / "audusd_m1.csv").exists()
    assert (run_dir / "nzdusd_m1.csv").exists()
    assert mt5.shutdown_calls == 1


# ---------------------------------------------------------------------------
# CLI parsing: --run-dir works after the subcommand (the documented form)
# as well as before it.
# ---------------------------------------------------------------------------

def test_parser_accepts_run_dir_after_the_subcommand():
    args = retest.build_parser().parse_args(
        ["fetch", "--run-dir", "C:/Users/Administrator/retest-wednesday-dec9"])
    assert args.command == "fetch"
    assert args.run_dir == "C:/Users/Administrator/retest-wednesday-dec9"
    args = retest.build_parser().parse_args(
        ["evaluate", "--run-dir", "some/dir"])
    assert args.command == "evaluate"
    assert args.run_dir == "some/dir"
    args = retest.build_parser().parse_args(
        ["--run-dir", "some/dir", "merge"])
    assert args.command == "merge"
    assert args.run_dir == "some/dir"


def test_main_fetch_with_shipped_config_refuses_no_login(tmp_path, capsys):
    cfg_path = tmp_path / "wednesday_retest_config.json"
    cfg_path.write_text('{"active_account": null, "accounts": {}}',
                        encoding="utf-8")
    code = retest.main(["--config", str(cfg_path), "fetch",
                        "--run-dir", str(tmp_path / "run")])
    assert code == 2
    assert "no_login_configured" in capsys.readouterr().out
