"""OKX Demo candle feed for the market plane (third layer, crypto only).

The feed is a ``CandleFetcher``: ``fetcher(symbol, timeframe, count)``
returns chronological canonical ``Candle`` objects, the same contract as
``MT5Adapter.fetch_candles``. OKX Demo is the third source, ranked below
MT5 (``cex``: 90 < ``mt5``: 100 < ``twelvedata``: 110), so the plane only
reaches it when Twelve Data AND MT5 both fail.

The feed serves OKX Demo only and raises on any failure (no demo keys,
API error, no bars, unmappable symbol, unsupported timeframe). It never
falls back internally: the market plane tries its registered feeds in rank
order, so a fallback publish re-owns the window visibly and the window's
source is always the feed whose bars it actually holds.

Crypto only: OKX is a crypto venue — it has no Forex, indices or metals.
The five mapped symbols are the only ones this feed can serve; anything
else raises so the plane records the failure instead of serving a wrong
instrument's bars under another symbol's name.

Governance: no strategy trades live on OKX bars until re-validated on them
through the governed ReviewLoop path, the same rule as Twelve Data bars.
The venue is constructed in demo (testnet) mode only; it never touches
live credentials or live money.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Dict, List, Optional

from core.contracts import Candle
from core.market_plane import (
    canonical_symbol, canonical_timeframe, is_known_timeframe,
)
from execution.cex.venues import OKXVenue, VenueAdapter


class OKXFeedError(RuntimeError):
    """The OKX Demo feed cannot serve bars for this call (fail fast)."""


#: MT5 symbol -> OKX instrument id. Crypto only; nothing else maps.
SYMBOL_MAP: Dict[str, str] = {
    "BTCUSD": "BTC-USDT",
    "ETHUSD": "ETH-USDT",
    "XRPUSD": "XRP-USDT",
    "SOLUSD": "SOL-USDT",
    "BNBUSD": "BNB-USDT",
}

#: Plane timeframe -> OKX bar token (the venue's own table, mirrored here
#: so the feed fails closed instead of inheriting its silent "15m" default).
TIMEFRAME_TO_INTERVAL: Dict[str, str] = {
    "M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m",
    "H1": "1H", "H4": "4H", "D1": "1D",
}


class OKXFeed:
    """A ``CandleFetcher`` backed by OKX Demo only (no silent fallback)."""

    def __init__(self, venue: Optional[object] = None) -> None:
        self._venue = (
            venue if venue is not None
            else OKXVenue(mode=VenueAdapter.TESTNET)
        )

    def _venue_armed(self) -> bool:
        armed = getattr(self._venue, "testnet_armed", None)
        if armed is None:
            return True
        return bool(armed)

    def __call__(
        self, symbol: str, timeframe: str = "M15", count: int = 300,
    ) -> List[Candle]:
        if not is_known_timeframe(timeframe):
            # canonical_timeframe silently normalizes an unknown
            # spelling to the M15 default; a caller error must fail
            # closed instead of fetching the wrong window.
            raise ValueError("unknown timeframe %r" % (timeframe,))
        sym = canonical_symbol(symbol)
        tf = canonical_timeframe(timeframe)
        inst = SYMBOL_MAP.get(sym)
        if inst is None:
            # Crypto only: anything else has no OKX instrument, and serving
            # another feed's bars under this symbol would be a provenance lie.
            raise OKXFeedError(
                "no OKX mapping for symbol %r - this feed serves crypto "
                "only" % (symbol,)
            )
        if tf not in TIMEFRAME_TO_INTERVAL:
            # A timeframe OKX cannot serve is a caller error: raise instead
            # of serving the venue's silent "15m" default under this
            # timeframe's name. The plane may still fall back to a
            # registered feed that can serve it, and the window will
            # honestly say so.
            raise ValueError(
                "no OKX interval for timeframe %r" % (timeframe,)
            )
        if not self._venue_armed():
            raise OKXFeedError(
                "OKX Demo credentials are not configured "
                "(CEX_OKX_DEMO_API_KEY); the feed cannot serve bars"
            )
        n = int(count) or 300
        try:
            bars = self._venue.fetch_candles(inst, tf, n)
        except Exception as exc:  # noqa: BLE001 - a dead feed is not a crash
            raise OKXFeedError(
                "OKX fetch failed for %s: %s" % (sym, exc)
            ) from exc
        if not bars:
            raise OKXFeedError("OKX returned no bars for %s" % sym)
        try:
            candles = [
                replace(bar, symbol=sym, timeframe=tf) for bar in bars
            ]
        except (TypeError, AttributeError) as exc:
            raise OKXFeedError(
                "OKX returned malformed bars for %s: %s" % (sym, exc)
            ) from exc
        if len(candles) > n:
            # The venue floors the count at 50: keep only the newest bars
            # the caller asked for.
            candles = candles[-n:]
        return candles
