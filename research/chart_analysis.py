"""Chart analysis for research (pairs-provider bundle §5.6a).

For one pair from the fixed pairs provider, fetch OHLCV + RSI from Twelve
Data and produce a structured, evidence-only analysis: trend, support /
resistance, momentum, volatility. The output feeds the research loop
(strategy generation and testing); it never trades, never binds a
strategy, and never promotes anything.

Data provenance: OHLCV bars and RSI come from Twelve Data; SMA20/SMA50
and ATR are derived locally from those bars, so the analysis is
reproducible from the same fetched series. No value is ever invented:
a missing key, an API error, an empty series, or too few bars raises
``ChartAnalysisError`` and the caller records the pair as failed.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

log = logging.getLogger(__name__)

#: Minimum bars needed for a full analysis (RSI14 + SMA20 + ATR14).
MIN_BARS = 30

#: RSI zones.
RSI_OVERBOUGHT = 70.0
RSI_OVERSOLD = 30.0

#: Bars used for the support / resistance window.
SR_WINDOW = 20

#: Bars used for the ATR look-back.
ATR_PERIOD = 14


class ChartAnalysisError(RuntimeError):
    """Chart analysis failed: no data, too few bars, or an API error."""


def _sma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def _true_range(bars: List[dict], index: int) -> float:
    bar = bars[index]
    high = float(bar["high"])
    low = float(bar["low"])
    if index == 0:
        return high - low
    prev_close = float(bars[index - 1]["close"])
    return max(high - low, abs(high - prev_close), abs(low - prev_close))


def _atr(bars: List[dict], period: int = ATR_PERIOD) -> float:
    """Mean true range over the last ``period`` bars."""
    if len(bars) < 2:
        return 0.0
    start = max(1, len(bars) - period)
    ranges = [_true_range(bars, i) for i in range(start, len(bars))]
    return sum(ranges) / len(ranges) if ranges else 0.0


def _trend(closes: List[float], atr: float) -> Dict[str, object]:
    """Trend from close vs SMA20 and SMA20 vs SMA50 (when available)."""
    sma20 = _sma(closes, 20)
    sma50 = _sma(closes, 50)
    close = closes[-1]
    if sma20 is None:
        return {"direction": "insufficient_data", "strength_atr": 0.0,
                "sma20": None, "sma50": sma50}
    if sma50 is None:
        direction = "up" if close > sma20 else ("down" if close < sma20 else "sideways")
    elif close > sma20 and sma20 > sma50:
        direction = "up"
    elif close < sma20 and sma20 < sma50:
        direction = "down"
    else:
        direction = "sideways"
    strength = abs(close - sma20) / atr if atr > 0 else 0.0
    return {"direction": direction, "strength_atr": round(strength, 4),
            "sma20": round(sma20, 6), "sma50": (round(sma50, 6) if sma50 is not None else None)}


def _support_resistance(bars: List[dict], atr: float) -> Dict[str, object]:
    """Support / resistance from the recent window's extremes."""
    window = bars[-SR_WINDOW:]
    support = min(float(b["low"]) for b in window)
    resistance = max(float(b["high"]) for b in window)
    close = float(bars[-1]["close"])
    return {
        "support": round(support, 6),
        "resistance": round(resistance, 6),
        "support_distance_atr": round((close - support) / atr, 4) if atr > 0 else 0.0,
        "resistance_distance_atr": round((resistance - close) / atr, 4) if atr > 0 else 0.0,
    }


def _momentum(rsi_rows: List[dict]) -> Dict[str, object]:
    """Momentum from the latest RSI value and its recent direction."""
    values = [float(r["rsi"]) for r in rsi_rows if r.get("rsi") is not None]
    if not values:
        return {"rsi": None, "zone": "unknown", "direction": "unknown"}
    latest = values[-1]
    if latest > RSI_OVERBOUGHT:
        zone = "overbought"
    elif latest < RSI_OVERSOLD:
        zone = "oversold"
    else:
        zone = "neutral"
    if len(values) >= 6:
        delta = values[-1] - values[-6]
        direction = "rising" if delta > 1.0 else ("falling" if delta < -1.0 else "flat")
    else:
        direction = "unknown"
    return {"rsi": round(latest, 2), "zone": zone, "direction": direction}


def analyze_pair(symbol: str, interval: str = "1day", bars: int = 100,
                 client=None) -> Dict[str, object]:
    """Structured chart analysis for one provider pair.

    ``symbol`` is the provider's symbol (``EURUSD``); ``interval`` is a
    Twelve Data interval (default ``1day``); ``bars`` is how many bars to
    fetch (1..5000). ``client`` is a ``TwelveDataClient`` and exists only
    so tests can inject a fake transport; production code never passes it.

    Returns a dict with trend, support/resistance, momentum and
    volatility. Raises ``ChartAnalysisError`` on any missing or
    insufficient data -- never returns invented values.
    """
    from operations.twelvedata_client import TwelveDataClient, TwelveDataError

    sym = str(symbol or "").strip().upper()
    if not sym:
        raise ChartAnalysisError("chart analysis needs a symbol")
    use_client = client if client is not None else TwelveDataClient()
    try:
        raw_bars = use_client.time_series(sym, interval=interval, outputsize=bars)
        rsi_rows = use_client.rsi(sym, interval=interval, time_period=14,
                                  outputsize=bars)
    except TwelveDataError as exc:
        raise ChartAnalysisError(
            "chart analysis for %s failed: %s" % (sym, exc)) from exc
    if not raw_bars:
        raise ChartAnalysisError("Twelve Data returned no bars for %s" % sym)
    # Twelve Data returns newest-first; analysis wants chronological order.
    ordered = list(reversed(raw_bars))
    if len(ordered) < MIN_BARS:
        raise ChartAnalysisError(
            "chart analysis for %s needs at least %d bars, got %d"
            % (sym, MIN_BARS, len(ordered)))
    closes = [float(b["close"]) for b in ordered]
    atr = _atr(ordered)
    close = closes[-1]
    return {
        "symbol": sym,
        "interval": interval,
        "source": "twelvedata",
        "as_of": str(ordered[-1].get("datetime")),
        "bars": len(ordered),
        "close": round(close, 6),
        "trend": _trend(closes, atr),
        "support_resistance": _support_resistance(ordered, atr),
        "momentum": _momentum(list(reversed(rsi_rows))),
        "volatility": {
            "atr": round(atr, 6),
            "atr_pct": round(atr / close * 100.0, 4) if close else 0.0,
        },
    }


def analyze_provider_universe(interval: str = "1day", bars: int = 100,
                              client=None) -> Dict[str, object]:
    """Chart analysis for every pair in the fixed pairs provider.

    One failed pair is recorded as ``{"error": ...}`` and never aborts
    the others. The result is evidence for the research loop, never a
    trading signal.
    """
    from operations.pairs_provider import provider_symbols

    results: Dict[str, object] = {}
    for sym in provider_symbols():
        try:
            results[sym] = analyze_pair(sym, interval=interval, bars=bars,
                                        client=client)
        except ChartAnalysisError as exc:
            log.warning("chart analysis skipped %s: %s", sym, exc)
            results[sym] = {"error": str(exc)}
    return {"interval": interval, "bars": bars, "pairs": results}
