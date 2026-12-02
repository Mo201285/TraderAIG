"""Cloud candle feed for the market plane (cloud market-data feed).

The feed is a ``CandleFetcher``: ``fetcher(symbol, timeframe, count)``
returns chronological canonical ``Candle`` objects, the same contract as
``MT5Adapter.fetch_candles`` and ``TwelveDataFeed``. It pulls from the
cloud backend's GET /market/candles, where one shared cache and one
daily credit guard serve every consumer — so the device spends no Twelve
Data credit of its own in the normal state.

The feed serves the cloud endpoint only and raises on any failure (not
configured, HTTP error, malformed response, no candles). It never falls
back internally: the market plane tries its registered feeds in rank
order, so a fallback publish re-owns the window visibly and the window's
source is always the feed whose bars it actually holds.

Authentication reuses the live-state bridge: the same base URL and the
same provisioned token (TRADERAIG_LIVE_STATE_CLOUD_URL +
TRADERAIG_LIVE_STATE_TOKEN, already in the device .env). No new secret.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import List, Optional

from core.contracts import Candle
from core.market_plane import (
    canonical_symbol,
    canonical_timeframe,
    is_known_timeframe,
)
from operations.live_state import (
    LIVE_STATE_CLOUD_URL_ENV,
    LIVE_STATE_TOKEN_ENV,
)

#: Default HTTP timeout in seconds (same as the bridge client).
DEFAULT_TIMEOUT_SECONDS = 10.0


class CloudFeedError(RuntimeError):
    """The cloud candle feed cannot serve bars for this call (fail fast)."""


class CloudFeed:
    """A ``CandleFetcher`` backed by the cloud's /market/candles only."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        token: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        opener=None,
    ) -> None:
        import os

        self._base_url = str(
            base_url if base_url is not None
            else os.environ.get(LIVE_STATE_CLOUD_URL_ENV, "")).rstrip("/")
        self._token = str(
            token if token is not None
            else os.environ.get(LIVE_STATE_TOKEN_ENV, "")).strip()
        self._timeout = float(timeout)
        self._opener = opener or urllib.request.urlopen

    def _configured(self) -> bool:
        return bool(self._base_url and self._token)

    def __call__(
        self, symbol: str, timeframe: str = "M15", count: int = 300,
    ) -> List[Candle]:
        if not is_known_timeframe(timeframe):
            # canonical_timeframe silently normalizes an unknown spelling
            # to the M15 default; a caller error must fail closed instead
            # of fetching the wrong window.
            raise ValueError("unknown timeframe %r" % (timeframe,))
        sym = canonical_symbol(symbol)
        tf = canonical_timeframe(timeframe)
        try:
            n = int(count)
        except (TypeError, ValueError):
            raise ValueError(
                "count must be an integer, got %r" % (count,)) from None
        if n < 1 or n > 5000:
            raise ValueError("count must be 1..5000, got %r" % (count,))
        if not self._configured():
            raise CloudFeedError(
                "cloud market-data feed is not configured "
                "(TRADERAIG_LIVE_STATE_CLOUD_URL and "
                "TRADERAIG_LIVE_STATE_TOKEN); the plane falls back to "
                "the next registered feed"
            )
        query = urllib.parse.urlencode(
            {"symbol": sym, "timeframe": tf, "count": n})
        url = "%s/market/candles?%s" % (self._base_url, query)
        request = urllib.request.Request(url, method="GET")
        request.add_header("Authorization", "Bearer %s" % self._token)
        request.add_header("Accept", "application/json")
        try:
            with self._opener(request, timeout=self._timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise CloudFeedError(
                "cloud candles HTTP %s for %s: %s"
                % (exc.code, sym, _error_detail(exc))
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise CloudFeedError(
                "cloud candles request failed for %s: %s" % (sym, exc)
            ) from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise CloudFeedError(
                "cloud candles returned a malformed response for %s"
                % sym
            ) from exc
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise CloudFeedError(
                "cloud candles returned an unexpected response for %s"
                % sym
            )
        bars = payload.get("candles")
        if not isinstance(bars, list) or not bars:
            raise CloudFeedError(
                "cloud candles returned no candles for %s" % sym)
        try:
            return [self._to_candle(sym, tf, bar) for bar in bars]
        except (KeyError, TypeError, ValueError) as exc:
            raise CloudFeedError(
                "cloud candles returned a malformed bar for %s: %s"
                % (sym, exc)
            ) from exc

    @staticmethod
    def _to_candle(symbol: str, timeframe: str, bar: dict) -> Candle:
        return Candle(
            symbol=symbol, timeframe=timeframe,
            time=float(bar["time"]),
            open=float(bar["open"]), high=float(bar["high"]),
            low=float(bar["low"]), close=float(bar["close"]),
            volume=float(bar.get("volume") or 1.0),
            tick_volume=float(bar.get("volume") or 1.0),
        )


def _error_detail(exc: urllib.error.HTTPError) -> str:
    """Best-effort detail from an HTTP error body (never the token)."""
    try:
        payload = json.loads(exc.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - any unreadable body falls back below
        return "HTTP %s" % exc.code
    if isinstance(payload, dict):
        return str(payload.get("detail") or payload.get("message")
                   or "HTTP %s" % exc.code)
    return "HTTP %s" % exc.code
