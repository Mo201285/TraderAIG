"""Tests for operations.twelvedata_feed (unified market data).

No network and no live key: the Twelve Data client is a stub and the
credit-budget day is injected. The feed never falls back internally — it
raises on any failure so the market plane can try the next registered feed
and the window's source stays honest.
"""
import unittest
from datetime import date, datetime, timedelta, timezone

from core.contracts import Candle
from core.market_plane import source_rank
from operations.twelvedata_client import TwelveDataError
from operations.twelvedata_feed import TwelveDataFeed, twelvedata_bar_time


def _td_bar(dt, close="1.1000"):
    return {"datetime": dt, "open": "1.0990", "high": "1.1010",
            "low": "1.0980", "close": close, "volume": "123.0"}


class _FakeClient:
    def __init__(self, bars=None, key=True, error=None):
        self._bars = bars
        self._key = key
        self._error = error
        self.calls = []

    def has_api_key(self):
        return self._key

    def time_series(self, symbol, interval="1day", outputsize=30):
        self.calls.append((symbol, interval, outputsize))
        if self._error is not None:
            raise self._error
        return list(self._bars or [])


class TestTwelveDataFeed(unittest.TestCase):
    def test_returns_chronological_canonical_candles(self):
        bars = [_td_bar("2026-12-01 10:01:00", "1.1005"),
                _td_bar("2026-12-01 10:00:00", "1.1000")]
        feed = TwelveDataFeed(client=_FakeClient(bars=bars))
        candles = feed("EURUSD", "M1", 300)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0].time, candles[1].time - 60.0)
        self.assertEqual(candles[0].symbol, "EURUSD")
        self.assertEqual(candles[0].timeframe, "M1")
        self.assertEqual(candles[0].close, 1.1000)
        self.assertEqual(candles[1].close, 1.1005)
        self.assertIsInstance(candles[0], Candle)
        self.assertEqual(feed._client.calls, [("EURUSD", "1min", 300)])
        self.assertEqual(feed.credits_used_today, 1)

    def test_bar_time_parses_utc(self):
        expected = datetime(2026, 12, 1, 10, 0, 0,
                            tzinfo=timezone.utc).timestamp()
        self.assertEqual(twelvedata_bar_time("2026-12-01 10:00:00"), expected)
        midnight = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()
        self.assertEqual(twelvedata_bar_time("2026-12-01"), midnight)
        with self.assertRaises(ValueError):
            twelvedata_bar_time("not a date")

    def test_no_key_raises_without_a_network_call(self):
        feed = TwelveDataFeed(client=_FakeClient(key=False))
        with self.assertRaises(TwelveDataError):
            feed("EURUSD", "M1", 300)
        self.assertEqual(feed._client.calls, [])

    def test_api_error_raises(self):
        feed = TwelveDataFeed(client=_FakeClient(error=TwelveDataError("boom")))
        with self.assertRaises(TwelveDataError):
            feed("EURUSD", "M1", 300)

    def test_empty_bars_raise(self):
        feed = TwelveDataFeed(client=_FakeClient(bars=[]))
        with self.assertRaises(TwelveDataError):
            feed("EURUSD", "M1", 300)

    def test_budget_spent_raises_and_resets_next_day(self):
        day = {"today": date(2026, 12, 2)}
        feed = TwelveDataFeed(
            client=_FakeClient(bars=[_td_bar("2026-12-01 10:00:00")]),
            daily_credit_budget=1,
            day_provider=lambda: day["today"],
        )
        feed("EURUSD", "M1", 300)
        self.assertEqual(len(feed._client.calls), 1)
        self.assertEqual(feed.credits_used_today, 1)
        with self.assertRaises(TwelveDataError):
            feed("EURUSD", "M1", 300)
        self.assertEqual(len(feed._client.calls), 1)
        day["today"] = date(2026, 12, 3)
        feed("EURUSD", "M1", 300)
        self.assertEqual(len(feed._client.calls), 2)
        self.assertEqual(feed.credits_used_today, 1)

    def test_unsupported_timeframe_fails_closed(self):
        feed = TwelveDataFeed(client=_FakeClient(bars=[]))
        with self.assertRaises(ValueError):
            feed("EURUSD", "H6", 300)
        self.assertEqual(feed._client.calls, [])

    def test_twelvedata_outranks_mt5(self):
        self.assertGreater(source_rank("twelvedata"), source_rank("mt5"))


def _td_bar_at(moment, close="1.1000"):
    return _td_bar(moment.strftime("%Y-%m-%d %H:%M:%S"), close)


class TestFutureBarGuard(unittest.TestCase):
    """The feed rejects a batch whose newest bar is stamped in the
    future (>5 minutes ahead of the UTC wall clock) and accepts a
    normal batch. The guard is batch-level: it looks at the newest
    bar, never shifts a label, and fails closed (TwelveDataError) so
    the plane falls back to the next registered feed.
    """

    def test_rejects_batch_with_newest_bar_in_the_future(self):
        now = datetime.now(timezone.utc)
        bars = [
            _td_bar_at(now + timedelta(hours=1), "1.1005"),
            _td_bar_at(now - timedelta(minutes=1), "1.1000"),
        ]
        feed = TwelveDataFeed(client=_FakeClient(bars=bars))
        with self.assertRaises(TwelveDataError) as ctx:
            feed("EURUSD", "M1", 300)
        self.assertIn("future bar", str(ctx.exception))
        # The call reached the client, so the credit is counted.
        self.assertEqual(feed.credits_used_today, 1)

    def test_rejects_batch_just_beyond_the_tolerance(self):
        now = datetime.now(timezone.utc)
        bars = [_td_bar_at(now + timedelta(seconds=360))]
        feed = TwelveDataFeed(client=_FakeClient(bars=bars))
        with self.assertRaises(TwelveDataError):
            feed("EURUSD", "M1", 300)

    def test_accepts_batch_within_the_tolerance(self):
        now = datetime.now(timezone.utc)
        bars = [
            _td_bar_at(now - timedelta(seconds=60), "1.1005"),
            _td_bar_at(now - timedelta(seconds=120), "1.1000"),
        ]
        feed = TwelveDataFeed(client=_FakeClient(bars=bars))
        candles = feed("EURUSD", "M1", 300)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[1].close, 1.1005)

    def test_accepts_a_recent_bar_just_inside_the_tolerance(self):
        now = datetime.now(timezone.utc)
        bars = [_td_bar_at(now + timedelta(seconds=240))]
        feed = TwelveDataFeed(client=_FakeClient(bars=bars))
        candles = feed("EURUSD", "M1", 300)
        self.assertEqual(len(candles), 1)

    def test_crypto_path_unchanged(self):
        # Crypto labels were already true UTC; the guard treats them
        # exactly like forex bars and accepts a normal batch.
        now = datetime.now(timezone.utc)
        bars = [
            _td_bar_at(now - timedelta(minutes=1), "52381.98"),
            _td_bar_at(now - timedelta(minutes=2), "52380.00"),
        ]
        feed = TwelveDataFeed(client=_FakeClient(bars=bars))
        candles = feed("BTCUSD", "M1", 300)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0].symbol, "BTCUSD")
        self.assertEqual(candles[1].close, 52381.98)


if __name__ == "__main__":
    unittest.main()
