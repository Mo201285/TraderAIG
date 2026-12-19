"""Harmonic + head-and-shoulders detectors (research only).

Sealed intake sci-harmonic-head-shoulders-h1-m15: confirmed pivots,
XABCD Fibonacci ratios, PRZ, neckline.  No registry, promotion,
clearance or live authority.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.contracts import Candle  # noqa: E402
from intelligence.harmonic_patterns import (  # noqa: E402
    confirmed_pivots,
    detect_all,
    detect_harmonics,
    detect_head_shoulders,
)

BASE = 1767225600.0


def _series(points, tail=4):
    """Candles through pivot points [(price, kind), ...], 6 bars apart."""
    coords = [(6 + i * 6, price, kind) for i, (price, kind)
              in enumerate(points)]
    total = coords[-1][0] + tail + 1
    closes = []
    for i in range(total):
        if i < coords[0][0]:
            # Lead-in approaching the first pivot so it can confirm.
            start = coords[0][1] + (1.0 if coords[0][2] == "low"
                                    else -1.0)
            closes.append(start + (coords[0][1] - start) * i / 6)
            continue
        for (i0, p0, _), (i1, p1, _) in zip(coords, coords[1:]):
            if i0 <= i <= i1:
                closes.append(p0 + (p1 - p0) * (i - i0) / (i1 - i0))
                break
        else:
            # Tail: drift away from the last pivot so it confirms.
            step = -0.2 if coords[-1][2] == "high" else 0.2
            closes.append(coords[-1][1] + step * (i - coords[-1][0]))
    pivot_at = {i: (price, kind) for i, price, kind in coords}
    candles = []
    for i, close in enumerate(closes):
        high, low = close + 0.01, close - 0.01
        if i in pivot_at:
            price, kind = pivot_at[i]
            if kind == "high":
                high = price
            else:
                low = price
        candles.append(Candle(
            symbol="EURUSD", timeframe="H1", time=BASE + i * 3600,
            open=close, high=high, low=low, close=close,
            volume=10.0, tick_volume=10.0))
    return candles


BULLISH = {
    "gartley": [(100, "low"), (110, "high"), (103.82, "low"),
                (107.64, "high"), (102.14, "low")],
    "bat": [(100, "low"), (110, "high"), (105.5, "low"),
            (108.28, "high"), (101.14, "low")],
    "butterfly": [(100, "low"), (110, "high"), (102.14, "low"),
                  (107.0, "high"), (97.3, "low")],
    "crab": [(100, "low"), (110, "high"), (105.0, "low"),
             (108.09, "high"), (93.82, "low")],
    "cypher": [(100, "low"), (110, "high"), (105.0, "low"),
               (112.7, "high"), (102.72, "low")],
    "shark": [(100, "low"), (110, "high"), (97.0, "low"),
              (113.9, "high"), (100.0, "low")],
}


def test_each_harmonic_detected_bullish_with_prz():
    for pattern, points in BULLISH.items():
        signals = [s for s in detect_harmonics(_series(points))
                   if s.pattern == pattern and s.status == "completed"]
        assert signals, pattern
        sig = signals[0]
        assert sig.direction == "long"
        assert sig.live_effect == "none"
        assert sig.prz_low <= points[-1][0] <= sig.prz_high
        assert sig.invalidation < sig.prz_low
        assert sig.signal_index == sig.pivots["D"].confirmed_at
        assert set(sig.pivots) == {"X", "A", "B", "C", "D"}


def test_bearish_bat_mirror():
    points = [(200 - p, "high" if k == "low" else "low")
              for p, k in BULLISH["bat"]]
    signals = [s for s in detect_harmonics(_series(points))
               if s.pattern == "bat" and s.status == "completed"]
    assert signals and signals[0].direction == "short"
    assert signals[0].invalidation > signals[0].prz_high


def test_abcd_detected():
    points = [(104, "low"), (110, "high"), (100, "low"),
              (106.18, "high"), (96.2, "low")]
    signals = [s for s in detect_harmonics(_series(points))
               if s.pattern == "abcd"]
    assert signals and signals[0].direction == "long"
    assert abs(signals[0].ratios["cd_ab"] - 1.0) < 0.01


def test_forming_bat_projects_prz_without_d():
    candles = _series(BULLISH["bat"][:4], tail=3)
    signals = [s for s in detect_harmonics(candles)
               if s.pattern == "bat"]
    assert signals and signals[0].status == "forming"
    assert signals[0].prz_low <= 101.14 <= signals[0].prz_high
    assert "D" not in signals[0].pivots


def test_no_lookahead_before_d_confirms():
    candles = _series(BULLISH["bat"], tail=1)
    completed = [s for s in detect_harmonics(candles)
                 if s.status == "completed"]
    assert completed == []


def test_flat_series_no_patterns():
    candles = _series([(100, "low"), (100.05, "high")] * 4)
    assert detect_all(candles) == []


def test_pivots_alternate_and_confirm_late():
    pivots = confirmed_pivots(_series(BULLISH["gartley"]))
    kinds = [p.kind for p in pivots]
    assert kinds == ["low", "high", "low", "high", "low"]
    assert all(p.confirmed_at == p.index + 2 for p in pivots)


def test_head_shoulders_neckline_break():
    points = [(110, "high"), (100, "low"), (115, "high"),
              (101, "low"), (109.5, "high")]
    candles = _series(points, tail=10)
    # Force closes through the neckline after the right shoulder.
    for i in range(36, len(candles)):
        c = candles[i]
        candles[i] = Candle(c.symbol, c.timeframe, c.time, 99.0,
                            99.01, 98.99, 99.0, 10.0, 10.0)
    signals = detect_head_shoulders(candles)
    assert signals
    sig = signals[0]
    assert sig.pattern == "head_shoulders"
    assert sig.direction == "short"
    assert sig.status == "completed"
    assert sig.neckline is not None and 100 < sig.neckline < 103
    assert sig.target_price < sig.neckline
    assert sig.invalidation == 109.5


def test_inverse_head_shoulders_forming_before_break():
    points = [(90, "low"), (100, "high"), (85, "low"),
              (99, "high"), (90.5, "low")]
    signals = detect_head_shoulders(_series(points, tail=3))
    assert signals
    assert signals[0].pattern == "inverse_head_shoulders"
    assert signals[0].direction == "long"
    assert signals[0].status == "forming"
    assert signals[0].target_price > signals[0].neckline
