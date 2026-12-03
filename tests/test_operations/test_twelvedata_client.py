"""Tests for operations.twelvedata_client.

All HTTP is mocked: no live key and no network are needed. The fake key
"test-key" below is a test fixture, not a real credential.
"""
import io
import json
import os
import sys
import types
import unittest
import urllib.error
from unittest import mock

from operations.twelvedata_client import (
    INDEX_SYMBOL_MAP,
    TwelveDataClient,
    TwelveDataError,
    provider_symbol_map,
    provider_universe_map,
    to_twelvedata_symbol,
)

# The fixed pairs provider's universe (operations/pairs.yaml, version 1).
PROVIDER_SYMBOLS = [
    "EURUSD", "GBPUSD", "USDJPY", "USDCAD", "AUDUSD",
    "NZDUSD", "USDCHF", "USDCNH", "USDSEK", "BTCUSD", "XAUUSD",
]
EXPECTED_MAP = {
    "EURUSD": "EUR/USD", "GBPUSD": "GBP/USD", "USDJPY": "USD/JPY",
    "USDCAD": "USD/CAD", "AUDUSD": "AUD/USD", "NZDUSD": "NZD/USD",
    "USDCHF": "USD/CHF", "USDCNH": "USD/CNH", "USDSEK": "USD/SEK",
    "BTCUSD": "BTC/USD", "XAUUSD": "XAU/USD",
}

TIME_SERIES_PAYLOAD = {
    "meta": {
        "symbol": "EUR/USD", "interval": "1day",
        "currency_base": "Euro", "currency_quote": "US Dollar",
        "type": "Physical Currency",
    },
    "values": [
        {"datetime": "2026-12-01", "open": "1.0888", "high": "1.09031",
         "low": "1.08781", "close": "1.08847"},
        {"datetime": "2026-11-30", "open": "1.0938", "high": "1.09453",
         "low": "1.08643", "close": "1.08883"},
    ],
    "status": "ok",
}

RSI_PAYLOAD = {
    "meta": {"symbol": "EUR/USD", "interval": "1day",
             "indicator": {"name": "RSI", "time_period": 14}},
    "values": [
        {"datetime": "2026-12-01", "rsi": "65.32"},
        {"datetime": "2026-11-30", "rsi": "61.05"},
    ],
    "status": "ok",
}

ERROR_PAYLOAD = {"code": 401, "message": "Invalid API key", "status": "error"}


class FakeResponse:
    """Minimal urlopen response: context manager with .read()."""

    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


class FakeTransport:
    """Fake urlopen: records requested URLs, serves queued payloads."""

    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def __call__(self, request, timeout=None):
        self.calls.append(request.full_url)
        item = self.payloads.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, bytes):
            return FakeResponse(item)
        return FakeResponse(json.dumps(item).encode("utf-8"))


def http_error(code, payload):
    return urllib.error.HTTPError(
        "https://api.twelvedata.com/time_series", code, "error", {},
        io.BytesIO(json.dumps(payload).encode("utf-8")),
    )


class TestSymbolMapping(unittest.TestCase):
    def test_maps_every_provider_pair(self):
        self.assertEqual(provider_symbol_map(PROVIDER_SYMBOLS), EXPECTED_MAP)

    def test_maps_the_three_named_pairs(self):
        self.assertEqual(to_twelvedata_symbol("EURUSD"), "EUR/USD")
        self.assertEqual(to_twelvedata_symbol("BTCUSD"), "BTC/USD")
        self.assertEqual(to_twelvedata_symbol("XAUUSD"), "XAU/USD")

    def test_lowercase_input_is_accepted(self):
        self.assertEqual(to_twelvedata_symbol("eurusd"), "EUR/USD")

    def test_rejects_bad_symbols(self):
        for bad in ("", "EUR", "EURUSDD", "EUR1SD", "EUR-USD", "EUR/USD", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    to_twelvedata_symbol(bad)

    def test_provider_symbol_map_skips_unmappable(self):
        self.assertEqual(
            provider_symbol_map(["EURUSD", "BAD", "XAUUSD"]),
            {"EURUSD": "EUR/USD", "XAUUSD": "XAU/USD"},
        )

    def test_provider_symbol_map_empty(self):
        self.assertEqual(provider_symbol_map([]), {})

    def test_provider_universe_map_reads_the_provider(self):
        stub = types.ModuleType("operations.pairs_provider")
        stub.provider_symbols = lambda: list(PROVIDER_SYMBOLS)
        with mock.patch.dict(sys.modules, {"operations.pairs_provider": stub}):
            self.assertEqual(provider_universe_map(), EXPECTED_MAP)


class TestTimeSeries(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport([TIME_SERIES_PAYLOAD])
        self.client = TwelveDataClient(api_key="test-key", opener=self.transport)

    def test_returns_parsed_bars_newest_first(self):
        bars = self.client.time_series("EURUSD", "1day", 2)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0]["datetime"], "2026-12-01")
        self.assertEqual(bars[0]["close"], 1.08847)
        self.assertEqual(bars[0]["open"], 1.0888)
        self.assertIsInstance(bars[0]["close"], float)

    def test_request_url_carries_symbol_interval_and_key(self):
        self.client.time_series("EURUSD", "1day", 3)
        url = self.transport.calls[0]
        self.assertIn("api.twelvedata.com/time_series", url)
        self.assertIn("symbol=EUR%2FUSD", url)
        self.assertIn("interval=1day", url)
        self.assertIn("outputsize=3", url)
        self.assertIn("apikey=test-key", url)

    def test_time_series_request_carries_timezone_utc(self):
        # Every time_series call asks for true-UTC bar labels from the
        # source: the default (exchange time) stamps forex bars ~11h
        # ahead of UTC. Asserted on the query params via the fake
        # transport, for an intraday interval and a daily one.
        self.transport.payloads = [TIME_SERIES_PAYLOAD, TIME_SERIES_PAYLOAD]
        self.client.time_series("EURUSD", "1min", 3)
        self.assertIn("timezone=UTC", self.transport.calls[0])
        self.client.time_series("EURUSD", "1day", 3)
        self.assertIn("timezone=UTC", self.transport.calls[1])

    def test_crypto_request_also_carries_timezone_utc(self):
        # Crypto labels were already true UTC; the parameter is sent
        # for every symbol alike and changes nothing for crypto.
        self.client.time_series("BTCUSD", "1min", 3)
        url = self.transport.calls[0]
        self.assertIn("timezone=UTC", url)
        self.assertIn("symbol=BTC%2FUSD", url)

    def test_rejects_bad_interval_and_outputsize(self):
        with self.assertRaises(ValueError):
            self.client.time_series("EURUSD", "0.99min", 3)
        with self.assertRaises(ValueError):
            self.client.time_series("EURUSD", "1day", 0)
        with self.assertRaises(ValueError):
            self.client.time_series("EURUSD", "1day", 5001)

    def test_missing_key_raises(self):
        with mock.patch.dict(os.environ, {"TWELVEDATA_API_KEY": ""}):
            client = TwelveDataClient(opener=self.transport)
            with self.assertRaises(TwelveDataError) as ctx:
                client.time_series("EURUSD", "1day", 3)
        self.assertIn("TWELVEDATA_API_KEY", str(ctx.exception))
        self.assertEqual(self.transport.calls, [])

    def test_api_error_payload_raises(self):
        self.transport.payloads = [ERROR_PAYLOAD]
        with self.assertRaises(TwelveDataError) as ctx:
            self.client.time_series("EURUSD", "1day", 3)
        self.assertIn("Invalid API key", str(ctx.exception))

    def test_http_error_raises_with_status(self):
        self.transport.payloads = [http_error(401, ERROR_PAYLOAD)]
        with self.assertRaises(TwelveDataError) as ctx:
            self.client.time_series("EURUSD", "1day", 3)
        self.assertIn("401", str(ctx.exception))
        self.assertIn("Invalid API key", str(ctx.exception))

    def test_malformed_json_raises(self):
        self.transport.payloads = [b"not json at all"]
        with self.assertRaises(TwelveDataError):
            self.client.time_series("EURUSD", "1day", 3)

    def test_missing_values_list_raises(self):
        self.transport.payloads = [{"status": "ok", "meta": {}}]
        with self.assertRaises(TwelveDataError):
            self.client.time_series("EURUSD", "1day", 3)

    def test_non_dict_response_raises(self):
        self.transport.payloads = [[1, 2, 3]]
        with self.assertRaises(TwelveDataError):
            self.client.time_series("EURUSD", "1day", 3)


class TestCache(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport([TIME_SERIES_PAYLOAD, TIME_SERIES_PAYLOAD])
        self.client = TwelveDataClient(api_key="test-key", opener=self.transport)

    def test_second_identical_call_uses_cache(self):
        self.client.time_series("EURUSD", "1day", 2)
        self.client.time_series("EURUSD", "1day", 2)
        self.assertEqual(len(self.transport.calls), 1)

    def test_different_interval_is_a_different_entry(self):
        self.client.time_series("EURUSD", "1day", 2)
        self.client.time_series("EURUSD", "1h", 2)
        self.assertEqual(len(self.transport.calls), 2)

    def test_cache_expires_after_ttl(self):
        import operations.twelvedata_client as module

        clock = [1000.0]
        with mock.patch.object(module.time, "monotonic", lambda: clock[0]):
            self.client.time_series("EURUSD", "1day", 2)
            self.client.time_series("EURUSD", "1day", 2)
            self.assertEqual(len(self.transport.calls), 1)
            clock[0] = 1000.0 + 301.0  # past the 300s TTL
            self.client.time_series("EURUSD", "1day", 2)
            self.assertEqual(len(self.transport.calls), 2)

    def test_clear_cache_forces_refetch(self):
        self.client.time_series("EURUSD", "1day", 2)
        self.client.time_series("EURUSD", "1day", 2)
        self.client.clear_cache()
        self.client.time_series("EURUSD", "1day", 2)
        self.assertEqual(len(self.transport.calls), 2)


class TestIndicator(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport([RSI_PAYLOAD])
        self.client = TwelveDataClient(api_key="test-key", opener=self.transport)

    def test_rsi_url_and_parsed_values(self):
        values = self.client.rsi("EURUSD", "1day", 14, 2)
        url = self.transport.calls[0]
        self.assertIn("api.twelvedata.com/rsi", url)
        self.assertIn("symbol=EUR%2FUSD", url)
        self.assertIn("time_period=14", url)
        self.assertEqual(values[0]["rsi"], 65.32)
        self.assertIsInstance(values[0]["rsi"], float)

    def test_sma_uses_its_own_endpoint(self):
        sma_payload = {
            "meta": {"symbol": "EUR/USD", "interval": "1day",
                     "indicator": {"name": "SMA", "time_period": 50}},
            "values": [{"datetime": "2026-12-01", "sma": "1.0891"}],
            "status": "ok",
        }
        self.transport.payloads = [sma_payload]
        values = self.client.sma("BTCUSD", "1day", 50, 1)
        self.assertIn("api.twelvedata.com/sma", self.transport.calls[0])
        self.assertIn("symbol=BTC%2FUSD", self.transport.calls[0])
        self.assertEqual(values[0]["sma"], 1.0891)

    def test_rejects_bad_indicator_name(self):
        for bad in ("rsi!", "RSI-14", "rsi 14", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.client.indicator("EURUSD", bad, "1day", 14, 2)

    def test_rejects_non_positive_time_period(self):
        with self.assertRaises(ValueError):
            self.client.indicator("EURUSD", "rsi", "1day", 0, 2)

    def test_indicator_and_series_caches_are_separate(self):
        self.transport.payloads = [RSI_PAYLOAD, TIME_SERIES_PAYLOAD]
        self.client.rsi("EURUSD", "1day", 14, 2)
        self.client.time_series("EURUSD", "1day", 2)
        self.client.rsi("EURUSD", "1day", 14, 2)
        self.assertEqual(len(self.transport.calls), 2)

    def test_indicator_api_error_raises(self):
        self.transport.payloads = [ERROR_PAYLOAD]
        with self.assertRaises(TwelveDataError):
            self.client.rsi("EURUSD", "1day", 14, 2)



class TestIndexSymbolMap(unittest.TestCase):
    """The 8 indices need an explicit map (they are not six letters)."""

    EXPECTED_INDICES = {
        "US30": "DJI", "US100": "NDX", "US500": "SPX", "GER30": "DAX",
        "UK100": "FTSE", "AUS200": "AXJO", "EU50": "STOXX50E",
        "FRA40": "CAC",
    }

    def test_all_indices_map(self):
        for mt5_symbol, td_symbol in self.EXPECTED_INDICES.items():
            with self.subTest(symbol=mt5_symbol):
                self.assertEqual(to_twelvedata_symbol(mt5_symbol), td_symbol)

    def test_index_map_is_complete(self):
        self.assertEqual(INDEX_SYMBOL_MAP, self.EXPECTED_INDICES)

    def test_universe_map_covers_all_23_provider_symbols(self):
        from operations.pairs_provider import provider_symbols

        symbols = provider_symbols()
        self.assertEqual(len(symbols), 23)
        mapped = provider_universe_map()
        self.assertEqual(sorted(mapped), sorted(symbols))
        for symbol in symbols:
            self.assertTrue(mapped[symbol])

    def test_has_api_key(self):
        self.assertTrue(TwelveDataClient(api_key="test-key").has_api_key())
        self.assertFalse(TwelveDataClient(api_key="").has_api_key())
        self.assertFalse(TwelveDataClient(api_key="   ").has_api_key())


if __name__ == "__main__":
    unittest.main()
