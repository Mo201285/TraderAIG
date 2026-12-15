"""MT5 spread cost model tests (lab-live ICT alignment 2026-12-14).

MT5 generation is M15/H1 only with timeframe-tagged identity, every
trade is charged its own spread cost in R inside the replay, a
median stop below 5x the dated reference spread is rejected by
name, and a legacy (untagged M1-trigger) entry's stage is frozen:
promotion and clearance are blocked by name until a tagged
revalidation exists. The CEX leg must stay unchanged.
"""

import inspect
import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import Candle  # noqa: E402
from operations import lab_cycle_hook as hook  # noqa: E402
from research.strategy_lab.contracts import (  # noqa: E402
    ExitModel, ExitReason, OosSplit, PromotionStage, SpreadBucket,
    StrategyDefinition, StrategyFamily, TradeObservation, TriggerModel,
    ValidationReport, VolatilityBucket)
from research.strategy_lab.cost_model import (  # noqa: E402
    LEGACY_CLEARANCE_BLOCK_REASON, LEGACY_PROMOTION_BLOCK_REASON,
    LEGACY_TIMEFRAME, MIN_MEDIAN_STOP_SPREAD_MULTIPLE, MT5_TIMEFRAMES,
    REFERENCE_SPREADS, REFERENCE_SPREAD_MISSING_REASON,
    SPREAD_MEASURED_ON, STOP_TOO_NARROW_FOR_SPREAD_REASON,
    cost_history_line, reference_spread, spread_cost_tag,
    spread_geometry_gate, spread_r, timeframe_of_strategy_id)
from research.strategy_lab.features import FeatureRow  # noqa: E402
from research.strategy_lab.genome import generate_variants, matrix_variants  # noqa: E402
from research.strategy_lab.models import build_variant  # noqa: E402
from research.strategy_lab.registry import (  # noqa: E402
    StrategyRegistry, entry_from_dict)
from research.strategy_lab.runner import StrategyRunner  # noqa: E402
from research.strategy_lab.validation import ValidationLab  # noqa: E402
from scripts import strategy_lab_run as slr  # noqa: E402
from scripts.strategy_lab_run import run_all  # noqa: E402

LOOP_SYMBOLS = (
    "XAUUSD", "BTCUSD", "ETHUSD", "XRPUSD", "SOLUSD", "BNBUSD",
    "EURUSD", "GBPUSD", "USDJPY", "USDCAD", "AUDUSD", "NZDUSD",
    "USDCHF", "USDSEK", "EURGBP", "EURJPY", "GBPJPY", "AUDJPY",
    "CADJPY", "CHFJPY", "EURAUD", "GBPAUD")
INDEX_SYMBOLS = (
    "US30", "US100", "US500", "GER30", "UK100", "AUS200", "EU50",
    "FRA40")


# ------------------------------------------------------------ spread math

def test_reference_spread_table_dated_and_complete():
    assert SPREAD_MEASURED_ON == "2026-12-14"
    assert MT5_TIMEFRAMES == ("M15", "H1")
    for symbol in LOOP_SYMBOLS + INDEX_SYMBOLS:
        assert reference_spread(symbol) > 0, symbol
    # Live-measured 2026-12-14 on the December workers.
    assert reference_spread("NZDUSD") == 0.00003
    assert reference_spread("EURUSD") == 0.00001
    assert reference_spread("BTCUSD") == 12.9
    assert reference_spread("XAUUSD") == 0.42
    assert set(REFERENCE_SPREADS) == set(LOOP_SYMBOLS + INDEX_SYMBOLS)


def test_reference_spread_missing_fails_closed_by_name():
    # USDCNH: neither December terminal offers it (no quotes row
    # on :8100 or :8101, 2026-12-14) -- never costed as zero.
    with pytest.raises(ValueError, match=REFERENCE_SPREAD_MISSING_REASON):
        reference_spread("USDCNH")
    with pytest.raises(ValueError, match=REFERENCE_SPREAD_MISSING_REASON):
        spread_cost_tag("USDCNH", "M15")
    gate = spread_geometry_gate([_obs(0.001)], "USDCNH")
    assert gate["passed"] is False
    assert gate["reason"] == REFERENCE_SPREAD_MISSING_REASON


def test_spread_r_matches_design_equation():
    # NZDUSD legacy geometry: 0.9-pip median stop (0.00009) against
    # the 0.00003 reference spread costs a third of an R per trade.
    assert spread_r(0.00003, 0.00009) == pytest.approx(1 / 3)
    # At the 5x geometry floor the cost is exactly 0.20R.
    assert spread_r(0.00003, 0.00015) == pytest.approx(0.2)
    with pytest.raises(ValueError, match="positive sl_dist"):
        spread_r(0.00003, 0.0)
    with pytest.raises(ValueError, match="non-negative"):
        spread_r(-0.00003, 0.00015)


def _obs(sl_dist):
    return SimpleNamespace(sl_dist=sl_dist, entry_price=0.5375)


def test_spread_geometry_gate_rejects_below_5x_by_name():
    narrow = [_obs(0.00009), _obs(0.00010), _obs(0.00008)]
    gate = spread_geometry_gate(narrow, "NZDUSD")
    assert gate["passed"] is False
    assert gate["reason"] == STOP_TOO_NARROW_FOR_SPREAD_REASON
    assert gate["median_stop_spread_multiple"] == pytest.approx(3.0)
    assert gate["min_median_stop_spread_multiple"] == \
        MIN_MEDIAN_STOP_SPREAD_MULTIPLE == 5.0
    assert gate["reference_spread"] == 0.00003


def test_spread_geometry_gate_passes_at_and_above_5x_fails_closed_empty():
    wide = [_obs(0.00015), _obs(0.00030), _obs(0.00020)]
    gate = spread_geometry_gate(wide, "NZDUSD")
    assert gate["passed"] is True and gate["reason"] is None
    empty = spread_geometry_gate([], "NZDUSD")
    assert empty["passed"] is False
    assert empty["reason"] == STOP_TOO_NARROW_FOR_SPREAD_REASON
    assert empty["median_stop_dist"] is None


# ------------------------------------------------------------ identity

def test_mt5_timeframe_tagged_identity_and_fingerprint():
    m15 = generate_variants(StrategyFamily.OB_MITIGATION, "NZDUSD",
                            timeframe="M15")
    h1 = generate_variants(StrategyFamily.OB_MITIGATION, "NZDUSD",
                           timeframe="H1")
    assert all(v.definition.strategy_id.endswith(":m15") for v in m15)
    assert all(v.definition.strategy_id.endswith(":h1") for v in h1)
    assert all(v.definition.setup_tf == "M15"
               and v.definition.trigger_tf == "M15"
               and v.definition.htf_tf == "H1" for v in m15)
    assert all(v.definition.setup_tf == "H1"
               and v.definition.trigger_tf == "H1"
               and v.definition.htf_tf == "H4" for v in h1)
    # Same spec index, different frame: distinct id and fingerprint.
    assert m15[0].definition.strategy_id != h1[0].definition.strategy_id
    hashes = ({v.variant_hash for v in m15}
              | {v.variant_hash for v in h1})
    assert len(hashes) == len(m15) + len(h1)
    assert timeframe_of_strategy_id(m15[0].definition.strategy_id) == "M15"
    assert timeframe_of_strategy_id(
        "nzdusd:ob_mitigation:v0") is None
    with pytest.raises(ValueError, match="unsupported generation timeframe"):
        generate_variants(StrategyFamily.OB_MITIGATION, "NZDUSD",
                          timeframe="M1")
    via_matrix = matrix_variants(["ob_mitigation"], "NZDUSD",
                                 timeframe="H1")
    assert via_matrix[0].definition.strategy_id.endswith(":h1")


def test_m1_not_generated_by_default_mt5_path():
    # The default MT5 generation path is M15; M1 refuses by name.
    assert inspect.signature(slr.run_all).parameters[
        "timeframe"].default == "M15"
    assert inspect.signature(slr.run_asset).parameters[
        "timeframe"].default == "M15"
    with pytest.raises(ValueError, match="M15/H1 only"):
        run_all(source="synthetic", count=10, assets=["eurusd"],
                timeframe="M1")
    with pytest.raises(ValueError, match="M15/H1 only"):
        slr.run_asset("eurusd", [], None, None, timeframe="M1")


# ------------------------------------------------------------ runner

def _bar(t, o, h, l, c):
    return Candle(symbol="NZDUSD", timeframe="M15", time=t, open=o,
                  high=h, low=l, close=c, volume=10, tick_volume=10)


def _rising_candles(entry_at=2, base=0.5375, bars=12):
    out, price = [], base
    for i in range(bars):
        if i < entry_at:
            out.append(_bar(i * 900, price, price + 0.0002,
                            price - 0.0002, price))
        elif i == entry_at:
            out.append(_bar(i * 900, price - 0.0002, price + 0.0004,
                            price - 0.0002, price + 0.0003))
            price += 0.0003
        else:
            out.append(_bar(i * 900, out[-1].close,
                            out[-1].close + 0.0008,
                            out[-1].close - 0.0001,
                            out[-1].close + 0.0008))
            price = out[-1].close
    return out


def _row(candle, atr=0.00009, matrix_trade=True):
    return FeatureRow(
        time=candle.time, close=candle.close, atr=atr,
        volatility_bucket=VolatilityBucket.MEDIUM,
        spread_bucket=SpreadBucket.NORMAL, session="london", weekday=2,
        regime="sideways/normal", event_kind="sell_side_raid",
        event_direction="long", event_depth=0.3,
        pool_level=candle.close, buy_sell_above=[0.54], sell_below=[],
        buy_above=[0.54], displacement=True, fvg=True, fvg_side="bull",
        structure_break=True, compression=False,
        matrix_scores={"ob_mitigation": 90.0},
        matrix_best_family="ob_mitigation", matrix_best_score=90.0,
        matrix_trade=matrix_trade, trend="bullish", volatility="normal")


def _variant():
    return build_variant(StrategyDefinition(
        strategy_id="nzdusd:ob_mitigation:v0:m15",
        family=StrategyFamily.OB_MITIGATION, asset="NZDUSD",
        htf_tf="H1", setup_tf="M15", trigger_tf="M15",
        trigger_model=TriggerModel.ZONE_TOUCH,
        exit_model=ExitModel.FIXED_R,
        params={"min_rr": 2.0, "size_r": 1.0, "sl_atr": 1.0}))


def test_runner_charges_per_trade_spread_r_exactly():
    candles = _rising_candles()
    rows = [_row(c, matrix_trade=(i == 2)) for i, c in enumerate(candles)]
    clean = StrategyRunner(cost_r=0.0).run(candles, rows, _variant(), "a")
    net = StrategyRunner(spread=reference_spread("NZDUSD")).run(
        candles, rows, _variant(), "b")
    assert clean.trade_count == net.trade_count == 1
    o = net.observations[0]
    expected = spread_r(0.00003, o.sl_dist)
    assert o.spread_r == pytest.approx(expected, abs=1e-6)
    assert o.fee_r == 0.0
    assert o.r_multiple == pytest.approx(
        clean.observations[0].r_multiple - expected, abs=1e-4)
    # No spread model: byte-identical legacy behaviour.
    assert clean.observations[0].spread_r == 0.0


def _trade_obs(i, r_multiple, sl_dist=0.00009):
    return TradeObservation(
        experiment_id="e", strategy_id="nzdusd:ob_mitigation:v0:m15",
        family=StrategyFamily.OB_MITIGATION, variant_hash="h",
        asset="NZDUSD", htf_tf="H1", setup_tf="M15", trigger_tf="M15",
        session="london", weekday=2, regime="bullish/normal",
        volatility_bucket=VolatilityBucket.MEDIUM,
        spread_bucket=SpreadBucket.NORMAL, entry_type="matrix_pool",
        sl_model="lt", tp_model="zt", pattern_geometry="",
        macro_state="", mfe_r=1.0, mae_r=-0.5,
        exit_reason=ExitReason.TARGET if r_multiple > 0 else ExitReason.STOP,
        oos_split=(OosSplit.OUT_OF_SAMPLE if i >= 30
                   else OosSplit.IN_SAMPLE),
        walkforward_window=i % 2, pnl=r_multiple,
        r_multiple=r_multiple, entry_price=0.5375, sl_dist=sl_dist)


def test_nzdusd_narrow_stop_regression_fails_net_of_spread():
    # The Dec-14 NZDUSD artefact as a regression: a gross-passing
    # layout on a 0.9-pip median stop must fail once the reference
    # spread is charged per trade, and the geometry gate must
    # reject it by name before the validation gates.
    gross = [0.35 if i % 5 else -0.5 for i in range(40)]
    cost = spread_r(reference_spread("NZDUSD"), 0.00009)
    gross_obs = [_trade_obs(i, r) for i, r in enumerate(gross)]
    net_obs = [_trade_obs(i, round(r - cost, 4))
               for i, r in enumerate(gross)]
    lab = ValidationLab()
    gross_report = lab.evaluate(
        "nzdusd:ob_mitigation:v0:m15", "NZDUSD", gross_obs)
    net_report = lab.evaluate(
        "nzdusd:ob_mitigation:v0:m15", "NZDUSD", net_obs)
    assert gross_report.passed is True
    assert net_report.passed is False
    assert net_report.expected_value < gross_report.expected_value
    assert net_report.timeframe == "M15"
    gate = spread_geometry_gate(net_obs, "NZDUSD")
    assert gate["passed"] is False
    assert gate["reason"] == STOP_TOO_NARROW_FOR_SPREAD_REASON


# ------------------------------------------------------------ registry

def _passing(sid, timeframe="M15"):
    return ValidationReport(strategy_id=sid, asset="NZDUSD",
                            passed=True, timeframe=timeframe,
                            gates={"positive_ev": True})


def test_legacy_entry_reads_frozen_and_promotion_blocked(tmp_path):
    stored = {
        "strategy_id": "nzdusd:ob_mitigation:v0",
        "variant_hash": "h", "family": "ob_mitigation",
        "asset": "NZDUSD", "instrument_type": "forex",
        "venue": "mt5", "stage": "validated",
        "validation": None, "history": ["registered#research"],
        "live_performance": {}, "cost_model": None,
    }
    entry = entry_from_dict(stored)
    assert entry.timeframe == LEGACY_TIMEFRAME
    assert entry.stage is PromotionStage.VALIDATED  # frozen, not demoted
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg._entries[entry.strategy_id] = entry
    assert reg.promotion_block_reason(entry.strategy_id) == \
        LEGACY_PROMOTION_BLOCK_REASON
    assert reg.promote(entry.strategy_id,
                       validation=_passing(entry.strategy_id)) is False
    assert reg.get(entry.strategy_id).stage is PromotionStage.VALIDATED
    assert reg.clearance_block_reason(entry.strategy_id) == \
        LEGACY_CLEARANCE_BLOCK_REASON
    # Demotion stays open: governance can always move legacy down.
    assert reg.step_down(entry.strategy_id, "retest") is True


def test_tagged_entry_promotes_and_clears_guard(tmp_path):
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    tag = spread_cost_tag("NZDUSD", "M15")
    entry = reg.register("nzdusd:ob_mitigation:v0:m15", "h",
                         StrategyFamily.OB_MITIGATION, "NZDUSD",
                         venue="mt5", cost_model=tag, timeframe="M15")
    assert entry.timeframe == "M15"
    assert entry.cost_model == tag
    assert cost_history_line(tag) in entry.history
    assert entry.as_dict()["timeframe"] == "M15"
    restored = entry_from_dict(entry.as_dict())
    assert restored.timeframe == "M15"
    assert restored.cost_model == tag
    assert reg.promotion_block_reason(entry.strategy_id) is None
    assert reg.clearance_block_reason(entry.strategy_id) is None
    assert reg.promote(entry.strategy_id) is True
    assert reg.promote(entry.strategy_id,
                       validation=_passing(entry.strategy_id)) is True
    assert reg.get(entry.strategy_id).stage is PromotionStage.VALIDATED


def test_legacy_reregister_cannot_jump_stage(tmp_path):
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg.register("nzdusd:ob_mitigation:v0", "h",
                 StrategyFamily.OB_MITIGATION, "NZDUSD")
    assert reg.get("nzdusd:ob_mitigation:v0").timeframe == \
        LEGACY_TIMEFRAME
    with pytest.raises(ValueError,
                       match=LEGACY_PROMOTION_BLOCK_REASON):
        reg.register("nzdusd:ob_mitigation:v0", "h",
                     StrategyFamily.OB_MITIGATION, "NZDUSD",
                     initial=PromotionStage.CANDIDATE)


# ------------------------------------------------------------ clearance

def _sim_evidence(strategy_id):
    return {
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


def _evidence():
    return {
        "bars_m1": 3000,
        "trades": 46, "win_rate": 0.587, "ev_r": 0.2985,
        "pf": 1.657, "max_drawdown_r": 0.0, "oos_ev": 0.148,
        "walkforward": "3/4", "survival": 0.9495,
        "gates_passed": "7/7",
        "sensitivity": {"core_ok": True, "cost_r": 0.1561,
                        "ev_r": 0.1424, "pf": 1.2745},
        "variant_hash_match": None,
        "verdicts_file": "hidden_files/december-retest/"
                         "retest_december_dec10.json",
        "verdicts_sha256": "a" * 64,
        "window_utc": "3000 M15 bars ending before "
                      "2026-12-14T00:00:00Z",
        "live_stream_simulation": _sim_evidence(
            "btcusd:ict_liquidity_sweep_reversal:v3:m15"),
    }


def _write_clearance(path, entries):
    doc = {"account": "1556265", "accounts": ["1556265"],
           "program": "december", "broker": "FTTrading",
           "server": "FTTrading-Server", "venue": "mt5",
           "draft": False, "updated_at": "2026-12-14T00:00:00Z",
           "cleared": entries}
    path.write_text(json.dumps(doc), encoding="utf-8")


def _clearance_entry(sid):
    return hook.build_clearance_entry(
        strategy_id=sid, asset="BTCUSD",
        family="ict_liquidity_sweep_reversal", decision="cleared",
        cleared_at="2026-12-14T00:00:00Z",
        cleared_by="governance (user decision)", evidence=_evidence(),
        venue="mt5")


def test_legacy_clearance_refused_tagged_clearance_passes(tmp_path):
    path = tmp_path / "cleared.json"
    _write_clearance(path, [])
    legacy = hook.adopt_clearance_entry(
        clearance_file="cleared.json",
        entry=_clearance_entry("btcusd:ict_liquidity_sweep_reversal:v3"),
        root=tmp_path)
    assert legacy["ok"] is False
    assert legacy["action"] == "refused"
    assert LEGACY_CLEARANCE_BLOCK_REASON in legacy["reason"]
    tagged = hook.adopt_clearance_entry(
        clearance_file="cleared.json",
        entry=_clearance_entry(
            "btcusd:ict_liquidity_sweep_reversal:v3:m15"),
        root=tmp_path)
    assert tagged["ok"] is True and tagged["action"] == "added"


def test_existing_legacy_clearance_update_still_allowed(tmp_path):
    # December v1/v3 are already active: updating their evidence
    # in place is not becoming cleared and stays untouched.
    path = tmp_path / "cleared.json"
    sid = "btcusd:ict_liquidity_sweep_reversal:v1"
    _write_clearance(path, [_clearance_entry(sid)])
    updated = _clearance_entry(sid)
    updated["evidence"] = _evidence()
    updated["evidence"]["trades"] = 47
    result = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=updated, root=tmp_path)
    assert result["ok"] is True and result["action"] == "updated"


# ------------------------------------------------------------ run_all MT5

def _synthetic_csv(path, bars=3000, seed=7, base=1.078, step=0.0004):
    rng = random.Random(seed)
    price = base
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("timestamp,open,high,low,close,volume,tick_volume\n")
        for i in range(bars):
            price *= 1 + rng.uniform(-step, step)
            o = price
            c = price * (1 + rng.uniform(-step, step))
            fh.write("%d,%.5f,%.5f,%.5f,%.5f,10,10\n"
                     % (1767000000 + i * 900, o, max(o, c) * 1.0001,
                        min(o, c) * 0.9999, c))


def test_run_all_mt5_m15_tagged_spread_cost_and_geometry(tmp_path):
    _synthetic_csv(tmp_path / "eurusd.csv")
    summary = run_all(source="csv", count=3000,
                      csv_path=tmp_path / "eurusd.csv",
                      output_dir=tmp_path, assets=["eurusd"],
                      generation_guard=True, venue="mt5",
                      timeframe="M15")
    assert summary["timeframe"] == "M15"
    assert summary["cost_model"]["model"] == "per_trade_spread_r"
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg.load()
    entries = reg.list()
    assert entries
    assert all(e.venue == "mt5" for e in entries)
    assert all(e.strategy_id.endswith(":m15") for e in entries)
    assert all(e.timeframe == "M15" for e in entries)
    assert all(e.cost_model == spread_cost_tag("EURUSD", "M15")
               for e in entries)
    assert all(e.validation is None
               or e.validation.timeframe == "M15" for e in entries)
    for rejection in summary["geometry_rejections"]:
        assert rejection["reason"] == \
            STOP_TOO_NARROW_FOR_SPREAD_REASON


def test_run_all_mt5_missing_spread_symbol_skipped_by_name(tmp_path):
    _synthetic_csv(tmp_path / "usdcnh.csv", base=7.2)
    summary = run_all(source="csv", count=3000,
                      csv_path=tmp_path / "usdcnh.csv",
                      output_dir=tmp_path, assets=["usdcnh"],
                      generation_guard=True, venue="mt5",
                      timeframe="M15")
    assert REFERENCE_SPREAD_MISSING_REASON in \
        summary["assets"]["usdcnh"]["error"]
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg.load()
    assert reg.list() == []
