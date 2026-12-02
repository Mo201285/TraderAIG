"""Twelve Data candle feed for the market plane (unified market data).

The feed is a ``CandleFetcher``: ``fetcher(symbol, timeframe, count)``
returns chronological canonical ``Candle`` objects, the same contract as
``MT5Adapter.fetch_candles``. Twelve Data is the primary source for every
symbol class (Forex, indices, metals, crypto).

The feed serves Twelve Data only and raises on any failure (no key, API
error, no bars, budget spent, unmappable symbol). It never falls back
internally: the market plane tries its registered feeds in rank order, so
an MT5 fallback publish re-owns the window visibly and the window's source
is always the feed whose bars it actually holds. A feed that labelled
another feed's bars as its own would break the re-validation gate — the
Dec 3 dual-feed comparison would be meaningless.

Credits: Twelve Data charges 1 credit per symbol per ``time_series`` call.
The budget is counted conservatively (one credit per call that reaches the
client, cache hits included) and resets on the UTC day boundary.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

from core.contracts import Candle
from core.logging import get_logger
from core.market_plane import canonical_symbol, canonical_timeframe
from operations.twelvedata_client import TwelveDataClient, TwelveDataError

log = get_logger("twelvedata_feed")

#: Plane timeframe -> Twelve Data interval (same table as the strategy lab).
TIMEFRAME_TO_INTERVAL: Dict[str, str] = {
    "M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
    "M45": "45min", "H1": "1h", "H2": "2h", "H4": "4h", "H8": "8h",
    "D1": "1day", "W1": "1week", "MN1": "1month",
}

#: Daily credit budget, read from the environment when the caller passes none.
ENV_DAILY_CREDIT_BUDGET = "TWELVEDATA_DAILY_CREDIT_BUDGET"


def twelvedata_bar_time(value: str) -> float:
    """Parse a Twelve Data bar datetime to epoch seconds (UTC).

    Intraday bars carry "YYYY-MM-DD HH:MM:SS"; daily+ bars carry
    "YYYY-MM-DD". Same conversion as the strategy lab: true UTC, no shift —
    the plane's bar clock is UTC epoch arithmetic, so a Twelve Data bar
    aligns to its own bar start exactly.
    """
    text = str(value or "").strip()
    parsed = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    if parsed is None:
        raise ValueError("unparseable Twelve Data bar time %r" % (value,))
    return parsed.replace(tzinfo=timezone.utc).timestamp()


class TwelveDataFeed:
    """A ``CandleFetcher`` backed by Twelve Data only (no silent fallback)."""

    def __init__(
        self,
        client: Optional[object] = None,
        daily_credit_budget: Optional[int] = None,
        day_provider: Optional[Callable[[], object]] = None,
    ) -> None:
        self._client = client if client is not None else TwelveDataClient()
        budget = daily_credit_budget
        if budget is None:
            raw = (os.environ.get(ENV_DAILY_CREDIT_BUDGET) or "").strip()
            if raw:
                try:
                    budget = int(raw)
                except ValueError:
                    log.warning(
                        "twelvedata feed: ignoring invalid %s=%r",
                        ENV_DAILY_CREDIT_BUDGET, raw,
                    )
                    budget = None
        self._daily_budget = budget if budget and budget > 0 else None
        self._day_provider = day_provider or (
            lambda: datetime.now(timezone.utc).date()
        )
        self._credits_used = 0
        self._credits_day = self._day_provider()

    @property
    def credits_used_today(self) -> int:
        """Credits spent on the current UTC day (0 when uncapped)."""
        self._roll_day()
        return self._credits_used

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

    def _has_key(self) -> bool:
        check = getattr(self._client, "has_api_key", None)
        if check is None:
            return True
        return bool(check())

    def __call__(
        self, symbol: str, timeframe: str = "M15", count: int = 300,
    ) -> List[Candle]:
        sym = canonical_symbol(symbol)
        tf = canonical_timeframe(timeframe)
        interval = TIMEFRAME_TO_INTERVAL.get(tf)
        if interval is None:
            # A timeframe Twelve Data cannot serve is a caller error: raise
            # instead of serving another feed's bars under this feed's name.
            # The plane may still fall back to a registered feed that can
            # serve it, and the window will honestly say so.
            raise ValueError(
                "no Twelve Data interval for timeframe %r" % (timeframe,)
            )
        if not self._has_key():
            raise TwelveDataError(
                "TWELVEDATA_API_KEY is not set; the plane falls back to "
                "the next registered feed"
            )
        if self._budget_spent():
            raise TwelveDataError("Twelve Data daily credit budget spent")
        bars = self._client.time_series(
            sym, interval=interval, outputsize=int(count) or 300,
        )
        if not bars:
            raise TwelveDataError("Twelve Data returned no bars for %s" % sym)
        self._roll_day()
        self._credits_used += 1
        return [self._to_candle(sym, tf, bar) for bar in reversed(bars)]

    @staticmethod
    def _to_candle(symbol: str, timeframe: str, bar: dict) -> Candle:
        try:
            return Candle(
                symbol=symbol, timeframe=timeframe,
                time=twelvedata_bar_time(bar.get("datetime")),
                open=float(bar["open"]), high=float(bar["high"]),
                low=float(bar["low"]), close=float(bar["close"]),
                volume=float(bar.get("volume") or 1.0),
                tick_volume=float(bar.get("volume") or 1.0),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise TwelveDataError(
                "Twelve Data returned a malformed bar for %s: %s" % (symbol, exc)
            ) from exc
