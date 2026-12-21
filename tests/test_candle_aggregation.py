"""Parity tests for core.candle_aggregation (NumPy hot paths, sidecar dropped).

The vectorized paths must reproduce the exact pure-Python semantics of the
named callers; the pure references below are copied from those callers.
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import candle_aggregation as agg
from core.contracts import Candle


def _candles(n, seed=7):
    rng = random.Random(seed)
    out, price = [], 100.0
    for i in range(n):
        o = price
        c = o + rng.uniform(-1.0, 1.0)
        h = max(o, c) + rng.uniform(0.0, 0.5)
        l = min(o, c) - rng.uniform(0.0, 0.5)
        out.append(Candle("EURUSD", "M1", float(i * 60), o, h, l, c, 1.0, 1.0))
        price = c
    return out


def _ref_tr(candles, first_range):
    out = [candles[0].high - candles[0].low] if first_range and candles else []
    for i in range(1, len(candles)):
        t, p = candles[i], candles[i - 1]
        out.append(max(t.high - t.low, abs(t.high - p.close), abs(t.low - p.close)))
    return out


def _ref_upper_median(values):
    kept = sorted(v for v in values if v and v > 0)
    return kept[len(kept) // 2] if kept else 0.0


def test_true_range_parity_both_conventions(monkeypatch):
    candles = _candles(5000)
    for first in (True, False):
        expected = _ref_tr(candles, first)
        assert agg.true_range_series(candles, first_range=first) == expected
        monkeypatch.setattr(agg, "_np", None)
        assert agg.true_range_series(candles, first_range=first) == expected
        monkeypatch.undo()


def test_atr_mean_and_series_parity(monkeypatch):
    candles = _candles(5000)
    trs = _ref_tr(candles, False)
    assert agg.atr_mean(candles, 14) == sum(trs[-14:]) / 14
    trs_first = _ref_tr(candles, True)
    expected = [
        None if i + 1 < 14 else sum(trs_first[i + 1 - 14:i + 1]) / 14
        for i in range(len(candles))
    ]
    got = agg.atr_series(candles, 14)
    assert len(got) == len(expected)
    for g, e in zip(got, expected):
        assert (g is None and e is None) or abs(g - e) < 1e-9
    monkeypatch.setattr(agg, "_np", None)
    assert agg.atr_series(candles, 14) == got or all(
        (a is None and b is None) or abs(a - b) < 1e-9
        for a, b in zip(agg.atr_series(candles, 14), got))


def test_rolling_upper_median_parity(monkeypatch):
    rng = random.Random(11)
    values = [rng.choice([0.0, -1.0, rng.uniform(0.01, 2.0)]) for _ in range(5000)]
    for window in (6, 25, 40):
        expected = [
            _ref_upper_median(values[max(0, i - window + 1):i + 1])
            for i in range(len(values))
        ]
        assert agg.rolling_upper_median_positive(values, window) == expected
        monkeypatch.setattr(agg, "_np", None)
        assert agg.rolling_upper_median_positive(values, window) == expected
        monkeypatch.undo()


def test_rollup_buckets_parity_and_exclude_final(monkeypatch):
    candles = _candles(5000)
    for period in (5, 15, 30, 60):
        rows = agg.rollup_buckets(candles, period)
        assert sum(r["count"] for r in rows) == len(candles)
        first = candles[:period]
        assert rows[0]["open"] == first[0].open
        assert rows[0]["high"] == max(c.high for c in first)
        assert rows[0]["low"] == min(c.low for c in first)
        assert rows[0]["close"] == first[-1].close
        trimmed = agg.rollup_buckets(candles, period, exclude_final_open=True)
        assert trimmed == rows[:-1]
        monkeypatch.setattr(agg, "_np", None)
        pure = agg.rollup_buckets(candles, period)
        monkeypatch.undo()
        assert len(pure) == len(rows)
        for a, b in zip(pure, rows):
            assert a["count"] == b["count"] and a["open"] == b["open"]
            assert a["high"] == b["high"] and a["low"] == b["low"]
            assert a["close"] == b["close"]
            assert abs(a["close_sum"] - b["close_sum"]) < 1e-6


def test_small_and_empty_inputs():
    assert agg.true_range_series([]) == []
    assert agg.atr_mean([], 14) == 0.0
    assert agg.atr_mean(_candles(1), 14) == 0.0
    assert agg.atr_series([], 14) == []
    assert agg.rolling_upper_median_positive([], 6) == []
    assert agg.rollup_buckets([], 60) == []
    small = _candles(20)
    assert agg.true_range_series(small) == _ref_tr(small, True)


def test_aggregate_summary_shape():
    candles = _candles(5000)
    summary = agg.aggregate_summary(candles)
    assert summary["records"] == 5000
    assert summary["buckets"][60]["count"] == 5000
    assert summary["atr"] > 0


def test_named_callers_keep_semantics():
    from intelligence.channel_breakout import atr_ema_series
    from intelligence.chart_patterns import _atr as chart_atr
    from intelligence.market_timeline import _atr_series as timeline_atr

    candles = _candles(5000)
    trs = _ref_tr(candles, False)
    assert chart_atr(candles) == sum(trs[-14:]) / 14
    assert timeline_atr(candles) == agg.atr_series(candles, 14)
    ema = atr_ema_series(candles, 14)
    assert len(ema) == len(candles) and ema[-1] > 0
