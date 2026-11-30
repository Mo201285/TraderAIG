"""Chart analysis module tests (research evidence, read-only).

All Twelve Data calls are mocked: no live key and no network are needed.
The fake client below is a test fixture.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from operations.twelvedata_client import TwelveDataError
from research.chart_analysis import (
    ChartAnalysisError,
    analyze_pair,
    analyze_provider_universe,
)


def _bars_from_closes(closes):
    """Chronological bars (oldest first) from a close series."""
    bars = []
    for i, close in enumerate(closes):
        bars.append({
            "datetime": "2026-11-%02d" % (i + 1) if i < 30 else "2026-12-%02d" % (i - 29),
            "open": close, "high": close + 0.001,
            "low": close - 0.001, "close": close, "volume": 100,
        })
    return bars


class FakeClient:
    """Fake Twelve Data client: newest-first bars + RSI rows, or a failure."""

    def __init__(self, closes, rsi_values, fail_with=None):
        self._bars = list(reversed(_bars_from_closes(closes)))
        self._rsi = [
            {"datetime": b["datetime"], "rsi": value}
            for b, value in zip(self._bars, reversed(rsi_values))
        ]
        self._fail_with = fail_with

    def time_series(self, symbol, interval="1day", outputsize=30):
        if self._fail_with is not None:
            raise self._fail_with
        return self._bars[:outputsize]

    def rsi(self, symbol, interval="1day", time_period=14, outputsize=30):
        if self._fail_with is not None:
            raise self._fail_with
        return self._rsi[:outputsize]


def _rising_closes(n=60, start=1.00, step=0.01):
    return [round(start + i * step, 6) for i in range(n)]


def _falling_closes(n=60, start=1.59, step=0.01):
    return [round(start - i * step, 6) for i in range(n)]


def _flat_tail_closes(n=60):
    rising = [round(1.00 + i * 0.01, 6) for i in range(40)]
    return rising + [1.39] * 20


def test_uptrend_detected():
    closes = _rising_closes()
    client = FakeClient(closes, [55.0] * 60)
    out = analyze_pair("EURUSD", client=client)
    assert out["symbol"] == "EURUSD"
    assert out["source"] == "twelvedata"
    assert out["bars"] == 60
    assert out["trend"]["direction"] == "up"
    assert out["trend"]["strength_atr"] > 0
    assert out["trend"]["sma20"] is not None
    assert out["trend"]["sma50"] is not None
    assert out["close"] == closes[-1]


def test_downtrend_detected():
    closes = _falling_closes()
    client = FakeClient(closes, [45.0] * 60)
    out = analyze_pair("EURUSD", client=client)
    assert out["trend"]["direction"] == "down"


def test_sideways_when_close_equals_sma20():
    closes = _flat_tail_closes()
    client = FakeClient(closes, [50.0] * 60)
    out = analyze_pair("EURUSD", client=client)
    assert out["trend"]["direction"] == "sideways"


def test_support_resistance_from_recent_window():
    closes = _rising_closes()
    client = FakeClient(closes, [55.0] * 60)
    out = analyze_pair("EURUSD", client=client)
    sr = out["support_resistance"]
    # Last 20 bars: closes 1.40..1.59, lows are close - 0.001.
    assert sr["support"] == round(1.40 - 0.001, 6)
    assert sr["resistance"] == round(1.59 + 0.001, 6)
    assert sr["support_distance_atr"] > 0
    assert sr["resistance_distance_atr"] > 0


def test_volatility_atr_is_constant_range_on_flat_series():
    closes = [1.0] * 60
    client = FakeClient(closes, [50.0] * 60)
    out = analyze_pair("EURUSD", client=client)
    # Every bar: high-low 0.002, |high-prev| and |low-prev| 0.001.
    assert out["volatility"]["atr"] == 0.002
    assert out["volatility"]["atr_pct"] == round(0.002 / 1.0 * 100.0, 4)


def test_momentum_rsi_zones_and_direction():
    closes = _rising_closes()
    rising_rsi = [50.0 + i * 0.5 for i in range(60)]
    client = FakeClient(closes, rising_rsi)
    out = analyze_pair("EURUSD", client=client)
    assert out["momentum"]["rsi"] == round(50.0 + 59 * 0.5, 2)
    assert out["momentum"]["zone"] == "overbought"
    assert out["momentum"]["direction"] == "rising"

    client = FakeClient(closes, [25.0] * 60)
    out = analyze_pair("EURUSD", client=client)
    assert out["momentum"]["zone"] == "oversold"
    assert out["momentum"]["direction"] == "flat"

    client = FakeClient(closes, [55.0] * 60)
    out = analyze_pair("EURUSD", client=client)
    assert out["momentum"]["zone"] == "neutral"


def test_too_few_bars_is_an_error_not_invented_data():
    closes = _rising_closes(n=10)
    client = FakeClient(closes, [55.0] * 10)
    with pytest.raises(ChartAnalysisError, match="at least 30 bars"):
        analyze_pair("EURUSD", client=client)


def test_api_failure_is_an_error_not_invented_data():
    client = FakeClient([], [], fail_with=TwelveDataError("no key"))
    with pytest.raises(ChartAnalysisError, match="failed"):
        analyze_pair("EURUSD", client=client)


def test_empty_series_is_an_error():
    client = FakeClient([], [])
    with pytest.raises(ChartAnalysisError, match="no bars"):
        analyze_pair("EURUSD", client=client)


def test_universe_skips_a_failing_pair_and_reports_it():
    from operations.pairs_provider import provider_symbols

    universe = provider_symbols()
    assert universe, "provider universe must not be empty for this test"
    failing = universe[0]

    class SelectiveClient(FakeClient):
        def time_series(self, symbol, interval="1day", outputsize=30):
            if symbol == failing:
                raise TwelveDataError("boom")
            return super().time_series(symbol, interval, outputsize)

    client = SelectiveClient(_rising_closes(), [55.0] * 60)
    out = analyze_provider_universe(client=client)
    assert out["pairs"][failing] == {"error": "chart analysis for %s failed: boom" % failing}
    for sym in universe[1:]:
        assert out["pairs"][sym]["trend"]["direction"] == "up"
