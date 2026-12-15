"""CEX wider-stop geometry tests (design sections 1.2-1.4, 2.1).

The fee cost model and median geometry gate already existed;
this slice adds the per-signal gate at birth: a signal whose
stop is below 0.75% of price is rejected by name before it can
open, no target below 1.5R is accepted, confirm/retest fills
are re-checked at their actual entry, and CEX generation never
spends budget on a sub-1.5R variant. MT5 and the legacy
untagged identity stay unchanged. No promotion, paper or
clearance path is touched.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import Candle  # noqa: E402
from research.strategy_lab.contracts import (  # noqa: E402
    ExitModel, SpreadBucket, StrategyDefinition, StrategyFamily,
    TriggerModel, VolatilityBucket)
from research.strategy_lab.cost_model import (  # noqa: E402
    CEX_MAKER_FEE_RATE, CEX_TAKER_FEE_RATE, MIN_SIGNAL_STOP_PCT,
    MIN_TARGET_RR, STOP_TOO_NARROW_REASON,
    TARGET_RR_TOO_LOW_REASON, cost_tag, required_stop_pct,
    signal_geometry_gate)
from research.strategy_lab.features import FeatureRow  # noqa: E402
from research.strategy_lab.genome import generate_variants  # noqa: E402
from research.strategy_lab.models import build_variant  # noqa: E402
from research.strategy_lab.runner import StrategyRunner  # noqa: E402

GEOMETRY = dict(min_stop_pct=MIN_SIGNAL_STOP_PCT,
                min_target_rr=MIN_TARGET_RR)


# ------------------------------------------------------------ gate math

def test_required_stop_pct_matches_design_table():
    # Design 1.2: fee ceiling 0.20R taker -> stop >= 1.00%;
    # 0.10R -> 2.00%; maker 0.20R -> 0.80%.
    assert required_stop_pct(0.20) == pytest.approx(0.01)
    assert required_stop_pct(0.10) == pytest.approx(0.02)
    assert required_stop_pct(
        0.20, CEX_MAKER_FEE_RATE) == pytest.approx(0.008)
    with pytest.raises(ValueError, match="positive"):
        required_stop_pct(0.0)
    with pytest.raises(ValueError, match="non-negative"):
        required_stop_pct(0.2, -0.001)


def test_signal_geometry_gate_named_verdicts():
    wide = signal_geometry_gate(50000.0, 375.0, tp_dist=562.5)
    assert wide["passed"] is True and wide["reason"] is None
    assert wide["stop_pct"] == pytest.approx(0.0075)
    assert wide["target_rr"] == pytest.approx(1.5)
    # At the 0.75% floor the taker fee is ~0.267R (design 1.4).
    assert wide["fee_r_taker"] == pytest.approx(0.2667, abs=1e-4)

    narrow = signal_geometry_gate(50000.0, 374.0, tp_dist=1000.0)
    assert narrow["passed"] is False
    assert narrow["reason"] == STOP_TOO_NARROW_REASON

    near_target = signal_geometry_gate(50000.0, 500.0, tp_dist=500.0)
    assert near_target["passed"] is False
    assert near_target["reason"] == TARGET_RR_TOO_LOW_REASON

    # Unpriceable geometry fails closed, never passes as wide.
    blind = signal_geometry_gate(0.0, 0.0)
    assert blind["passed"] is False
    assert blind["reason"] == STOP_TOO_NARROW_REASON
    assert blind["stop_pct"] is None


def test_cost_tag_carries_geometry_assumption():
    tag = cost_tag("taker")
    assert tag["min_signal_stop_pct"] == MIN_SIGNAL_STOP_PCT == 0.0075
    assert tag["min_target_rr"] == MIN_TARGET_RR == 1.5
    assert tag["fee_rate"] == CEX_TAKER_FEE_RATE


# ------------------------------------------------------------ runner

def _bar(t, o, h, l, c):
    return Candle(symbol="BTCUSDT", timeframe="M15", time=t, open=o,
                  high=h, low=l, close=c, volume=10, tick_volume=10)


def _candles(entry_close=100.0, bars=12):
    out = []
    for i in range(bars):
        if i < 2:
            out.append(_bar(i * 900, entry_close, entry_close + 0.2,
                            entry_close - 0.2, entry_close))
        elif i == 2:
            out.append(_bar(i * 900, entry_close, entry_close + 0.2,
                            entry_close - 0.2, entry_close))
        else:
            prev = out[-1].close
            out.append(_bar(i * 900, prev, prev + 2.0, prev - 0.1,
                            prev + 2.0))
    return out


def _row(candle, atr, buy_above=None, matrix_trade=True,
         direction="long"):
    return FeatureRow(
        time=candle.time, close=candle.close, atr=atr,
        volatility_bucket=VolatilityBucket.MEDIUM,
        spread_bucket=SpreadBucket.NORMAL, session="london",
        weekday=2, regime="sideways/normal",
        event_kind="sell_side_raid", event_direction=direction,
        event_depth=0.3, pool_level=candle.close,
        buy_sell_above=list(buy_above or []), sell_below=[],
        buy_above=list(buy_above or []), displacement=True,
        fvg=True, fvg_side="bull", structure_break=True,
        compression=False, matrix_scores={"ob_mitigation": 90.0},
        matrix_best_family="ob_mitigation", matrix_best_score=90.0,
        matrix_trade=matrix_trade, trend="bullish",
        volatility="normal")


def _variant(exit_model=ExitModel.FIXED_R, min_rr=2.0,
             trigger=TriggerModel.ZONE_TOUCH):
    return build_variant(StrategyDefinition(
        strategy_id="btcusdt:ob_mitigation:v0:m15",
        family=StrategyFamily.OB_MITIGATION, asset="BTCUSDT",
        htf_tf="H1", setup_tf="M15", trigger_tf="M15",
        trigger_model=trigger, exit_model=exit_model,
        params={"min_rr": min_rr, "size_r": 1.0, "sl_atr": 1.0}))


def _run(atr, variant=None, buy_above=None, candles=None):
    candles = candles or _candles()
    rows = [_row(c, atr=atr, buy_above=buy_above,
                 matrix_trade=(i == 2))
            for i, c in enumerate(candles)]
    runner = StrategyRunner(fee_rate=CEX_TAKER_FEE_RATE, **GEOMETRY)
    return runner.run(candles, rows, variant or _variant(), "g")


def test_runner_rejects_narrow_signal_by_name_before_opening():
    # Stop 0.5% of price: the old M1 geometry. No trade opens,
    # and the refusal is counted under its name.
    res = _run(atr=0.5)
    assert res.trade_count == 0
    assert res.geometry_rejections == {STOP_TOO_NARROW_REASON: 1}


def test_runner_accepts_wide_signal_and_charges_fee():
    # Stop 1.0% of price, target 2R: opens, fee 0.20R taker.
    res = _run(atr=1.0)
    assert res.trade_count == 1
    assert res.geometry_rejections == {}
    obs = res.observations[0]
    assert obs.sl_dist / obs.entry_price == pytest.approx(0.01)
    assert obs.fee_r == pytest.approx(0.2, abs=1e-6)


def test_runner_geometry_off_by_default_legacy_unchanged():
    candles = _candles()
    rows = [_row(c, atr=0.5, matrix_trade=(i == 2))
            for i, c in enumerate(candles)]
    res = StrategyRunner(fee_rate=CEX_TAKER_FEE_RATE).run(
        candles, rows, _variant(), "legacy")
    assert res.trade_count == 1
    assert res.geometry_rejections == {}


def test_runner_fixed_r_target_floored_at_1_5():
    # Variant asks 1.2R; fee-aware geometry floors it to 1.5R,
    # so a +1.4R excursion cannot close as a target hit and the
    # trade rides to the 1.5R level instead.
    candles = _candles()
    candles[3] = _bar(3 * 900, 100.0, 101.4, 99.9, 101.4)
    candles[4] = _bar(4 * 900, 101.4, 101.6, 101.3, 101.6)
    res = _run(atr=1.0, variant=_variant(min_rr=1.2),
               candles=candles)
    assert res.trade_count == 1
    obs = res.observations[0]
    assert obs.exit_price == pytest.approx(101.5)
    assert obs.r_multiple == pytest.approx(1.5 - 0.2, abs=1e-4)


def test_runner_liquidity_target_skips_near_pool():
    # Pools at +0.5R and +2R: the near pool is refused, the
    # trade targets the pool beyond the 1.5R floor.
    res = _run(atr=1.0,
               variant=_variant(ExitModel.LIQUIDITY_TARGET,
                                min_rr=1.5),
               buy_above=[100.5, 102.0])
    assert res.trade_count == 1
    assert res.observations[0].exit_price == pytest.approx(102.0)


def test_runner_close_confirm_rechecked_at_actual_entry():
    # Short signal at 100, stop above at 101 (1.0%); the confirm
    # bar closes at 99.9, so the filled stop distance is 1.1 and
    # the filled target multiple stays above the 1.5R floor.
    candles = _candles()
    candles[3] = _bar(3 * 900, 100.0, 100.1, 99.8, 99.9)
    rows = [_row(c, atr=1.0, matrix_trade=(i == 2),
                 direction="short")
            for i, c in enumerate(candles)]
    runner = StrategyRunner(fee_rate=CEX_TAKER_FEE_RATE, **GEOMETRY)
    res = runner.run(
        candles, rows,
        _variant(trigger=TriggerModel.CLOSE_CONFIRM), "cc")
    # Recorded stop distance is the filled geometry (101-99.9),
    # not the signal geometry -- fees price off the fill.
    assert res.trade_count == 1
    assert res.observations[0].sl_dist == pytest.approx(1.1)


def test_runner_close_confirm_compressed_target_rejected():
    # Long confirm closes far toward the target: filled target
    # distance compresses under the RR floor -- named refusal.
    candles = _candles()
    candles[3] = _bar(3 * 900, 100.0, 101.2, 100.0, 101.2)
    rows = [_row(c, atr=1.0, matrix_trade=(i == 2))
            for i, c in enumerate(candles)]
    runner = StrategyRunner(fee_rate=CEX_TAKER_FEE_RATE, **GEOMETRY)
    res = runner.run(
        candles, rows,
        _variant(trigger=TriggerModel.CLOSE_CONFIRM), "cc2")
    assert res.trade_count == 0
    assert res.geometry_rejections == {
        TARGET_RR_TOO_LOW_REASON: 1}


def test_runner_rejects_negative_geometry_floors():
    with pytest.raises(ValueError, match="non-negative"):
        StrategyRunner(min_stop_pct=-0.1)
    with pytest.raises(ValueError, match="non-negative"):
        StrategyRunner(min_target_rr=-1.0)


# ------------------------------------------------------------ genome

def test_cex_tagged_generation_drops_sub_1_5r_variants():
    for frame in ("M15", "H1"):
        variants = generate_variants(
            StrategyFamily.OB_MITIGATION, "BTCUSDT",
            timeframe=frame)
        assert variants
        assert all(v.definition.params["min_rr"] >= MIN_TARGET_RR
                   for v in variants)
        # 8-spec grid minus the 1.2R spec; ids stay sequential.
        assert len(variants) == 7
        ids = [v.definition.strategy_id for v in variants]
        assert ids == [
            "btcusdt:ob_mitigation:v%d:%s" % (i, frame.lower())
            for i in range(7)]


def test_mt5_and_legacy_generation_unchanged():
    mt5 = generate_variants(StrategyFamily.OB_MITIGATION, "BTCUSD",
                            timeframe="M15")
    assert len(mt5) == 8
    assert any(v.definition.params["min_rr"] == 1.2 for v in mt5)
    # Legacy untagged CEX identity reconstructs exactly as
    # before: evaluator hash checks depend on it.
    legacy = generate_variants(StrategyFamily.OB_MITIGATION,
                               "BTCUSDT")
    assert len(legacy) == 8
    assert any(v.definition.params["min_rr"] == 1.2
               for v in legacy)
