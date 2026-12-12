"""Tests for the market plane's ranked-feed fallback (unified market data).

When the highest-ranked feed fails, the plane tries the next one, and the
fallback publish visibly re-owns the window: the window's source is always
the feed whose bars it actually holds.

Old behaviour being regressed against (2026-12-12): the fallback was
sticky and silent -- once a transient cloud failure re-owned a window to
venue bars, the owner-first pull never retried the highest-ranked feed,
so the window stayed on venue bars until a restart, no log line named
the re-own, and engine status kept reporting the configured source. The
fallback now expires: the window probes the highest-ranked feed on a
retry interval and returns after consecutive successful probes, every
re-own is logged, and the actual owner is exposed. No network involved.
"""
import logging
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
    def _plane_with(self, primary, fallback, **kwargs):
        kwargs.setdefault("fallback_retry_interval", 0.0)
        plane = MarketPlane(min_pull_interval=0.0, **kwargs)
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
        # The fallback is recorded, not silent: what it fell back from
        # is on the window and in the snapshot/status surface.
        self.assertEqual(win.fallback_from, "twelvedata")
        self.assertEqual(
            plane.window_sources(["EURUSD"], ["M1"]),
            {"EURUSD/M1": "mt5"})
        snap_win = plane.snapshot()["windows"][0]
        self.assertEqual(snap_win["source"], "mt5")
        self.assertEqual(snap_win["fallback_from"], "twelvedata")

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

    def test_fallback_expires_and_returns_without_restart(self):
        # Replaces test_stays_with_fallback_until_restart, which pinned
        # the old sticky behaviour: the primary recovering changed
        # nothing until a restart. Now the fallback expires.
        primary = _FakeFetcher(error=RuntimeError("boom"))
        fallback = _FakeFetcher(bars=[_candle("EURUSD", "M1", 1.1000)])
        plane = self._plane_with(primary, fallback)
        plane.read("EURUSD", "M1", 2)
        self.assertEqual(plane.window("EURUSD", "M1").source, "mt5")

        # The primary recovers. One successful probe is not yet proof
        # of recovery: the window stays honestly mt5.
        primary._error = None
        primary._bars = [_candle("EURUSD", "M1", 1.2000)]
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        win = plane.window("EURUSD", "M1")
        self.assertEqual(win.source, "mt5")
        self.assertEqual(win.bars[-1].close, 1.1000)
        self.assertEqual(win.fallback_recovery_successes, 1)

        # The second consecutive successful probe confirms recovery and
        # the window returns to the highest-ranked feed -- no restart.
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        win = plane.window("EURUSD", "M1")
        self.assertEqual(win.source, "twelvedata")
        self.assertEqual(win.bars[-1].close, 1.2000)
        self.assertEqual(win.fallback_from, "")

    def test_fallback_not_retried_before_retry_interval(self):
        primary = _FakeFetcher(error=RuntimeError("boom"))
        fallback = _FakeFetcher(bars=[_candle("EURUSD", "M1", 1.1000)])
        plane = self._plane_with(primary, fallback,
                                 fallback_retry_interval=300.0)
        plane.read("EURUSD", "M1", 2)
        self.assertEqual(len(primary.calls), 1)
        # Primary recovers immediately, but the retry is not due: the
        # window stays on the fallback and the primary is not hammered.
        primary._error = None
        primary._bars = [_candle("EURUSD", "M1", 1.2000)]
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        self.assertEqual(plane.window("EURUSD", "M1").source, "mt5")
        self.assertEqual(len(primary.calls), 1)

    def test_flapping_primary_never_reowns(self):
        primary = _FakeFetcher(error=RuntimeError("boom"))
        fallback = _FakeFetcher(bars=[_candle("EURUSD", "M1", 1.1000)])
        plane = self._plane_with(primary, fallback)
        plane.read("EURUSD", "M1", 2)
        self.assertEqual(plane.window("EURUSD", "M1").source, "mt5")
        # Alternating success/failure: never two consecutive successes,
        # so the window never moves, however often it is read.
        for _ in range(3):
            primary._error = None
            primary._bars = [_candle("EURUSD", "M1", 1.2000)]
            plane.read("EURUSD", "M1", 2, max_age_seconds=0)
            self.assertEqual(plane.window("EURUSD", "M1").source, "mt5")
            primary._error = RuntimeError("flap")
            plane.read("EURUSD", "M1", 2, max_age_seconds=0)
            win = plane.window("EURUSD", "M1")
            self.assertEqual(win.source, "mt5")
            self.assertEqual(win.fallback_recovery_successes, 0)
        # Sustained recovery still returns the window.
        primary._error = None
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        self.assertEqual(plane.window("EURUSD", "M1").source, "twelvedata")

    def test_reown_is_logged_in_both_directions(self):
        # core.logging loggers do not propagate to root, so caplog sees
        # nothing; attach a handler to the plane logger directly.
        messages = []

        class _Capture(logging.Handler):
            def emit(self, record):
                messages.append((record.levelno, record.getMessage()))

        logger = logging.getLogger("core.market_plane")
        handler = _Capture(level=logging.WARNING)
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)

        primary = _FakeFetcher(bars=[_candle("EURUSD", "M1", 1.2000)])
        fallback = _FakeFetcher(bars=[_candle("EURUSD", "M1", 1.1000)])
        plane = self._plane_with(primary, fallback)
        plane.read("EURUSD", "M1", 2)
        self.assertEqual(plane.window("EURUSD", "M1").source, "twelvedata")

        # Primary dies: the fallback re-own is a warning naming the
        # symbol/timeframe, old -> new owner, and the cause.
        primary._error = RuntimeError("HTTP 504")
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        self.assertEqual(plane.window("EURUSD", "M1").source, "mt5")
        down = [m for level, m in messages
                if level >= logging.WARNING and "re-owned" in m]
        self.assertTrue(any(
            "EURUSD M1" in m and "twelvedata -> mt5" in m
            and "fallback" in m for m in down), messages)

        # Primary recovers: re-owning back is logged too.
        primary._error = None
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        plane.read("EURUSD", "M1", 2, max_age_seconds=0)
        self.assertEqual(plane.window("EURUSD", "M1").source, "twelvedata")
        up = [m for level, m in messages
              if level >= logging.WARNING and "re-owned" in m]
        self.assertTrue(any(
            "EURUSD M1" in m and "mt5 -> twelvedata" in m
            and "recovery" in m for m in up), messages)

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
