"""CEX fee cost model tests (wider-stop design section 3.1).

Fees are a design constraint from birth: per-trade fee_r in the
replay, a named geometry gate on median stop, M15/H1 timeframe
identity, and a cost tag on every new CEX registry entry. The
MT5 leg (fee_rate=0, historical identity) must stay unchanged.
"""

import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import Candle  # noqa: E402
from research.strategy_lab.contracts import (  # noqa: E402
    ExitModel, SpreadBucket, StrategyDefinition, StrategyFamily,
    TriggerModel, VolatilityBucket)
from research.strategy_lab.cost_model import (  # noqa: E402
    CEX_MAKER_FEE_RATE, CEX_TAKER_FEE_RATE, MIN_MEDIAN_STOP_PCT,
    STOP_TOO_NARROW_REASON, cost_history_line, cost_tag, fee_r,
    fee_rate_for, geometry_gate, median_stop_pct)
from research.strategy_lab.features import FeatureRow  # noqa: E402
from research.strategy_lab.genome import generate_variants, matrix_variants  # noqa: E402
from research.strategy_lab.models import build_variant  # noqa: E402
from research.strategy_lab.registry import (  # noqa: E402
    StrategyRegistry, entry_from_dict)
from research.strategy_lab.runner import StrategyRunner  # noqa: E402
from scripts.strategy_lab_run import run_all  # noqa: E402


# ------------------------------------------------------------ fee math

def test_fee_r_matches_design_table_taker_and_maker():
    # Design section 1.3: stop 1.00% -> taker 0.200R, maker 0.160R;
    # stop 0.10% (the dead M1 geometry) -> taker 2.000R.
    assert fee_r(50000.0, 500.0, CEX_TAKER_FEE_RATE) == pytest.approx(0.2)
    assert fee_r(50000.0, 500.0, CEX_MAKER_FEE_RATE) == pytest.approx(0.16)
    assert fee_r(50000.0, 50.0, CEX_TAKER_FEE_RATE) == pytest.approx(2.0)
    assert fee_r(50000.0, 1000.0, CEX_TAKER_FEE_RATE) == pytest.approx(0.1)
    # Default mode is taker; maker is a sensitivity only.
    assert fee_rate_for() == CEX_TAKER_FEE_RATE == 0.0010
    assert fee_rate_for("maker") == CEX_MAKER_FEE_RATE == 0.0008
    with pytest.raises(ValueError, match="unknown fee mode"):
        fee_rate_for("vip")


def test_fee_r_fails_closed_on_unpriceable_geometry():
    with pytest.raises(ValueError, match="positive entry_price"):
        fee_r(0.0, 500.0)
    with pytest.raises(ValueError, match="positive entry_price"):
        fee_r(50000.0, 0.0)
    with pytest.raises(ValueError, match="non-negative"):
        fee_r(50000.0, 500.0, -0.001)


def _obs(entry, sl_dist):
    return SimpleNamespace(entry_price=entry, sl_dist=sl_dist)


def test_geometry_gate_rejects_narrow_median_stop_by_name():
    narrow = [_obs(50000.0, 50.0), _obs(50000.0, 60.0),
              _obs(50000.0, 40.0)]  # median stop 0.10%
    gate = geometry_gate(narrow)
    assert gate["passed"] is False
    assert gate["reason"] == STOP_TOO_NARROW_REASON
    assert gate["median_stop_pct"] == pytest.approx(0.001)
    assert gate["min_median_stop_pct"] == MIN_MEDIAN_STOP_PCT == 0.0075


def test_geometry_gate_passes_wide_and_fails_closed_empty():
    wide = [_obs(50000.0, 500.0), _obs(50000.0, 750.0),
            _obs(50000.0, 375.0)]  # median stop 1.00%
    gate = geometry_gate(wide)
    assert gate["passed"] is True and gate["reason"] is None
    assert median_stop_pct(wide) == pytest.approx(0.01)
    # No usable geometry is unknown, never a pass.
    empty = geometry_gate([])
    assert empty["passed"] is False
    assert empty["reason"] == STOP_TOO_NARROW_REASON
    assert empty["median_stop_pct"] is None
    assert median_stop_pct([_obs(0.0, 0.0)]) is None


# ------------------------------------------------------------ runner

def _bar(t, o, h, l, c):
    return Candle(symbol="BTCUSDT", timeframe="M15", time=t, open=o,
                  high=h, low=l, close=c, volume=10, tick_volume=10)


def _rising_candles(entry_at=2, base=100.0, step=0.1, bars=12):
    out, price = [], base
    for i in range(bars):
        if i < entry_at:
            out.append(_bar(i * 900, price, price + 0.2, price - 0.2, price))
        elif i == entry_at:
            out.append(_bar(i * 900, price - 0.2, price + 0.4,
                            price - 0.2, price + 0.3))
            price += 0.3
        else:
            out.append(_bar(i * 900, out[-1].close, out[-1].close + 0.8,
                            out[-1].close - 0.1, out[-1].close + 0.8))
            price = out[-1].close
    return out


def _row(candle, atr=0.5, matrix_trade=True):
    return FeatureRow(
        time=candle.time, close=candle.close, atr=atr,
        volatility_bucket=VolatilityBucket.MEDIUM,
        spread_bucket=SpreadBucket.NORMAL, session="london", weekday=2,
        regime="sideways/normal", event_kind="sell_side_raid",
        event_direction="long", event_depth=0.3,
        pool_level=candle.close, buy_sell_above=[101.0], sell_below=[],
        buy_above=[101.0], displacement=True, fvg=True, fvg_side="bull",
        structure_break=True, compression=False,
        matrix_scores={"ob_mitigation": 90.0},
        matrix_best_family="ob_mitigation", matrix_best_score=90.0,
        matrix_trade=matrix_trade, trend="bullish", volatility="normal")


def _variant():
    return build_variant(StrategyDefinition(
        strategy_id="btcusdt:ob_mitigation:v0:m15",
        family=StrategyFamily.OB_MITIGATION, asset="BTCUSDT",
        htf_tf="H1", setup_tf="M15", trigger_tf="M15",
        trigger_model=TriggerModel.ZONE_TOUCH,
        exit_model=ExitModel.FIXED_R,
        params={"min_rr": 2.0, "size_r": 1.0, "sl_atr": 1.0}))


def test_runner_charges_per_trade_fee_r_exactly():
    candles = _rising_candles()
    rows = [_row(c, matrix_trade=(i == 2)) for i, c in enumerate(candles)]
    clean = StrategyRunner(cost_r=0.0).run(candles, rows, _variant(), "a")
    taker = StrategyRunner(fee_rate=CEX_TAKER_FEE_RATE).run(
        candles, rows, _variant(), "b")
    maker = StrategyRunner(fee_rate=CEX_MAKER_FEE_RATE).run(
        candles, rows, _variant(), "c")
    assert clean.trade_count == taker.trade_count == maker.trade_count == 1
    o = taker.observations[0]
    expected = fee_r(o.entry_price, o.sl_dist, CEX_TAKER_FEE_RATE)
    assert o.fee_r == pytest.approx(expected, abs=1e-6)
    assert o.r_multiple == pytest.approx(
        clean.observations[0].r_multiple - expected, abs=1e-4)
    assert maker.observations[0].fee_r == pytest.approx(
        expected * 0.8, abs=1e-6)


def test_runner_mt5_leg_unchanged_without_fee_rate():
    candles = _rising_candles()
    rows = [_row(c, matrix_trade=(i == 2)) for i, c in enumerate(candles)]
    res = StrategyRunner(cost_r=0.1).run(candles, rows, _variant(), "mt5")
    assert res.trade_count == 1
    assert res.observations[0].fee_r == 0.0


# ------------------------------------------------------------ identity

def test_timeframe_tagged_identity_and_fingerprint():
    m15 = generate_variants(StrategyFamily.OB_MITIGATION, "BTCUSDT",
                            timeframe="M15")
    h1 = generate_variants(StrategyFamily.OB_MITIGATION, "BTCUSDT",
                           timeframe="H1")
    legacy = generate_variants(StrategyFamily.OB_MITIGATION, "BTCUSDT")
    assert all(v.definition.strategy_id.endswith(":m15") for v in m15)
    assert all(v.definition.strategy_id.endswith(":h1") for v in h1)
    assert all(v.definition.setup_tf == "M15"
               and v.definition.trigger_tf == "M15"
               and v.definition.htf_tf == "H1" for v in m15)
    assert all(v.definition.setup_tf == "H1"
               and v.definition.trigger_tf == "H1"
               and v.definition.htf_tf == "H4" for v in h1)
    # Historical identity is untouched: no suffix, M1 trigger.
    assert all(":" not in v.definition.strategy_id.rsplit(":v", 1)[1]
               for v in legacy)
    assert all(v.definition.trigger_tf == "M1" for v in legacy)
    hashes = ({v.variant_hash for v in m15} | {v.variant_hash for v in h1}
              | {v.variant_hash for v in legacy})
    assert len(hashes) == len(m15) + len(h1) + len(legacy)
    with pytest.raises(ValueError, match="unsupported generation timeframe"):
        generate_variants(StrategyFamily.OB_MITIGATION, "BTCUSDT",
                          timeframe="M1")
    via_matrix = matrix_variants(["ob_mitigation"], "BTCUSDT",
                                 timeframe="M15")
    assert via_matrix[0].definition.strategy_id.endswith(":m15")


# ------------------------------------------------------------ registry tag

def test_registry_cost_tag_field_history_and_roundtrip(tmp_path):
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    tag = cost_tag("taker")
    entry = reg.register("btcusdt:ob_mitigation:v0:m15", "h",
                         StrategyFamily.OB_MITIGATION, "BTCUSDT",
                         venue="cex", cost_model=tag)
    assert entry.cost_model == tag
    assert cost_history_line(tag) in entry.history
    restored = entry_from_dict(entry.as_dict())
    assert restored.cost_model == tag
    # Re-tagging the same assumption is a no-op; a changed one is
    # recorded, never silent.
    assert reg.tag_cost_model(entry.strategy_id, tag) is False
    maker = cost_tag("maker")
    assert reg.tag_cost_model(entry.strategy_id, maker) is True
    assert reg.get(entry.strategy_id).cost_model == maker
    assert cost_history_line(maker) in reg.get(entry.strategy_id).history
    # MT5 entries carry no tag unless one is given.
    mt5 = reg.register("btcusd:ob_mitigation:v0", "h",
                       StrategyFamily.OB_MITIGATION, "BTCUSD")
    assert mt5.cost_model is None
    assert mt5.as_dict()["cost_model"] is None


# ------------------------------------------------------------ run_all CEX

def _synthetic_csv(path, bars=3000, seed=7, step=0.0004):
    rng = random.Random(seed)
    price = 50000.0
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("timestamp,open,high,low,close,volume,tick_volume\n")
        for i in range(bars):
            price *= 1 + rng.uniform(-step, step)
            o = price
            c = price * (1 + rng.uniform(-step, step))
            fh.write("%d,%.2f,%.2f,%.2f,%.2f,10,10\n"
                     % (1767000000 + i * 900, o, max(o, c) * 1.0001,
                        min(o, c) * 0.9999, c))


def test_run_all_cex_m15_geometry_rejection_and_cost_tag(tmp_path):
    # Quiet bars: ATR stops are far below 0.75% of price, so every
    # traded variant must be rejected by name before validation,
    # and every entry must carry the taker cost tag.
    _synthetic_csv(tmp_path / "btcusdt.csv")
    summary = run_all(source="csv", count=3000,
                      csv_path=tmp_path / "btcusdt.csv",
                      output_dir=tmp_path, assets=["btcusdt"],
                      generation_guard=True, venue="cex",
                      timeframe="M15")
    assert summary["fee_mode"] == "taker"
    assert summary["cost_model"] == cost_tag("taker")
    rejections = summary["geometry_rejections"]
    assert rejections
    assert all(r["reason"] == STOP_TOO_NARROW_REASON for r in rejections)
    # Per-signal geometry (wider-stop 1.4) now kills these
    # signals before any observation exists, so the median is
    # honestly unknown (None) and the named signal rejections
    # carry the evidence; a median, when present, is narrow.
    assert all(r["median_stop_pct"] is None
               or r["median_stop_pct"] < MIN_MEDIAN_STOP_PCT
               for r in rejections)
    assert any(r.get("signal_rejections") for r in rejections)
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg.load()
    entries = reg.list()
    assert entries
    assert all(e.venue == "cex" for e in entries)
    assert all(e.strategy_id.endswith(":m15") for e in entries)
    assert all(e.cost_model == cost_tag("taker") for e in entries)
    rejected_ids = {r["strategy_id"] for r in rejections}
    for e in entries:
        if e.strategy_id in rejected_ids:
            assert e.validation is not None
            assert e.validation.passed is False
            assert e.validation.gates == {STOP_TOO_NARROW_REASON: False}
            assert e.stage.value == "research"


def test_run_all_cex_unknown_fee_mode_refuses(tmp_path):
    _synthetic_csv(tmp_path / "btcusdt.csv", bars=100)
    with pytest.raises(ValueError, match="unknown fee mode"):
        run_all(source="csv", count=100,
                csv_path=tmp_path / "btcusdt.csv",
                output_dir=tmp_path, assets=["btcusdt"],
                generation_guard=True, venue="cex", timeframe="M15",
                fee_mode="vip")
