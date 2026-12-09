"""Tests for operations.cloud_candles (cloud market-data feed).

No network and no live key: the Twelve Data client is a stub and both
the credit-budget day and the monotonic clock are injected. The service
owns the only cache (its client is built cache-less), so one cache miss
is one Twelve Data call is one credit.
"""
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from operations.cloud_candles import (
    CloudCandlesError,
    CloudCandleService,
)
from operations.twelvedata_client import TwelveDataError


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
        if symbol == "XYZ":
            raise ValueError(
                "cannot map 'XYZ' to a Twelve Data symbol")
        return list(self._bars or [])


class _Clock:
    """A controllable monotonic clock plus UTC day for the service."""

    def __init__(self):
        self.now = 1000.0
        self.today = date(2026, 12, 2)

    def monotonic(self):
        return self.now

    def day(self):
        return self.today


def _service(client, clock=None, **kwargs):
    clock = clock or _Clock()
    return CloudCandleService(
        client=client, day_provider=clock.day,
        time_provider=clock.monotonic, **kwargs)


class TestCloudCandleService(unittest.TestCase):
    def test_returns_chronological_bars_and_counts_one_credit(self):
        bars = [_td_bar("2026-12-01 10:01:00", "1.1005"),
                _td_bar("2026-12-01 10:00:00", "1.1000")]
        service = _service(_FakeClient(bars=bars))

        result = service.candles("EURUSD", "M1", 300)

        self.assertEqual(result["symbol"], "EURUSD")
        self.assertEqual(result["timeframe"], "M1")
        self.assertFalse(result["cached"])
        self.assertEqual(len(result["candles"]), 2)
        self.assertEqual(result["candles"][0]["time"],
                         result["candles"][1]["time"] - 60.0)
        self.assertEqual(result["candles"][0]["close"], 1.1000)
        self.assertEqual(result["candles"][1]["close"], 1.1005)
        self.assertEqual(result["credits_used_today"], 1)
        self.assertIsNone(result["daily_credit_budget"])
        self.assertEqual(service._client.calls, [("EURUSD", "1min", 300)])

    def test_second_pull_inside_ttl_is_cached_and_free(self):
        clock = _Clock()
        service = _service(
            _FakeClient(bars=[_td_bar("2026-12-01 10:00:00")]), clock)

        first = service.candles("EURUSD", "M1", 300)
        clock.now += 299.0
        second = service.candles("EURUSD", "M1", 300)

        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(second["candles"], first["candles"])
        self.assertEqual(len(service._client.calls), 1)
        self.assertEqual(service.credits_used_today, 1)

    def test_cache_expires_after_ttl(self):
        clock = _Clock()
        service = _service(
            _FakeClient(bars=[_td_bar("2026-12-01 10:00:00")]), clock,
            cache_ttl_seconds=300)

        service.candles("EURUSD", "M1", 300)
        clock.now += 301.0
        result = service.candles("EURUSD", "M1", 300)

        self.assertFalse(result["cached"])
        self.assertEqual(len(service._client.calls), 2)
        self.assertEqual(service.credits_used_today, 2)

    def test_budget_spent_refuses_and_resets_next_utc_day(self):
        clock = _Clock()
        service = _service(
            _FakeClient(bars=[_td_bar("2026-12-01 10:00:00")]), clock,
            daily_credit_budget=1, cache_ttl_seconds=0)

        service.candles("EURUSD", "M1", 300)
        self.assertEqual(service.credits_used_today, 1)
        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("GBPUSD", "M1", 300)
        self.assertEqual(ctx.exception.http_status, 503)
        self.assertEqual(len(service._client.calls), 1)
        clock.today = date(2026, 12, 3)
        service.candles("GBPUSD", "M1", 300)
        self.assertEqual(len(service._client.calls), 2)
        self.assertEqual(service.credits_used_today, 1)

    def test_invalid_symbol_is_404_and_negative_cached(self):
        clock = _Clock()
        error = TwelveDataError(
            "Twelve Data API error on /time_series: symbol or figi "
            "parameter is missing or invalid")
        service = _service(_FakeClient(error=error), clock,
                           negative_cache_ttl_seconds=900)

        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("US30", "M15", 300)
        self.assertEqual(ctx.exception.http_status, 404)
        self.assertEqual(len(service._client.calls), 1)
        clock.now += 899.0
        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("US30", "M15", 300)
        self.assertEqual(ctx.exception.http_status, 404)
        self.assertEqual(len(service._client.calls), 1)
        clock.now += 2.0
        with self.assertRaises(CloudCandlesError):
            service.candles("US30", "M15", 300)
        self.assertEqual(len(service._client.calls), 2)

    def test_unmappable_symbol_is_404_without_a_call(self):
        service = _service(_FakeClient(bars=[]))

        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("XYZ", "M15", 300)
        self.assertEqual(ctx.exception.http_status, 404)
        self.assertEqual(service._client.calls, [])

    def test_no_key_refuses_without_a_network_call(self):
        service = _service(_FakeClient(key=False))

        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("EURUSD", "M1", 300)
        self.assertEqual(ctx.exception.http_status, 503)
        self.assertEqual(service._client.calls, [])

    def test_unknown_timeframe_is_a_caller_error(self):
        service = _service(_FakeClient(bars=[]))

        with self.assertRaises(ValueError):
            service.candles("EURUSD", "XX", 300)
        with self.assertRaises(ValueError):
            service.candles("EURUSD", "H6", 300)
        self.assertEqual(service._client.calls, [])

    def test_count_out_of_range_is_a_caller_error(self):
        service = _service(_FakeClient(bars=[]))

        with self.assertRaises(ValueError):
            service.candles("EURUSD", "M1", 0)
        with self.assertRaises(ValueError):
            service.candles("EURUSD", "M1", 5001)
        self.assertEqual(service._client.calls, [])

    def test_empty_bars_refuse(self):
        service = _service(_FakeClient(bars=[]))

        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("EURUSD", "M1", 300)
        self.assertEqual(ctx.exception.http_status, 503)

    def test_provider_error_is_503_and_not_negative_cached(self):
        clock = _Clock()
        service = _service(
            _FakeClient(error=TwelveDataError("boom")), clock)

        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("EURUSD", "M1", 300)
        self.assertEqual(ctx.exception.http_status, 503)
        with self.assertRaises(CloudCandlesError):
            service.candles("EURUSD", "M1", 300)
        self.assertEqual(len(service._client.calls), 2)

    def test_daily_budget_defaults_to_unset_without_env(self):
        with mock.patch.dict("os.environ", {}, clear=False):
            import os

            os.environ.pop("TWELVEDATA_DAILY_CREDIT_BUDGET", None)
            service = CloudCandleService(client=_FakeClient(bars=[]))
        self.assertIsNone(service.daily_budget)

    def test_bar_time_parses_utc(self):
        expected = datetime(2026, 12, 1, 10, 0, 0,
                            tzinfo=timezone.utc).timestamp()
        service = _service(_FakeClient(
            bars=[_td_bar("2026-12-01 10:00:00")]))
        result = service.candles("EURUSD", "M1", 300)
        self.assertEqual(result["candles"][0]["time"], expected)


def _td_bar_at(moment, close="1.1000"):
    return _td_bar(moment.strftime("%Y-%m-%d %H:%M:%S"), close)


class TestFutureBarGuard(unittest.TestCase):
    """The cloud service rejects a batch whose newest bar is
    stamped in the future (>5 minutes ahead of the UTC wall clock)
    and accepts a normal batch. Same rule as the device feed, via
    the shared helper in operations.twelvedata_feed: the rejection
    is a 503 CloudCandlesError so the device CloudFeed falls back
    to its own feeds, and the rejected batch is never cached.
    """

    def test_rejects_batch_with_newest_bar_in_the_future(self):
        now = datetime.now(timezone.utc)
        client = _FakeClient(bars=[
            _td_bar_at(now + timedelta(hours=1), "1.1005"),
            _td_bar_at(now - timedelta(minutes=1), "1.1000"),
        ])
        service = _service(client)
        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("EURUSD", "M1", 300)
        self.assertEqual(ctx.exception.http_status, 503)
        self.assertIn("future bar", str(ctx.exception))
        # The call reached the client, so the credit is counted.
        self.assertEqual(service.credits_used_today, 1)
        # The rejected batch was never cached: with good bars the
        # next call succeeds and re-fetches.
        client._bars = [
            _td_bar_at(now - timedelta(minutes=1), "1.1005"),
            _td_bar_at(now - timedelta(minutes=2), "1.1000"),
        ]
        result = service.candles("EURUSD", "M1", 300)
        self.assertFalse(result["cached"])
        self.assertEqual(len(result["candles"]), 2)
        self.assertEqual(len(client.calls), 2)

    def test_rejects_batch_just_beyond_the_tolerance(self):
        now = datetime.now(timezone.utc)
        service = _service(_FakeClient(bars=[
            _td_bar_at(now + timedelta(seconds=360))]))
        with self.assertRaises(CloudCandlesError) as ctx:
            service.candles("EURUSD", "M1", 300)
        self.assertEqual(ctx.exception.http_status, 503)

    def test_accepts_batch_within_the_tolerance(self):
        now = datetime.now(timezone.utc)
        service = _service(_FakeClient(bars=[
            _td_bar_at(now - timedelta(seconds=60), "1.1005"),
            _td_bar_at(now - timedelta(seconds=120), "1.1000"),
        ]))
        result = service.candles("EURUSD", "M1", 300)
        self.assertEqual(len(result["candles"]), 2)
        self.assertEqual(result["candles"][1]["close"], 1.1005)

    def test_accepts_a_recent_bar_just_inside_the_tolerance(self):
        now = datetime.now(timezone.utc)
        service = _service(_FakeClient(bars=[
            _td_bar_at(now + timedelta(seconds=240))]))
        result = service.candles("EURUSD", "M1", 300)
        self.assertEqual(len(result["candles"]), 1)


if __name__ == "__main__":
    unittest.main()
