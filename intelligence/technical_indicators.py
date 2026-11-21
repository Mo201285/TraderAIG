"""Deterministic, read-only technical indicators for canonical candle windows."""

from __future__ import annotations

from dataclasses import dataclass
import math
import statistics
from typing import Optional, Sequence

from core.contracts import Candle


@dataclass(frozen=True)
class MacdReading:
    line: float
    signal: float
    histogram: float


@dataclass(frozen=True)
class BollingerReading:
    middle: float
    upper: float
    lower: float
    bandwidth: Optional[float]
    percent_b: Optional[float]


@dataclass(frozen=True)
class StochasticReading:
    percent_k: float
    percent_d: float


@dataclass(frozen=True)
class TechnicalIndicators:
    as_of: Optional[float]
    rsi_14: Optional[float]
    macd_12_26_9: Optional[MacdReading]
    bollinger_20_2: Optional[BollingerReading]
    stochastic_14_3: Optional[StochasticReading]

    def as_dict(self) -> dict:
        def rounded(value: Optional[float]) -> Optional[float]:
            if value is None:
                return None
            if not math.isfinite(value):
                raise ValueError("technical indicator result is not finite")
            return round(value, 8)

        macd = self.macd_12_26_9
        bands = self.bollinger_20_2
        stochastic = self.stochastic_14_3
        return {
            "method": "technical_indicators_v1",
            "as_of": self.as_of,
            "periods": {
                "rsi": 14,
                "macd": [12, 26, 9],
                "bollinger": [20, 2],
                "stochastic": [14, 3],
            },
            "rsi_14": rounded(self.rsi_14),
            "macd_12_26_9": (
                {
                    "line": rounded(macd.line),
                    "signal": rounded(macd.signal),
                    "histogram": rounded(macd.histogram),
                }
                if macd is not None else None
            ),
            "bollinger_20_2": (
                {
                    "middle": rounded(bands.middle),
                    "upper": rounded(bands.upper),
                    "lower": rounded(bands.lower),
                    "bandwidth": rounded(bands.bandwidth),
                    "percent_b": rounded(bands.percent_b),
                }
                if bands is not None else None
            ),
            "stochastic_14_3": (
                {
                    "percent_k": rounded(stochastic.percent_k),
                    "percent_d": rounded(stochastic.percent_d),
                }
                if stochastic is not None else None
            ),
        }


def empty_technical_indicators() -> TechnicalIndicators:
    return TechnicalIndicators(None, None, None, None, None)


def _ema_series(values: Sequence[float], period: int) -> list[Optional[float]]:
    result: list[Optional[float]] = [None] * len(values)
    if period <= 0:
        raise ValueError("EMA period must be positive")
    if len(values) < period:
        return result

    current = math.fsum(values[:period]) / period
    result[period - 1] = current
    alpha = 2.0 / (period + 1)
    for index in range(period, len(values)):
        current = alpha * values[index] + (1.0 - alpha) * current
        result[index] = current
    return result


def _rsi(closes: Sequence[float], period: int = 14) -> Optional[float]:
    if len(closes) <= period:
        return None
    changes = [current - previous
               for previous, current in zip(closes, closes[1:])]
    average_gain = math.fsum(max(change, 0.0) for change in changes[:period]) / period
    average_loss = math.fsum(max(-change, 0.0) for change in changes[:period]) / period

    for change in changes[period:]:
        average_gain = (average_gain * (period - 1) + max(change, 0.0)) / period
        average_loss = (average_loss * (period - 1) + max(-change, 0.0)) / period

    if average_gain == 0.0 and average_loss == 0.0:
        return 50.0
    if average_loss == 0.0:
        return 100.0
    if average_gain == 0.0:
        return 0.0
    relative_strength = average_gain / average_loss
    return 100.0 - 100.0 / (1.0 + relative_strength)


def _macd(
    closes: Sequence[float],
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> Optional[MacdReading]:
    if fast_period <= 0 or slow_period <= fast_period or signal_period <= 0:
        raise ValueError("MACD periods must satisfy 0 < fast < slow and signal > 0")

    fast = _ema_series(closes, fast_period)
    slow = _ema_series(closes, slow_period)
    line_values = [
        fast_value - slow_value
        for fast_value, slow_value in zip(fast, slow)
        if fast_value is not None and slow_value is not None
    ]
    signal_values = _ema_series(line_values, signal_period)
    if not line_values or signal_values[-1] is None:
        return None
    line = line_values[-1]
    signal = signal_values[-1]
    return MacdReading(line, signal, line - signal)


def _bollinger(
    closes: Sequence[float],
    period: int = 20,
    deviations: float = 2.0,
) -> Optional[BollingerReading]:
    if period <= 0 or not math.isfinite(deviations) or deviations < 0:
        raise ValueError("Bollinger period must be positive and deviations non-negative")
    if len(closes) < period:
        return None

    window = closes[-period:]
    middle = math.fsum(window) / period
    standard_deviation = statistics.pstdev(window)
    upper = middle + deviations * standard_deviation
    lower = middle - deviations * standard_deviation
    width = upper - lower
    bandwidth = width / abs(middle) if middle != 0.0 else None
    percent_b = (closes[-1] - lower) / width if width > 0.0 else None
    return BollingerReading(middle, upper, lower, bandwidth, percent_b)


def _stochastic(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
    smooth: int = 3,
) -> Optional[StochasticReading]:
    if period <= 0 or smooth <= 0:
        raise ValueError("Stochastic periods must be positive")
    if len(closes) < period + smooth - 1:
        return None

    raw_values: list[Optional[float]] = []
    for index in range(period - 1, len(closes)):
        start = index - period + 1
        highest = max(highs[start:index + 1])
        lowest = min(lows[start:index + 1])
        span = highest - lowest
        raw_values.append(
            (closes[index] - lowest) / span * 100.0 if span > 0.0 else None
        )

    latest = raw_values[-1]
    latest_window = raw_values[-smooth:]
    if latest is None or any(value is None for value in latest_window):
        return None
    percent_d = math.fsum(value for value in latest_window if value is not None) / smooth
    return StochasticReading(latest, percent_d)


def compute_technical_indicators(
    candles: Sequence[Candle],
) -> TechnicalIndicators:
    """Compute standard close-based indicators without interpreting signals."""
    for candle in candles:
        if not all(math.isfinite(value) for value in
                   (candle.time, candle.open, candle.high, candle.low, candle.close)):
            raise ValueError("technical indicators require finite time and OHLC prices")
        if candle.high < candle.low:
            raise ValueError("candle high must not be below candle low")
        if not (candle.low <= candle.open <= candle.high and
                candle.low <= candle.close <= candle.high):
            raise ValueError("candle range must contain open and close")

    closes = [candle.close for candle in candles]
    highs = [candle.high for candle in candles]
    lows = [candle.low for candle in candles]
    return TechnicalIndicators(
        as_of=candles[-1].time if candles else None,
        rsi_14=_rsi(closes),
        macd_12_26_9=_macd(closes),
        bollinger_20_2=_bollinger(closes),
        stochastic_14_3=_stochastic(highs, lows, closes),
    )
