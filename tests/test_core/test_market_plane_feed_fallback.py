"""Tests for the market plane's ranked-feed fallback (unified market data).

When the highest-ranked feed fails, the plane tries the next one, and the
fallback publish visibly re-owns the window: the window's source is always
the feed whose bars it actually holds. No network is involved.
"""
import unittest

from core.contracts import Candle
from core.market_plane import MarketPlane, current_bar_start


def _candle(symbol, timeframe, close, minutes_ago=0):
    return Candle(
        symbol=symbol, timeframe=timeframe,
        time=current_bar_start(timeframe) - 60.0 * minutes_ago,
        open=close, high=close, low=close, close=close,
        volume=10.0, tick_volume=10.0,
    )


class _FakeFetcher:
    def __init__(self, bars=None, error=None):
        self._bars = bars or []
        self._error = error
        self.calls = []

    def __call__(self, symbol, timeframe, count):
        self.calls.append((symbol, timeframe, count))
        if self._error is not None:
            raise self._error
        return list(self._bars)


class TestMarketPlaneFeedFallback(unittest.TestCase):
    def _plane_with(self, primary, fallback):
        plane = MarketPlane(min_pull_interval=0.0)
        plane.register_feed("twelvedata", primary)
        plane.register_feed("mt5", fallback)
        return plane

    def test_falls_back_to_next_feed_and_reowns_honestly(self):
        primary = _FakeFetcher(error=RuntimeError("boom"))
        fallback = _FakeFetcher(bars=[_candle("EURUSD", "M1", 1.1000)])
        plane = self._plane_with(primary, fallback)
        read = plane.read("EURUSD", "M1", 2)
        self.assertEqual(len(read.candles), 1)
        self.assertEqual(read.candles[0].close, 1.1000)
        win = plane.window("EURUSD", "M1")
        self.assertEqual(win.source, "mt5")
        self.assertTrue(any("twelvedata" in err for err in win.errors))
        self.assertEqual(len(primary.calls), 1)
        self.assertEqual(len(fallback.calls), 1)

    def test_falls_back_to_cex_when_both_higher_feeds_fail(self):
        primary = _FakeFetcher(error=RuntimeError("twelvedata down"))
        middle = _FakeFetcher(error=RuntimeError("mt5 down"))
        third = _FakeFetcher(bars=[_candle("BTCUSD", "M1", 50000.0)])
        plane = MarketPlane(min_pull_interval=0.0)
        plane.register_feed("twelvedata", primary)
        plane.register_feed("mt5", middle)
        plane.register_feed("cex", third)
        read = plane.read("BTCUSD", "M1", 2)
        self.assertEqual(len(read.candles), 1)
        self.assertEqual(read.candles[0].close, 50000.0)
        win = plane.window("BTCUSD", "M1")
        self.assertEqual(win.source, "cex")
        self.assertTrue(any("twelvedata" in err for err in win.errors))
        self.assertTrue(any("mt5" in err for err in win.errors))
        self.assertEqual(len(primary.calls), 1)
        self.assertEqual(len(middle.calls), 1)
        self.assertEqual(len(third.calls), 1)

    def test_stays_with_fallback_until_restart(self):
        primary = _FakeFetcher(error=RuntimeError("boom"))
        fallback = _FakeFetcher(bars=[_candle("EURUSD", "M1", 1.1000)])
        plane = self._plane_with(primary, fallback)
        plane.read("EURUSD", "M1", 2)
        # The primary recovers — but the window is mt5-owned now, so the
        # owner is tried first and the window stays honestly mt5.
        primary._error = None
        primary._bars = [_candle("EURUSD", "M1", 1.2000)]
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        win = plane.window("EURUSD", "M1")
        self.assertEqual(win.source, "mt5")
        self.assertEqual(win.bars[-1].close, 1.1000)
        # A restart (a fresh plane) re-pulls from the highest-ranked feed.
        fresh = self._plane_with(primary, fallback)
        fresh.read("EURUSD", "M1", 2)
        self.assertEqual(fresh.window("EURUSD", "M1").source, "twelvedata")
        self.assertEqual(fresh.window("EURUSD", "M1").bars[-1].close, 1.2000)

    def test_no_fallback_when_primary_succeeds(self):
        primary = _FakeFetcher(bars=[_candle("EURUSD", "M1", 1.1000)])
        fallback = _FakeFetcher(bars=[_candle("EURUSD", "M1", 9.9999)])
        plane = self._plane_with(primary, fallback)
        read = plane.read("EURUSD", "M1", 2)
        self.assertEqual(read.candles[0].close, 1.1000)
        self.assertEqual(plane.window("EURUSD", "M1").source, "twelvedata")
        self.assertEqual(fallback.calls, [])

    def test_lower_ranked_publish_is_still_shadowed_outside_a_pull(self):
        plane = MarketPlane(min_pull_interval=0.0)
        plane.publish_candles(
            "EURUSD", "M1", [_candle("EURUSD", "M1", 1.1000)],
            source="twelvedata",
        )
        shadowed = plane.publish_candles(
            "EURUSD", "M1", [_candle("EURUSD", "M1", 9.9999)],
            source="mt5",
        )
        self.assertIsNone(shadowed)
        win = plane.window("EURUSD", "M1")
        self.assertEqual(win.source, "twelvedata")
        self.assertEqual(win.bars[-1].close, 1.1000)
        self.assertEqual(len(win.shadowed), 1)


if __name__ == "__main__":
    unittest.main()
