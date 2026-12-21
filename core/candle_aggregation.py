"""Vectorized candle aggregation for the named hot paths.

Decision (2026-12-22, shadow/branch only): generalize NumPy on the named
hot aggregation paths and drop the .NET 11 sidecar. The replay benchmark
(1M synthetic M1 candles) showed NumPy ~105ms vs pure Python ~1,877ms and
.NET 11 ~24ms with exact parity; NumPy captures most of the gain with no
second resident runtime on the 2GB device. Its one weakness was peak
memory from full-length temporaries (~150MB), so every vectorized path
here is chunked and only engages above a size threshold; small inputs and
a missing NumPy fall back to the exact pure-Python semantics.

Named hot paths wired to this module:
- ``intelligence.chart_patterns._atr`` (chart overlay ATR)
- ``intelligence.market_timeline._atr_series`` (timeline ATR series)
- ``intelligence.channel_breakout.atr_ema_series`` (true-range series)
- ``research.strategy_lab.features.extract_features`` (rolling median
  range / ATR per bar over the whole lab candle set)

Semantics are preserved exactly, including the lab's upper-median
(``sorted[len // 2]`` over positive values) and each caller's true-range
convention. This module never trades, clears, or consents; it only
aggregates candles the caller already holds.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

try:  # NumPy is already a pinned requirement; absence must not break import.
    import numpy as _np
except Exception:  # pragma: no cover - exercised via monkeypatch in tests
    _np = None

# Below this many candles the pure loop is faster and lighter than NumPy
# temporaries; above it, chunking bounds temporary memory on the device.
NUMPY_THRESHOLD = 4096
CHUNK = 65536


def _use_numpy(n: int) -> bool:
    return _np is not None and n >= NUMPY_THRESHOLD


def _arrays(candles: Sequence) -> Tuple[List[float], List[float], List[float], List[float]]:
    highs = [float(c.high) for c in candles]
    lows = [float(c.low) for c in candles]
    closes = [float(c.close) for c in candles]
    opens = [float(c.open) for c in candles]
    return opens, highs, lows, closes


def true_range_series(candles: Sequence, *, first_range: bool = True) -> List[float]:
    """True range per candle.

    ``first_range=True``: first TR is the first bar's range (timeline /
    channel-breakout convention), output length == len(candles).
    ``first_range=False``: TRs start at the second bar (chart-pattern
    convention), output length == max(0, len(candles) - 1).
    """
    n = len(candles)
    if n == 0:
        return []
    _, highs, lows, closes = _arrays(candles)
    if _use_numpy(n):
        out: List[float] = []
        prev_close = closes[0]
        start = 0 if first_range else 1
        for lo_i in range(start, n, CHUNK):
            hi_i = min(n, lo_i + CHUNK)
            h = _np.asarray(highs[lo_i:hi_i], dtype=_np.float64)
            l = _np.asarray(lows[lo_i:hi_i], dtype=_np.float64)
            if lo_i == 0:
                pc = _np.empty(hi_i - lo_i, dtype=_np.float64)
                pc[0] = closes[0]
                if hi_i - lo_i > 1:
                    pc[1:] = closes[lo_i:hi_i - 1]
                tr = _np.maximum(h - l, _np.maximum(_np.abs(h - pc), _np.abs(l - pc)))
                tr[0] = highs[0] - lows[0]
            else:
                pc = _np.asarray([prev_close] + closes[lo_i:hi_i - 1], dtype=_np.float64)
                tr = _np.maximum(h - l, _np.maximum(_np.abs(h - pc), _np.abs(l - pc)))
            out.extend(float(v) for v in tr)
            prev_close = closes[hi_i - 1]
        return out
    out = []
    if first_range:
        out.append(highs[0] - lows[0])
    for i in range(1, n):
        pc = closes[i - 1]
        out.append(max(highs[i] - lows[i], abs(highs[i] - pc), abs(lows[i] - pc)))
    return out


def atr_mean(candles: Sequence, period: int = 14) -> float:
    """Mean of the last ``period`` true ranges (chart-pattern convention)."""
    if len(candles) < 2:
        return 0.0
    trs = true_range_series(candles, first_range=False)
    window = trs[-period:] if period > 0 else trs
    return sum(window) / max(1, len(window))


def atr_series(candles: Sequence, period: int = 14) -> List[Optional[float]]:
    """Rolling mean TR aligned to candles; None until the window warms."""
    trs = true_range_series(candles, first_range=True)
    n = len(trs)
    if period <= 0:
        return [None] * n
    if _use_numpy(n):
        out: List[Optional[float]] = [None] * n
        # Chunked cumulative sum keeps temporaries bounded; the running
        # total carries across chunks exactly as the pure prefix sum.
        running = 0.0
        prefix: List[float] = []
        for lo_i in range(0, n, CHUNK):
            seg = _np.asarray(trs[lo_i:lo_i + CHUNK], dtype=_np.float64)
            cs = _np.cumsum(seg) + running
            running = float(cs[-1]) if len(cs) else running
            prefix.extend(float(v) for v in cs)
        for i in range(period - 1, n):
            total = prefix[i] - (prefix[i - period] if i - period >= 0 else 0.0)
            out[i] = total / period
        return out
    out = []
    total = 0.0
    for i, tr in enumerate(trs):
        total += tr
        if i >= period:
            total -= trs[i - period]
        out.append(total / period if i + 1 >= period else None)
    return out


def _upper_median_positive(values: Sequence[float]) -> float:
    kept = sorted(v for v in values if v and v > 0)
    return kept[len(kept) // 2] if kept else 0.0


def rolling_upper_median_positive(values: Sequence[float], window: int) -> List[float]:
    """Upper median of positive values in each trailing ``window``.

    Matches the lab feature semantics exactly: at index ``i`` the window
    is ``values[max(0, i - window + 1):i + 1]``, non-positive values are
    dropped, and the result is ``sorted[len // 2]`` (0.0 when empty).
    """
    n = len(values)
    if n == 0 or window <= 0:
        return [0.0] * n
    if _use_numpy(n) and window <= 1024:
        arr = _np.asarray(values, dtype=_np.float64)
        out = [0.0] * n
        # Strided windows in chunks: temporaries are chunk x window, and
        # the sort is exact, so parity with the pure path is bit-for-bit
        # on the selected order statistic.
        # Bound temporaries to ~256k floats per array regardless of window.
        chunk = max(1024, min(CHUNK, 262144 // window))
        for lo_i in range(0, n, chunk):
            hi_i = min(n, lo_i + chunk)
            idx = _np.arange(lo_i, hi_i)[:, None] - _np.arange(window - 1, -1, -1)[None, :]
            valid = idx >= 0
            win = _np.where(valid, arr[_np.clip(idx, 0, n - 1)], _np.nan)
            win = _np.where(win > 0, win, _np.nan)
            counts = _np.sum(~_np.isnan(win), axis=1)
            ordered = _np.sort(win, axis=1)  # NaNs sort last
            pick = _np.maximum(counts // 2, 0)
            rows = _np.arange(hi_i - lo_i)
            chosen = ordered[rows, pick]
            for j in range(hi_i - lo_i):
                out[lo_i + j] = float(chosen[j]) if counts[j] > 0 else 0.0
        return out
    return [
        _upper_median_positive(values[max(0, i - window + 1):i + 1])
        for i in range(n)
    ]


def rollup_buckets(
    candles: Sequence,
    period_minutes: int,
    *,
    exclude_final_open: bool = False,
) -> List[Dict[str, float]]:
    """OHLC rollup into ``period_minutes`` buckets (epoch-minute aligned).

    Each bucket: start epoch second, count, first open, max high, min
    low, last close, close sum. ``exclude_final_open`` drops the last
    bucket (the still-open one) when more than one bucket exists,
    matching the replay benchmark's reference semantics.
    """
    n = len(candles)
    if n == 0 or period_minutes <= 0:
        return []
    times = [float(c.time) for c in candles]
    opens, highs, lows, closes = _arrays(candles)
    if _use_numpy(n):
        minute = (_np.asarray(times, dtype=_np.float64) // 60).astype(_np.int64)
        bucket = minute // period_minutes
        _, starts, counts = _np.unique(bucket, return_index=True, return_counts=True)
        ends = starts + counts - 1
        o = _np.asarray(opens, dtype=_np.float64)
        h = _np.asarray(highs, dtype=_np.float64)
        l = _np.asarray(lows, dtype=_np.float64)
        c = _np.asarray(closes, dtype=_np.float64)
        max_h = _np.maximum.reduceat(h, starts)
        min_l = _np.minimum.reduceat(l, starts)
        close_sum = _np.add.reduceat(c, starts)
        rows = [
            {
                "start": float(int(bucket[s]) * period_minutes * 60),
                "count": int(counts[k]),
                "open": float(o[s]),
                "high": float(max_h[k]),
                "low": float(min_l[k]),
                "close": float(c[ends[k]]),
                "close_sum": float(close_sum[k]),
            }
            for k, s in enumerate(starts)
        ]
    else:
        rows = []
        cur_key: Optional[int] = None
        cur: Optional[Dict[str, float]] = None
        for i in range(n):
            key = int(times[i] // 60) // period_minutes
            if key != cur_key:
                if cur is not None:
                    rows.append(cur)
                cur_key = key
                cur = {
                    "start": float(key * period_minutes * 60),
                    "count": 0,
                    "open": opens[i],
                    "high": highs[i],
                    "low": lows[i],
                    "close": closes[i],
                    "close_sum": 0.0,
                }
            assert cur is not None
            cur["count"] = int(cur["count"]) + 1
            cur["high"] = max(cur["high"], highs[i])
            cur["low"] = min(cur["low"], lows[i])
            cur["close"] = closes[i]
            cur["close_sum"] += closes[i]
        if cur is not None:
            rows.append(cur)
    if exclude_final_open and len(rows) > 1:
        rows = rows[:-1]
    return rows


def aggregate_summary(
    candles: Sequence,
    periods_minutes: Sequence[int] = (5, 15, 30, 60),
) -> Dict[str, object]:
    """Benchmark-shaped summary: spread average, ATR, per-period buckets."""
    n = len(candles)
    spreads = [float(getattr(c, "spread", 0.0) or 0.0) for c in candles]
    if _use_numpy(n):
        spread_avg = float(_np.asarray(spreads, dtype=_np.float64).sum()) / n if n else 0.0
    else:
        spread_avg = sum(spreads) / n if n else 0.0
    trs = true_range_series(candles, first_range=False)
    return {
        "records": n,
        "spread_avg": spread_avg,
        "atr": (sum(trs) / len(trs)) if trs else 0.0,
        "buckets": {
            int(p): {
                "count": sum(int(r["count"]) for r in rollup_buckets(candles, int(p))),
                "close_sum": sum(r["close_sum"] for r in rollup_buckets(candles, int(p))),
            }
            for p in periods_minutes
        },
    }
