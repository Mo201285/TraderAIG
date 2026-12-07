"""Tests for operations.okx_feed (OKX Demo third layer, crypto only).

No network and no live keys: the OKX venue is a stub. The feed never
falls back internally — it raises on any failure so the market plane can
record it and the window's source stays honest.
"""
import unittest

from core.contracts import Candle
from core.market_plane import current_bar_start, source_rank
from operations.okx_feed import OKXFeed, OKXFeedError, SYMBOL_MAP


def _okx_candle(inst, timeframe, close, minutes_ago=0):
    return Candle(
        symbol=inst, timeframe=timeframe,
        time=current_bar_start(timeframe) - 60.0 * minutes_ago,
        open=close, high=close, low=close, close=close,
        volume=10.0, tick_volume=0.0,
    )


class _FakeVenue:
    def __init__(self, bars=None, armed=True, error=None):
        self._bars = bars
        self._armed = armed
        self._error = error
        self.calls = []

    @property
    def testnet_armed(self):
        return self._armed

    def fetch_candles(self, symbol, timeframe="M15", count=300):
        self.calls.append((symbol, timeframe, count))
        if self._error is not None:
            raise self._error
        return list(self._bars or [])


class TestOKXFeed(unittest.TestCase):
    def test_returns_chronological_canonical_candles(self):
        bars = [_okx_candle("BTC-USDT", "M1", 50000.0, minutes_ago=1),
                _okx_candle("BTC-USDT", "M1", 50100.0, minutes_ago=0)]
        feed = OKXFeed(venue=_FakeVenue(bars=bars))
        candles = feed("BTCUSD", "M1", 300)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0].time, candles[1].time - 60.0)
        # The venue's instrument id never leaks: the window holds the
        # canonical MT5 symbol.
        self.assertEqual(candles[0].symbol, "BTCUSD")
        self.assertEqual(candles[0].timeframe, "M1")
        self.assertEqual(candles[0].close, 50000.0)
        self.assertEqual(candles[1].close, 50100.0)
        self.assertIsInstance(candles[0], Candle)
        self.assertEqual(feed._venue.calls, [("BTC-USDT", "M1", 300)])

    def test_symbol_map_covers_the_five_crypto_symbols(self):
        self.assertEqual(set(SYMBOL_MAP), {
            "BTCUSD", "ETHUSD", "XRPUSD", "SOLUSD", "BNBUSD",
        })
        self.assertEqual(SYMBOL_MAP["BTCUSD"], "BTC-USDT")
        self.assertEqual(SYMBOL_MAP["ETHUSD"], "ETH-USDT")
        self.assertEqual(SYMBOL_MAP["XRPUSD"], "XRP-USDT")
        self.assertEqual(SYMBOL_MAP["SOLUSD"], "SOL-USDT")
        self.assertEqual(SYMBOL_MAP["BNBUSD"], "BNB-USDT")
        for sym, inst in sorted(SYMBOL_MAP.items()):
            venue = _FakeVenue(bars=[_okx_candle(inst, "M15", 100.0)])
            feed = OKXFeed(venue=venue)
            candles = feed(sym, "M15", 300)
            self.assertEqual(len(candles), 1)
            self.assertEqual(candles[0].symbol, sym)
            self.assertEqual(venue.calls, [(inst, "M15", 300)])

    def test_unmappable_symbol_raises_without_a_venue_call(self):
        venue = _FakeVenue(bars=[_okx_candle("BTC-USDT", "M15", 100.0)])
        feed = OKXFeed(venue=venue)
        for symbol in ("EURUSD", "XAUUSD", "US30", "BTCUSDT"):
            with self.assertRaises(OKXFeedError):
                feed(symbol, "M15", 300)
        self.assertEqual(venue.calls, [])

    def test_unsupported_timeframe_fails_closed(self):
        venue = _FakeVenue(bars=[])
        feed = OKXFeed(venue=venue)
        for timeframe in ("H6", "M45", "H2", "H8", "W1", "MN1", "junk"):
            with self.assertRaises(ValueError):
                feed("BTCUSD", timeframe, 300)
        self.assertEqual(venue.calls, [])

    def test_no_demo_credentials_raises_without_a_venue_call(self):
        venue = _FakeVenue(
            bars=[_okx_candle("BTC-USDT", "M15", 100.0)], armed=False)
        feed = OKXFeed(venue=venue)
        with self.assertRaises(OKXFeedError):
            feed("BTCUSD", "M15", 300)
        self.assertEqual(venue.calls, [])

    def test_empty_bars_raise(self):
        feed = OKXFeed(venue=_FakeVenue(bars=[]))
        with self.assertRaises(OKXFeedError):
            feed("BTCUSD", "M15", 300)

    def test_venue_error_raises(self):
        feed = OKXFeed(venue=_FakeVenue(error=RuntimeError("boom")))
        with self.assertRaises(OKXFeedError):
            feed("BTCUSD", "M15", 300)

    def test_count_trims_to_the_newest_bars(self):
        bars = [_okx_candle("BTC-USDT", "M15", 100.0 + i, minutes_ago=59 - i)
                for i in range(60)]
        feed = OKXFeed(venue=_FakeVenue(bars=bars))
        candles = feed("BTCUSD", "M15", 50)
        self.assertEqual(len(candles), 50)
        self.assertEqual(candles[0].close, 110.0)
        self.assertEqual(candles[-1].close, 159.0)

    def test_cex_ranks_below_mt5_and_twelvedata(self):
        self.assertLess(source_rank("cex"), source_rank("mt5"))
        self.assertLess(source_rank("mt5"), source_rank("twelvedata"))


if __name__ == "__main__":
    unittest.main()
