"""Cloud-served Twelve Data candles (cloud market-data feed).

The cloud backend is the ONE place that spends Twelve Data credits: this
service sits behind GET /market/candles and serves every consumer (device
workers, and the site later) from one TTL cache behind one daily credit
guard. The device never calls Twelve Data directly in the normal state;
its CloudFeed pulls from here and falls back to its own feeds when this
service refuses.

Credits: Twelve Data charges 1 credit per symbol per time_series call.
Counting is conservative and exact: the service owns the only cache (the
client it builds has its own cache disabled), so one cache miss is one
Twelve Data call is one credit. The count rolls over on the UTC day
boundary.

The API key comes ONLY from TWELVEDATA_API_KEY in the cloud .env
(operator-provisioned, never printed, never written by this module). A
missing key refuses (503) without any network call.

Standard library only (urllib, via TwelveDataClient). No new packages.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from core.market_plane import (
    canonical_symbol,
    canonical_timeframe,
    is_known_timeframe,
)
from operations.twelvedata_client import (
    TwelveDataClient,
    TwelveDataError,
    to_twelvedata_symbol,
)
from operations.twelvedata_feed import (
    TIMEFRAME_TO_INTERVAL,
    reject_future_batch,
    twelvedata_bar_time,
)

log = logging.getLogger(__name__)

#: Daily credit budget, read from the environment when the caller passes none.
#: Unset means uncapped (the TwelveDataFeed precedent); the deploy sets an
#: explicit value once the plan limit is confirmed from the dashboard.
ENV_DAILY_CREDIT_BUDGET = "TWELVEDATA_DAILY_CREDIT_BUDGET"
#: Service cache lifetime in seconds (default 300, one pull per 5 minutes
#: per symbol+interval+count at most).
ENV_CACHE_TTL_SECONDS = "TWELVEDATA_CLOUD_CACHE_TTL_SECONDS"
#: Negative-cache lifetime for "invalid symbol" refusals (default 900).
ENV_NEGATIVE_CACHE_TTL_SECONDS = "TWELVEDATA_CLOUD_NEGATIVE_CACHE_TTL_SECONDS"

DEFAULT_CACHE_TTL_SECONDS = 300
DEFAULT_NEGATIVE_CACHE_TTL_SECONDS = 900


class CloudCandlesError(RuntimeError):
    """The cloud candle service cannot serve bars for this call.

    ``http_status`` is the HTTP code the endpoint answers with: 404 when
    the symbol has no Twelve Data mapping or Twelve Data rejects it, 503
    for everything else (no key, budget spent, provider failure). The
    message never contains the API key.
    """

    def __init__(self, message: str, http_status: int = 503) -> None:
        super().__init__(message)
        self.http_status = int(http_status)


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning("cloud candles: ignoring invalid %s=%r", name, raw)
        return default


class CloudCandleService:
    """Twelve Data candles behind one shared cache and one credit guard.

    ``client`` is the Twelve Data client (a fake in tests); a default one
    is built with its own cache disabled so this service's cache is the
    only cache and the credit count is exact. ``day_provider`` yields the
    current UTC date (injected in tests for the day rollover);
    ``time_provider`` yields a monotonic clock (injected in tests for
    cache expiry).
    """

    def __init__(
        self,
        client: Optional[object] = None,
        daily_credit_budget: Optional[int] = None,
        cache_ttl_seconds: Optional[int] = None,
        negative_cache_ttl_seconds: Optional[int] = None,
        day_provider: Optional[Callable[[], object]] = None,
        time_provider: Optional[Callable[[], float]] = None,
    ) -> None:
        self._client = (
            client if client is not None
            else TwelveDataClient(cache_ttl_seconds=0)
        )
        budget = daily_credit_budget
        if budget is None:
            raw = (os.environ.get(ENV_DAILY_CREDIT_BUDGET) or "").strip()
            if raw:
                try:
                    budget = int(raw)
                except ValueError:
                    log.warning(
                        "cloud candles: ignoring invalid %s=%r",
                        ENV_DAILY_CREDIT_BUDGET, raw,
                    )
                    budget = None
        self._daily_budget = budget if budget and budget > 0 else None
        if self._daily_budget is None:
            log.warning(
                "cloud candles: no daily credit budget configured "
                "(%s unset); Twelve Data spend is uncapped",
                ENV_DAILY_CREDIT_BUDGET,
            )
        ttl = (cache_ttl_seconds if cache_ttl_seconds is not None
               else _env_int(ENV_CACHE_TTL_SECONDS,
                             DEFAULT_CACHE_TTL_SECONDS))
        self._cache_ttl = max(0, int(ttl))
        negative_ttl = (
            negative_cache_ttl_seconds
            if negative_cache_ttl_seconds is not None
            else _env_int(ENV_NEGATIVE_CACHE_TTL_SECONDS,
                          DEFAULT_NEGATIVE_CACHE_TTL_SECONDS)
        )
        self._negative_ttl = max(0, int(negative_ttl))
        self._day_provider = day_provider or (
            lambda: datetime.now(timezone.utc).date()
        )
        self._time_provider = time_provider or time.monotonic
        self._cache: Dict[tuple, tuple] = {}
        self._negative: Dict[tuple, tuple] = {}
        self._credits_used = 0
        self._credits_day = self._day_provider()

    # -- credit guard ----------------------------------------------------
    @property
    def credits_used_today(self) -> int:
        """Credits spent on the current UTC day (0 when uncapped)."""
        self._roll_day()
        return self._credits_used

    @property
    def daily_budget(self) -> Optional[int]:
        """The configured daily credit budget, or None when uncapped."""
        return self._daily_budget

    def _roll_day(self) -> None:
        today = self._day_provider()
        if today != self._credits_day:
            self._credits_day = today
            self._credits_used = 0

    def _budget_spent(self) -> bool:
        if self._daily_budget is None:
            return False
        self._roll_day()
        return self._credits_used >= self._daily_budget

    # -- cache -----------------------------------------------------------
    def _cached_bars(self, key: tuple):
        entry = self._cache.get(key)
        if entry is None:
            return None
        expires_at, bars = entry
        if self._time_provider() >= expires_at:
            del self._cache[key]
            return None
        return bars

    def _negative_message(self, key: tuple):
        entry = self._negative.get(key)
        if entry is None:
            return None
        expires_at, message = entry
        if self._time_provider() >= expires_at:
            del self._negative[key]
            return None
        return message

    # -- public read -----------------------------------------------------
    def candles(self, symbol: str, timeframe: str = "M15",
                count: int = 300) -> Dict[str, Any]:
        """Chronological canonical bars for one symbol, plus accounting.

        Raises ``ValueError`` on a caller error (missing symbol, unknown
        timeframe, count outside 1..5000) and ``CloudCandlesError`` on
        anything else (no key, budget spent, unmappable/invalid symbol,
        provider failure, empty bars). A refused call never spends a
        credit and never touches the network when the refusal is known
        locally (no key, budget spent, negative-cached symbol).
        """
        raw_symbol = str(symbol or "").strip()
        if not raw_symbol:
            raise ValueError("symbol is required")
        if not is_known_timeframe(timeframe):
            raise ValueError("unknown timeframe %r" % (timeframe,))
        sym = canonical_symbol(raw_symbol)
        tf = canonical_timeframe(timeframe)
        interval = TIMEFRAME_TO_INTERVAL.get(tf)
        if interval is None:
            raise ValueError(
                "no Twelve Data interval for timeframe %r" % (timeframe,)
            )
        try:
            n = int(count)
        except (TypeError, ValueError):
            raise ValueError(
                "count must be an integer, got %r" % (count,)) from None
        if n < 1 or n > 5000:
            raise ValueError("count must be 1..5000, got %r" % (count,))
        try:
            # Validate the mapping before touching the client: an
            # unmappable symbol is a 404 with no call and no spend. The
            # client maps again internally; this call is pure and local.
            to_twelvedata_symbol(sym)
        except ValueError as exc:
            raise CloudCandlesError(
                "no Twelve Data mapping for symbol %r" % (sym,),
                404,
            ) from exc
        negative_key = (sym, interval)
        refused = self._negative_message(negative_key)
        if refused is not None:
            raise CloudCandlesError(refused, 404)
        cache_key = (sym, interval, n)
        bars = self._cached_bars(cache_key)
        if bars is not None:
            return self._result(sym, tf, bars, cached=True)
        check = getattr(self._client, "has_api_key", None)
        if check is not None and not bool(check()):
            raise CloudCandlesError(
                "TWELVEDATA_API_KEY is not set. Add it to the cloud .env "
                "(TWELVEDATA_API_KEY=<the key connected as "
                "custom.twelvedata>) and restart the cloud backend so the "
                "process picks it up.",
                503,
            )
        if self._budget_spent():
            raise CloudCandlesError(
                "Twelve Data daily credit budget spent", 503)
        # Count before the call (bundle 3.2): the guard must never
        # under-count actual spend. A failed call may over-count by
        # one credit, which fails safe toward the MT5 fallback.
        self._roll_day()
        self._credits_used += 1
        try:
            raw_bars = self._client.time_series(
                sym, interval=interval, outputsize=n)
        except ValueError as exc:
            # The client maps the symbol itself; an unmappable symbol is
            # a 404, raised before any network call and before any spend.
            raise CloudCandlesError(
                "no Twelve Data mapping for symbol %r" % (sym,),
                404,
            ) from exc
        except TwelveDataError as exc:
            if _is_invalid_symbol_error(exc):
                message = str(exc)
                if self._negative_ttl > 0:
                    self._negative[negative_key] = (
                        self._time_provider() + self._negative_ttl, message)
                raise CloudCandlesError(message, 404) from exc
            raise CloudCandlesError(str(exc), 503) from exc
        if not raw_bars:
            raise CloudCandlesError(
                "Twelve Data returned no bars for %s" % sym, 503)
        # Same batch-level future-bar guard as the device feed
        # (operations.twelvedata_feed.reject_future_batch): a newest
        # bar stamped ahead of the UTC wall clock cannot be real.
        # Fail closed as a 503 so the device CloudFeed falls back
        # to its own feeds; the batch is never cached. Checked
        # here, on the raw bars, before any bar is converted or
        # cached (cached bars were guarded on their first fetch).
        try:
            reject_future_batch(sym, interval, raw_bars, source="cloud candles")
        except TwelveDataError as exc:
            raise CloudCandlesError(str(exc), 503) from exc
        bars = [self._to_bar(sym, bar) for bar in reversed(raw_bars)]
        if self._cache_ttl > 0:
            self._cache[cache_key] = (
                self._time_provider() + self._cache_ttl, bars)
        return self._result(sym, tf, bars, cached=False)

    def _result(self, symbol: str, timeframe: str, bars: List[dict],
                *, cached: bool) -> Dict[str, Any]:
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "candles": bars,
            "cached": bool(cached),
            "credits_used_today": self.credits_used_today,
            "daily_credit_budget": self._daily_budget,
        }

    @staticmethod
    def _to_bar(symbol: str, bar: dict) -> dict:
        try:
            return {
                "time": twelvedata_bar_time(bar.get("datetime")),
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": float(bar["close"]),
                "volume": float(bar.get("volume") or 1.0),
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise CloudCandlesError(
                "Twelve Data returned a malformed bar for %s: %s"
                % (symbol, exc),
                503,
            ) from exc


def _is_invalid_symbol_error(exc: Exception) -> bool:
    """Whether a Twelve Data failure means "this symbol is not servable".

    Twelve Data answers an unservable symbol with HTTP 404 or with a
    message naming the symbol parameter as missing or invalid. Any other
    failure (network, rate limit, server error) is transient and must be
    retried promptly, never negative-cached.
    """
    text = str(exc).lower()
    if "http 404" in text or "code 404" in text:
        return True
    return "invalid" in text and "symbol" in text


# -- process singleton ---------------------------------------------------
_SERVICE: Optional[CloudCandleService] = None


def get_cloud_candle_service() -> CloudCandleService:
    """The process-wide candle service (one cache, one credit guard)."""
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = CloudCandleService()
    return _SERVICE


__all__ = ["CloudCandlesError", "CloudCandleService",
           "get_cloud_candle_service"]
