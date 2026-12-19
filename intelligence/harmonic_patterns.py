"""Harmonic + head-and-shoulders detectors (RESEARCH ONLY).

Sealed measurement intake ``sci-harmonic-head-shoulders-h1-m15``:
confirmed fractal pivots (2 bars each side, so a pivot is only known
2 bars after it prints -- no lookahead), XABCD Fibonacci ratios for
Bat / Gartley / Butterfly / Crab / Shark / Cypher / ABCD with a
potential reversal zone (PRZ), and head-and-shoulders / inverse with
a neckline through the two troughs/peaks.

Nothing here is wired to a school, the lab registry, promotion,
clearance or execution.  Detections are measurement candidates only:
learning proposes, governance decides.  ``live_effect`` is ``none``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from core.contracts import Candle

INTAKE_ID = "sci-harmonic-head-shoulders-h1-m15"
PIVOT_BARS = 2                 # fractal confirmation bars each side
RATIO_TOLERANCE = 0.05         # ratio points, sealed
ALLOWED_SYMBOLS = ("EURUSD", "GBPUSD", "XAUUSD")
ALLOWED_TIMEFRAMES = ("M15", "H1")
TARGET_R = 1.5
MAX_BARS = 48
ENTRY_MODEL = "next_bar_open"

# Harmonic ratio bands (sealed).  b = AB/XA, c = BC/AB, d = AD/XA
# unless a pattern names its own legs (cypher/shark use XC).
HARMONIC_SPECS: Dict[str, Dict[str, Tuple[float, float]]] = {
    "gartley":   {"b": (0.568, 0.668), "c": (0.382, 0.886),
                  "d": (0.736, 0.836)},
    "bat":       {"b": (0.382, 0.500), "c": (0.382, 0.886),
                  "d": (0.836, 0.936)},
    "butterfly": {"b": (0.736, 0.836), "c": (0.382, 0.886),
                  "d": (1.220, 1.320)},
    "crab":      {"b": (0.382, 0.618), "c": (0.382, 0.886),
                  "d": (1.568, 1.668)},
    # Cypher: C extends 1.13-1.414 of XA; D retraces 0.786 of XC.
    "cypher":    {"b": (0.382, 0.618), "xc_xa": (1.130, 1.414),
                  "cd_xc": (0.736, 0.836)},
    # Shark (sealed variant): AB and BC each extend 1.13-1.618,
    # CD completes 0.886-1.13 of XC.
    "shark":     {"b": (1.130, 1.618), "c": (1.130, 1.618),
                  "cd_xc": (0.886, 1.130)},
}
# ABCD: C retraces 0.618-0.786 of AB, CD extends 1.27-1.618 of BC
# and CD equals AB within 10%.
ABCD_SPEC = {"c": (0.618, 0.786), "cd_bc": (1.270, 1.618),
             "cd_ab": (0.900, 1.100)}


@dataclass(frozen=True)
class Pivot:
    index: int
    price: float
    kind: str                  # "high" | "low"

    @property
    def confirmed_at(self) -> int:
        return self.index + PIVOT_BARS


@dataclass(frozen=True)
class PatternSignal:
    pattern: str
    direction: str             # "long" | "short" (reversal direction)
    status: str                # "completed" | "forming"
    signal_index: int          # bar where the signal became knowable
    pivots: Dict[str, Pivot]
    ratios: Dict[str, float] = field(default_factory=dict)
    prz_low: Optional[float] = None
    prz_high: Optional[float] = None
    neckline: Optional[float] = None
    invalidation: Optional[float] = None
    target_price: Optional[float] = None
    target_r: float = TARGET_R
    max_bars: int = MAX_BARS
    entry_model: str = ENTRY_MODEL
    intake_id: str = INTAKE_ID
    live_effect: str = "none"

    def as_dict(self) -> dict:
        return {
            "intake_id": self.intake_id,
            "pattern": self.pattern,
            "direction": self.direction,
            "status": self.status,
            "signal_index": self.signal_index,
            "pivots": {k: {"index": p.index, "price": p.price,
                           "kind": p.kind,
                           "confirmed_at": p.confirmed_at}
                       for k, p in self.pivots.items()},
            "ratios": dict(self.ratios),
            "prz_low": self.prz_low,
            "prz_high": self.prz_high,
            "neckline": self.neckline,
            "invalidation": self.invalidation,
            "target_price": self.target_price,
            "target_r": self.target_r,
            "max_bars": self.max_bars,
            "entry_model": self.entry_model,
            "live_effect": self.live_effect,
        }


def confirmed_pivots(candles: Sequence[Candle]) -> List[Pivot]:
    """Alternating fractal pivots; each known PIVOT_BARS bars later."""
    raw: List[Pivot] = []
    n = len(candles)
    for i in range(PIVOT_BARS, n - PIVOT_BARS):
        window = candles[i - PIVOT_BARS:i + PIVOT_BARS + 1]
        bar = candles[i]
        is_high = all(bar.high > c.high for j, c in enumerate(window)
                      if j != PIVOT_BARS)
        is_low = all(bar.low < c.low for j, c in enumerate(window)
                     if j != PIVOT_BARS)
        if is_high and not is_low:
            raw.append(Pivot(i, bar.high, "high"))
        elif is_low and not is_high:
            raw.append(Pivot(i, bar.low, "low"))
    # Compress to alternating kinds, keeping the more extreme pivot.
    out: List[Pivot] = []
    for pivot in raw:
        if out and out[-1].kind == pivot.kind:
            prev = out[-1]
            if (pivot.kind == "high" and pivot.price > prev.price) or \
                    (pivot.kind == "low" and pivot.price < prev.price):
                out[-1] = pivot
        else:
            out.append(pivot)
    return out


def _in(value: float, band: Tuple[float, float]) -> bool:
    return band[0] <= value <= band[1]


def _harmonic_ratios(x: Pivot, a: Pivot, b: Pivot, c: Pivot,
                     d: Optional[Pivot]) -> Dict[str, float]:
    xa = abs(a.price - x.price)
    ab = abs(b.price - a.price)
    bc = abs(c.price - b.price)
    xc = abs(c.price - x.price)
    ratios = {"b": ab / xa if xa else 0.0,
              "c": bc / ab if ab else 0.0,
              "xc_xa": xc / xa if xa else 0.0}
    if d is not None:
        ratios["d"] = abs(d.price - a.price) / xa if xa else 0.0
        ratios["cd_xc"] = abs(d.price - c.price) / xc if xc else 0.0
        ratios["cd_bc"] = abs(d.price - c.price) / bc if bc else 0.0
    return ratios


def _prz(pattern: str, x: Pivot, a: Pivot, c: Pivot,
         bullish: bool) -> Tuple[float, float]:
    """Potential reversal zone for D from the sealed D band."""
    xa = abs(a.price - x.price)
    xc = abs(c.price - x.price)
    spec = HARMONIC_SPECS[pattern]
    if "d" in spec:
        lo_r, hi_r = spec["d"]
        # Bullish: D below A by d*XA.  Bearish: D above A.
        prices = [a.price - lo_r * xa, a.price - hi_r * xa] if bullish \
            else [a.price + lo_r * xa, a.price + hi_r * xa]
    else:
        lo_r, hi_r = spec["cd_xc"]
        prices = [c.price - lo_r * xc, c.price - hi_r * xc] if bullish \
            else [c.price + lo_r * xc, c.price + hi_r * xc]
    return min(prices), max(prices)


def _match_harmonic(pattern: str, ratios: Dict[str, float],
                    completed: bool) -> bool:
    spec = HARMONIC_SPECS[pattern]
    for key, band in spec.items():
        if key in ("d", "cd_xc") and not completed:
            continue
        if not _in(ratios.get(key, -1.0), band):
            return False
    return True


def detect_harmonics(candles: Sequence[Candle]) -> List[PatternSignal]:
    """Completed XABCD harmonics plus forming XABC PRZ projections."""
    pivots = confirmed_pivots(candles)
    signals: List[PatternSignal] = []
    seen = set()
    for end in range(3, len(pivots)):
        window = pivots[end - 3:end + 1]          # X A B C
        x, a, b, c = window
        bullish = x.kind == "low"                 # D will be a low
        direction = "long" if bullish else "short"
        d = pivots[end + 1] if end + 1 < len(pivots) else None
        completed = d is not None and d.kind == x.kind
        ratios = _harmonic_ratios(x, a, b, c, d if completed else None)
        for pattern in HARMONIC_SPECS:
            if completed and _match_harmonic(pattern, ratios, True):
                key = (pattern, d.index)
                if key in seen:
                    continue
                seen.add(key)
                prz_low, prz_high = _prz(pattern, x, a, c, bullish)
                xa = abs(a.price - x.price)
                invalidation = (prz_low - 0.1 * xa if bullish
                                else prz_high + 0.1 * xa)
                signals.append(PatternSignal(
                    pattern=pattern, direction=direction,
                    status="completed", signal_index=d.confirmed_at,
                    pivots={"X": x, "A": a, "B": b, "C": c, "D": d},
                    ratios={k: round(v, 4) for k, v in ratios.items()},
                    prz_low=prz_low, prz_high=prz_high,
                    invalidation=invalidation))
            elif not completed and end == len(pivots) - 1 and \
                    _match_harmonic(pattern, ratios, False):
                # Forming: XABC known, D projected into the PRZ.
                prz_low, prz_high = _prz(pattern, x, a, c, bullish)
                signals.append(PatternSignal(
                    pattern=pattern, direction=direction,
                    status="forming", signal_index=c.confirmed_at,
                    pivots={"X": x, "A": a, "B": b, "C": c},
                    ratios={k: round(v, 4) for k, v in ratios.items()},
                    prz_low=prz_low, prz_high=prz_high))
    signals.extend(_detect_abcd(pivots))
    return signals


def _detect_abcd(pivots: List[Pivot]) -> List[PatternSignal]:
    signals: List[PatternSignal] = []
    for end in range(3, len(pivots)):
        a, b, c, d = pivots[end - 3:end + 1]
        bullish = a.kind == "high"   # AB down, BC up, CD down to D low
        ab = abs(b.price - a.price)
        bc = abs(c.price - b.price)
        cd = abs(d.price - c.price)
        if not ab or not bc:
            continue
        ratios = {"c": bc / ab, "cd_bc": cd / bc, "cd_ab": cd / ab}
        if all(_in(ratios[k], band) for k, band in ABCD_SPEC.items()):
            prz_low, prz_high = sorted(
                [c.price - 0.9 * ab, c.price - 1.1 * ab]) if bullish \
                else sorted([c.price + 0.9 * ab, c.price + 1.1 * ab])
            signals.append(PatternSignal(
                pattern="abcd",
                direction="long" if bullish else "short",
                status="completed", signal_index=d.confirmed_at,
                pivots={"A": a, "B": b, "C": c, "D": d},
                ratios={k: round(v, 4) for k, v in ratios.items()},
                prz_low=prz_low, prz_high=prz_high,
                invalidation=(prz_low - 0.1 * ab if bullish
                              else prz_high + 0.1 * ab)))
    return signals


def detect_head_shoulders(candles: Sequence[Candle]
                          ) -> List[PatternSignal]:
    """Head-and-shoulders / inverse with neckline-break confirmation.

    Top: peak-trough-peak(head higher)-trough-peak, shoulders within
    25% of head height of each other; signal on the first close below
    the neckline (line through both troughs) after the right shoulder
    is confirmed.  Before the break the pattern is ``forming``.
    """
    pivots = confirmed_pivots(candles)
    signals: List[PatternSignal] = []
    for end in range(4, len(pivots)):
        ls, t1, head, t2, rs = pivots[end - 4:end + 1]
        top = ls.kind == "high"
        if top:
            if not (head.price > ls.price and head.price > rs.price):
                continue
            height = head.price - max(t1.price, t2.price)
            if height <= 0 or abs(ls.price - rs.price) > 0.25 * height:
                continue
            if rs.price <= max(t1.price, t2.price):
                continue
        else:
            if not (head.price < ls.price and head.price < rs.price):
                continue
            height = min(t1.price, t2.price) - head.price
            if height <= 0 or abs(ls.price - rs.price) > 0.25 * height:
                continue
            if rs.price >= min(t1.price, t2.price):
                continue
        # Neckline value at a bar index (line through t1, t2).
        def neckline_at(index: int, _t1=t1, _t2=t2) -> float:
            if _t2.index == _t1.index:
                return _t1.price
            slope = (_t2.price - _t1.price) / (_t2.index - _t1.index)
            return _t1.price + slope * (index - _t1.index)

        break_index: Optional[int] = None
        for i in range(rs.confirmed_at, len(candles)):
            close = candles[i].close
            if (top and close < neckline_at(i)) or \
                    (not top and close > neckline_at(i)):
                break_index = i
                break
        neck = neckline_at(break_index if break_index is not None
                           else rs.confirmed_at)
        target = neck - height if top else neck + height
        signals.append(PatternSignal(
            pattern="head_shoulders" if top else "inverse_head_shoulders",
            direction="short" if top else "long",
            status="completed" if break_index is not None else "forming",
            signal_index=(break_index if break_index is not None
                          else rs.confirmed_at),
            pivots={"LS": ls, "T1": t1, "HEAD": head, "T2": t2,
                    "RS": rs},
            ratios={"shoulder_diff_height":
                    round(abs(ls.price - rs.price) / height, 4)},
            neckline=neck,
            invalidation=rs.price,
            target_price=target))
    return signals


def detect_all(candles: Sequence[Candle]) -> List[PatternSignal]:
    return detect_harmonics(candles) + detect_head_shoulders(candles)
