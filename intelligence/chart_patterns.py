"""Chart pattern overlays: coordinates + state, inferred from candles.

Display layer only.  Geometric structures mirror the Pattern Geometry
school's detection rules (12-bar window) but additionally emit the
anchor coordinates the chart needs to draw them; harmonic and
head-and-shoulders overlays come from the sealed research detectors in
``intelligence.harmonic_patterns``; the candlestick badge mirrors the
Price Action school's last-candle rules without its near-zone gating
(display names what the last candle is; it grants no authority).

Every overlay is an inference from the displayed candles -- not
observed orders, order-book depth or stop data.  ``live_effect`` is
``none``; nothing here feeds a school, clearance or execution.
"""
from __future__ import annotations

from statistics import median
from typing import Dict, List, Optional, Sequence

from core.contracts import Candle

# Harmonic / head-and-shoulders detections older than this many bars
# are history, not chart annotation.
RECENT_SIGNAL_BARS = 150
MAX_HARMONIC_OVERLAYS = 4

# Multi-timeframe projection: patterns are detected on the parent
# (higher) timeframe and their zones drawn on the selected smaller
# timeframe.  D1 has no higher chart timeframe available, named as
# such rather than invented.
HIGHER_TIMEFRAME = {
    "M1": "M5", "M5": "M15", "M15": "H1", "M30": "H4",
    "H1": "H4", "H4": "D1", "D1": None,
}


def higher_timeframe(timeframe: str):
    """Parent timeframe whose patterns project onto ``timeframe``."""
    return HIGHER_TIMEFRAME.get(str(timeframe).upper())


def _pt(candles: Sequence[Candle], index: int, price: float,
        label: str = "") -> Dict:
    return {"time": float(candles[index].time), "price": round(price, 5),
            "index": index, "label": label}


def _line(role: str, a: Dict, b: Dict) -> Dict:
    return {"role": role, "points": [
        {"time": a["time"], "price": a["price"]},
        {"time": b["time"], "price": b["price"]}]}


def _overlay(kind: str, family: str, direction: str, state: str,
             points: List[Dict], lines: List[Dict],
             zone: Optional[Dict] = None) -> Dict:
    return {"kind": kind, "family": family, "direction": direction,
            "state": state, "points": points, "lines": lines,
            "zone": zone, "inferred": True, "live_effect": "none"}


def _slope(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    return (values[-1] - values[0]) / max(1, len(values) - 1)


def _atr(candles: Sequence[Candle], period: int = 14) -> float:
    if len(candles) < 2:
        return 0.0
    trs = []
    for i in range(1, len(candles)):
        today, prev = candles[i], candles[i - 1]
        trs.append(max(today.high - today.low,
                       abs(today.high - prev.close),
                       abs(today.low - prev.close)))
    window = trs[-period:]
    return sum(window) / max(1, len(window))


def geometric_overlays(candles: Sequence[Candle]) -> List[Dict]:
    """Pattern Geometry structures with drawing coordinates.

    Detection thresholds intentionally match
    ``schools.pattern_geometry`` so the chart never draws a structure
    the school would not name.
    """
    n = len(candles)
    if n < 12:
        return []
    base = n - 12
    window = list(candles[-12:])
    price = candles[-1].close
    highs = [c.high for c in window]
    lows = [c.low for c in window]
    closes = [c.close for c in window]
    atr = _atr(candles)
    width = max(highs) - min(lows)
    tol = max(atr * 0.35, price * 0.0008)
    out: List[Dict] = []

    def wp(i: int, value: float, label: str = "") -> Dict:
        return _pt(candles, base + i, value, label)

    # Flags: impulse (pre window) then shallow counter-slope.
    pre = list(candles[-20:-12]) if n >= 20 else list(candles[:-12])
    pre_base = n - 12 - len(pre)
    if pre:
        pre_closes = [c.close for c in pre]
        pre_highs = [c.high for c in pre]
        pre_lows = [c.low for c in pre]
        pre_slope = _slope(pre_closes)
        win_slope = _slope(closes)
        impulse = abs(pre_closes[-1] - pre_closes[0])
        retrace = abs(closes[-1] - closes[0])
        retrace_ok = retrace <= max(atr * 2.0, impulse * 0.45)
        mid = (min(pre_lows) + max(pre_highs)) / 2
        pole_a = _pt(candles, pre_base, pre_closes[0], "pole")
        pole_b = _pt(candles, pre_base + len(pre) - 1, pre_closes[-1],
                     "pole")
        upper = _line("upper", wp(0, highs[0]), wp(11, highs[-1]))
        lower = _line("lower", wp(0, lows[0]), wp(11, lows[-1]))
        if pre_slope > 0 and win_slope < 0 and \
                abs(win_slope) < abs(pre_slope) * 0.5 and retrace_ok \
                and min(lows) >= mid:
            state = ("completed" if price > highs[-1] + _slope(highs)
                     else "broken" if price < mid else "forming")
            out.append(_overlay(
                "bull_flag", "geometric", "long", state,
                [pole_a, pole_b, wp(0, highs[0]), wp(11, lows[-1])],
                [_line("pole", pole_a, pole_b), upper, lower]))
        elif pre_slope < 0 and win_slope > 0 and \
                abs(win_slope) < abs(pre_slope) * 0.5 and retrace_ok \
                and max(highs) <= mid:
            state = ("completed" if price < lows[-1] + _slope(lows)
                     else "broken" if price > mid else "forming")
            out.append(_overlay(
                "bear_flag", "geometric", "short", state,
                [pole_a, pole_b, wp(0, lows[0]), wp(11, highs[-1])],
                [_line("pole", pole_a, pole_b), upper, lower]))

    # Triangles.
    flat_top = max(highs[-4:]) - min(highs[-4:]) <= tol
    rising_lows = _slope(lows[-6:]) > 0
    flat_bottom = max(lows[-4:]) - min(lows[-4:]) <= tol
    falling_highs = _slope(highs[-6:]) < 0
    if flat_top and rising_lows:
        top = max(highs[-4:])
        rise_a, rise_b = wp(6, lows[6]), wp(11, lows[11])
        prior_top = max(highs[-4:-1])
        rise_at_end = lows[6] + _slope(lows[6:11]) * 5
        state = ("completed" if price > prior_top else
                 "broken" if price < rise_at_end else "forming")
        out.append(_overlay(
            "ascending_triangle", "geometric", "long", state,
            [wp(6, top), wp(11, top), rise_a, rise_b],
            [_line("resistance", wp(6, top), wp(11, top)),
             _line("support", rise_a, rise_b)]))
    if flat_bottom and falling_highs:
        bottom = min(lows[-4:])
        fall_a, fall_b = wp(6, highs[6]), wp(11, highs[11])
        prior_bottom = min(lows[-4:-1])
        fall_at_end = highs[6] + _slope(highs[6:11]) * 5
        state = ("completed" if price < prior_bottom else
                 "broken" if price > fall_at_end else "forming")
        out.append(_overlay(
            "descending_triangle", "geometric", "short", state,
            [wp(6, bottom), wp(11, bottom), fall_a, fall_b],
            [_line("support", wp(6, bottom), wp(11, bottom)),
             _line("resistance", fall_a, fall_b)]))

    # Double top / bottom.
    if len(highs) >= 8:
        i1 = max(range(6), key=lambda i: highs[i])
        i2 = 6 + max(range(6), key=lambda i: highs[6 + i])
        j1 = min(range(6), key=lambda i: lows[i])
        j2 = 6 + min(range(6), key=lambda i: lows[6 + i])
        neck_top = min(closes[4:8])
        neck_bottom = max(closes[4:8])
        if abs(highs[i1] - highs[i2]) <= tol and price < neck_top:
            state = "broken" if price > max(highs[i1], highs[i2]) \
                else "completed"
            out.append(_overlay(
                "double_top", "geometric", "short", state,
                [wp(i1, highs[i1], "peak"), wp(i2, highs[i2], "peak")],
                [_line("neckline", wp(i1, neck_top), wp(11, neck_top)),
                 _line("peaks", wp(i1, highs[i1]), wp(i2, highs[i2]))]))
        if abs(lows[j1] - lows[j2]) <= tol and price > neck_bottom:
            state = "broken" if price < min(lows[j1], lows[j2]) \
                else "completed"
            out.append(_overlay(
                "double_bottom", "geometric", "long", state,
                [wp(j1, lows[j1], "trough"), wp(j2, lows[j2], "trough")],
                [_line("neckline", wp(j1, neck_bottom),
                       wp(11, neck_bottom)),
                 _line("troughs", wp(j1, lows[j1]), wp(j2, lows[j2]))]))

    # Wedges.
    hi_slope, lo_slope = _slope(highs), _slope(lows)
    first_rng = max(c.high for c in window[:6]) - \
        min(c.low for c in window[:6])
    second_rng = max(c.high for c in window[6:]) - \
        min(c.low for c in window[6:])
    compressing = second_rng < first_rng * 0.85 if first_rng > 0 else False
    upper = _line("upper", wp(0, highs[0]), wp(11, highs[11]))
    lower = _line("lower", wp(0, lows[0]), wp(11, lows[11]))
    if compressing and hi_slope > 0 and lo_slope > 0:
        lower_at_end = lows[0] + _slope(lows[:11]) * 11
        upper_at_end = highs[0] + _slope(highs[:11]) * 11
        state = ("completed" if price < lower_at_end else
                 "broken" if price > upper_at_end else "forming")
        out.append(_overlay(
            "rising_wedge", "geometric", "short", state,
            [wp(0, highs[0]), wp(11, highs[11]),
             wp(0, lows[0]), wp(11, lows[11])], [upper, lower]))
    if compressing and hi_slope < 0 and lo_slope < 0:
        lower_at_end = lows[0] + _slope(lows[:11]) * 11
        upper_at_end = highs[0] + _slope(highs[:11]) * 11
        state = ("completed" if price > upper_at_end else
                 "broken" if price < lower_at_end else "forming")
        out.append(_overlay(
            "falling_wedge", "geometric", "long", state,
            [wp(0, highs[0]), wp(11, highs[11]),
             wp(0, lows[0]), wp(11, lows[11])], [upper, lower]))

    # Rectangle range.
    med_range = median([c.range for c in window if c.range > 0]) or 1e-9
    if width <= med_range * 3.2:
        top, bottom = max(highs), min(lows)
        prior_top = max(highs[:-1])
        prior_bottom = min(lows[:-1])
        state = ("forming" if prior_bottom <= price <= prior_top
                 else "broken")
        out.append(_overlay(
            "rectangle_range", "geometric", "flat", state,
            [wp(0, top), wp(11, top), wp(0, bottom), wp(11, bottom)],
            [_line("upper", wp(0, top), wp(11, top)),
             _line("lower", wp(0, bottom), wp(11, bottom))],
            zone={"top": round(top, 5), "bottom": round(bottom, 5),
                  "role": "range"}))
    return out


def harmonic_overlays(candles: Sequence[Candle]) -> List[Dict]:
    """Recent harmonic + head-and-shoulders detections as overlays."""
    from intelligence.harmonic_patterns import detect_all

    n = len(candles)
    if n < 12:
        return []
    price = candles[-1].close
    signals = [s for s in detect_all(candles)
               if s.signal_index >= n - RECENT_SIGNAL_BARS]
    # Forming first (still actionable as annotation), then newest.
    signals.sort(key=lambda s: (s.status != "forming", -s.signal_index))
    out: List[Dict] = []
    seen = set()
    for sig in signals:
        key = (sig.pattern,
               tuple(p.index for p in sig.pivots.values()))
        if key in seen:
            continue
        seen.add(key)
        points = [_pt(candles, p.index, p.price, label)
                  for label, p in sig.pivots.items()
                  if p.index < n]
        lines = [_line("leg", points[i], points[i + 1])
                 for i in range(len(points) - 1)]
        zone = None
        if sig.prz_low is not None and sig.prz_high is not None:
            zone = {"top": round(sig.prz_high, 5),
                    "bottom": round(sig.prz_low, 5), "role": "prz"}
        state = sig.status
        if sig.pattern in ("head_shoulders", "inverse_head_shoulders"):
            family = "head_shoulders"
            t1, t2 = sig.pivots["T1"], sig.pivots["T2"]
            if t2.index != t1.index:
                slope = (t2.price - t1.price) / (t2.index - t1.index)
                neck_last = t1.price + slope * (n - 1 - t1.index)
            else:
                neck_last = t1.price
            lines.append(_line(
                "neckline", _pt(candles, t1.index, t1.price, "neckline"),
                _pt(candles, n - 1, neck_last, "neckline")))
            head = sig.pivots["HEAD"]
            if state == "forming" and (
                    (sig.direction == "short" and price > head.price)
                    or (sig.direction == "long" and price < head.price)):
                state = "broken"
            elif state == "completed" and (
                    (sig.direction == "short" and price > neck_last)
                    or (sig.direction == "long" and price < neck_last)):
                state = "broken"
        else:
            family = "harmonic"
            if sig.invalidation is not None and (
                    (sig.direction == "long" and price < sig.invalidation)
                    or (sig.direction == "short"
                        and price > sig.invalidation)):
                state = "broken"
        out.append(_overlay(sig.pattern, family, sig.direction, state,
                            points, lines, zone=zone))
        if len(out) >= MAX_HARMONIC_OVERLAYS:
            break
    return out


def candlestick_badge(candles: Sequence[Candle]) -> Dict:
    """Last-candle pattern names (Price Action rules, display only)."""
    if len(candles) < 2:
        return {"patterns": [], "index": None, "time": None,
                "inferred": True, "live_effect": "none"}
    patterns: List[Dict] = []
    last, prev = candles[-1], candles[-2]
    body = max(last.body, 1e-9)
    mid = (last.open + last.close) / 2.0
    if last.upper_wick >= 2 * body and last.close <= mid:
        patterns.append({"kind": "pin_bar", "direction": "short"})
    elif last.lower_wick >= 2 * body and last.close >= mid:
        patterns.append({"kind": "pin_bar", "direction": "long"})
    if last.is_bullish and last.close > prev.high and \
            last.open < prev.low:
        patterns.append({"kind": "bullish_engulfing",
                         "direction": "long"})
    elif not last.is_bullish and last.close < prev.low and \
            last.open > prev.high:
        patterns.append({"kind": "bearish_engulfing",
                         "direction": "short"})
    if last.high <= prev.high and last.low >= prev.low:
        patterns.append({"kind": "inside_bar", "direction": "flat"})
    if body < 0.25 * last.range and last.range > 0:
        patterns.append({"kind": "doji", "direction": "flat"})
    if len(candles) >= 12:
        recent = [c.range for c in candles[-5:] if c.range > 0]
        prior = [c.range for c in candles[-12:-5] if c.range > 0]
        if recent and prior and \
                sum(recent) / len(recent) < 0.5 * sum(prior) / len(prior):
            patterns.append({"kind": "compression_to_expansion",
                             "direction": "flat"})
    return {"patterns": patterns, "index": len(candles) - 1,
            "time": float(last.time), "inferred": True,
            "live_effect": "none"}


def build_chart_patterns(candles: Sequence[Candle]) -> Dict:
    """All chart overlays for one candle window."""
    return {
        "patterns": geometric_overlays(candles)
        + harmonic_overlays(candles),
        "candlestick": candlestick_badge(candles),
        "inferred": True,
        "live_effect": "none",
    }


def project_patterns(overlays: Sequence[Dict], source_timeframe: str,
                     target_timeframe: str,
                     target_candles: Sequence[Candle]) -> List[Dict]:
    """Project higher-timeframe overlays onto a smaller timeframe.

    Coordinates keep their original times/prices (the pattern was
    detected on the higher timeframe); each overlay gains its source
    timeframe, a pattern zone (its own PRZ/range zone, else the
    bounding prices of its anchors), the visible span clamped to the
    smaller-timeframe window, and where the latest smaller-timeframe
    close sits relative to that zone.  Inferred throughout.
    """
    if not target_candles:
        return []
    first_time = float(target_candles[0].time)
    last_time = float(target_candles[-1].time)
    last_close = float(target_candles[-1].close)
    out: List[Dict] = []
    for overlay in overlays:
        prices = [float(pt["price"]) for pt in overlay.get("points", [])]
        times = [float(pt["time"]) for pt in overlay.get("points", [])]
        for line in overlay.get("lines", []):
            prices += [float(pt["price"]) for pt in line.get("points", [])]
            times += [float(pt["time"]) for pt in line.get("points", [])]
        if not prices or not times:
            continue
        zone = overlay.get("zone")
        if zone:
            top, bottom = float(zone["top"]), float(zone["bottom"])
            role = str(zone.get("role") or "pattern_zone")
        else:
            top, bottom = max(prices), min(prices)
            role = "pattern_zone"
        if top < bottom:
            top, bottom = bottom, top
        relation = ("inside_zone" if bottom <= last_close <= top
                    else "above_zone" if last_close > top
                    else "below_zone")
        distance = (0.0 if relation == "inside_zone"
                    else last_close - top if relation == "above_zone"
                    else bottom - last_close)
        projected = dict(overlay)
        projected["source_timeframe"] = source_timeframe
        projected["projected_to_timeframe"] = target_timeframe
        projected["zone"] = {"top": round(top, 5),
                             "bottom": round(bottom, 5), "role": role}
        projected["projection"] = {
            "source_timeframe": source_timeframe,
            "target_timeframe": target_timeframe,
            "zone_top": round(top, 5), "zone_bottom": round(bottom, 5),
            "zone_role": role,
            "pattern_start_time": min(times),
            "pattern_end_time": max(times),
            "visible_start_time": max(min(times), first_time),
            "visible_end_time": last_time,
            "price_relation": relation,
            "distance_to_zone": round(distance, 5),
            "inferred": True, "live_effect": "none",
        }
        out.append(projected)
    return out


def build_mtf_chart_patterns(candles: Sequence[Candle], timeframe: str,
                             higher_candles: Sequence[Candle] = (),
                             higher_provenance: Optional[Dict] = None
                             ) -> Dict:
    """Current-timeframe patterns plus higher-timeframe projections."""
    current = build_chart_patterns(candles)
    for overlay in current["patterns"]:
        overlay["source_timeframe"] = timeframe
        overlay["projected_to_timeframe"] = None
    parent = higher_timeframe(timeframe)
    higher_block = {
        "timeframe": parent, "patterns": [],
        "provenance": higher_provenance,
        "unavailable_reason": None,
        "inferred": True, "live_effect": "none",
    }
    if parent is None:
        higher_block["unavailable_reason"] = "no_higher_timeframe"
    elif not higher_candles:
        higher_block["unavailable_reason"] = "higher_timeframe_no_candles"
    else:
        detected = (geometric_overlays(higher_candles)
                    + harmonic_overlays(higher_candles))
        higher_block["patterns"] = project_patterns(
            detected, parent, timeframe, candles)
    return {
        "patterns": current["patterns"] + higher_block["patterns"],
        "current_timeframe": timeframe,
        "current_timeframe_patterns": current["patterns"],
        "higher_timeframe": higher_block,
        "candlestick": current["candlestick"],
        "inferred": True,
        "live_effect": "none",
    }
