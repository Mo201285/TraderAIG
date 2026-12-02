"""Tests for operations.cloud_feed (device side of the cloud feed).

No network: the HTTP opener is a fake returning canned endpoint JSON.
The feed raises on any failure so the market plane can try the next
registered feed and the window's source stays honest.
"""
import io
import json
import unittest
import urllib.error

from core.contracts import Candle
from operations.cloud_feed import CloudFeed, CloudFeedError

BASE_URL = "https://d35x0cal9sjzhs.cloudfront.net"
TOKEN = "bridge-token"


def _candle_payload():
    return {
        "ok": True, "source": "twelvedata", "served_by": "cloud",
        "cached": False, "credits_used_today": 1,
        "daily_credit_budget": 5000,
        "candles": [
            {"time": 1796000000.0, "open": 1.0990, "high": 1.1010,
             "low": 1.0980, "close": 1.1000, "volume": 123.0},
            {"time": 1796000060.0, "open": 1.1000, "high": 1.1015,
             "low": 1.0995, "close": 1.1005, "volume": 99.0},
        ],
    }


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self._payload).encode("utf-8")


class _FakeOpener:
    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return _FakeResponse(self.payload)


class TestCloudFeed(unittest.TestCase):
    def test_parses_endpoint_candles_chronologically(self):
        feed = CloudFeed(BASE_URL, TOKEN,
                         opener=_FakeOpener(_candle_payload()))

        candles = feed("EURUSD", "M15", 300)

        self.assertEqual(len(candles), 2)
        self.assertIsInstance(candles[0], Candle)
        self.assertEqual(candles[0].symbol, "EURUSD")
        self.assertEqual(candles[0].timeframe, "M15")
        self.assertEqual(candles[0].time, 1796000000.0)
        self.assertEqual(candles[0].close, 1.1000)
        self.assertEqual(candles[1].close, 1.1005)
        self.assertEqual(candles[0].volume, 123.0)
        self.assertEqual(candles[0].tick_volume, 123.0)

    def test_sends_bearer_token_and_query_params(self):
        opener = _FakeOpener(_candle_payload())
        feed = CloudFeed(BASE_URL, TOKEN, opener=opener)

        feed("EURUSD", "M15", 300)

        self.assertEqual(len(opener.requests), 1)
        request = opener.requests[0]
        self.assertEqual(request.get_header("Authorization"),
                         "Bearer %s" % TOKEN)
        self.assertIn("symbol=EURUSD", request.full_url)
        self.assertIn("timeframe=M15", request.full_url)
        self.assertIn("count=300", request.full_url)

    def test_unconfigured_feed_makes_no_network_call(self):
        opener = _FakeOpener(_candle_payload())
        feed = CloudFeed("", "", opener=opener)

        with self.assertRaises(CloudFeedError):
            feed("EURUSD", "M15", 300)
        self.assertEqual(opener.requests, [])

    def test_http_error_raises_with_status(self):
        error = urllib.error.HTTPError(
            BASE_URL + "/market/candles", 404, "Not Found", {},
            io.BytesIO(b'{"detail": "no Twelve Data mapping"}'))
        feed = CloudFeed(BASE_URL, TOKEN, opener=_FakeOpener(error=error))

        with self.assertRaises(CloudFeedError) as ctx:
            feed("US30", "M15", 300)
        self.assertIn("404", str(ctx.exception))
        self.assertIn("no Twelve Data mapping", str(ctx.exception))

    def test_network_failure_raises(self):
        error = urllib.error.URLError("connection refused")
        feed = CloudFeed(BASE_URL, TOKEN, opener=_FakeOpener(error=error))

        with self.assertRaises(CloudFeedError):
            feed("EURUSD", "M15", 300)

    def test_malformed_json_raises(self):
        class _BadResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"{not json"

        def _opener(request, timeout=None):
            return _BadResponse()

        feed = CloudFeed(BASE_URL, TOKEN, opener=_opener)

        with self.assertRaises(CloudFeedError):
            feed("EURUSD", "M15", 300)

    def test_unexpected_payload_raises(self):
        feed = CloudFeed(BASE_URL, TOKEN,
                         opener=_FakeOpener({"ok": False}))

        with self.assertRaises(CloudFeedError):
            feed("EURUSD", "M15", 300)

    def test_empty_candles_raise(self):
        payload = _candle_payload()
        payload["candles"] = []
        feed = CloudFeed(BASE_URL, TOKEN, opener=_FakeOpener(payload))

        with self.assertRaises(CloudFeedError):
            feed("EURUSD", "M15", 300)

    def test_unknown_timeframe_is_a_caller_error(self):
        opener = _FakeOpener(_candle_payload())
        feed = CloudFeed(BASE_URL, TOKEN, opener=opener)

        with self.assertRaises(ValueError):
            feed("EURUSD", "XX", 300)
        self.assertEqual(opener.requests, [])


if __name__ == "__main__":
    unittest.main()
