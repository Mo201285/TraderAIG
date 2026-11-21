"""Read-only descriptive analysis for validated OKX daily research evidence."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping
from typing import Any, Optional

from research.equities.daily_validation import validate_okx_daily_window
from research.equities.market_data import normalize_equity_bars
from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY


def summarize_okx_daily_evidence(
    market_data: Mapping[str, Any],
    evidence_content_hash: Optional[str],
) -> dict[str, Any]:
    """Revalidate a stored D1 window and return non-predictive descriptives."""
    market_id = market_data.get("market_id")
    raw_window = market_data.get("window")
    stored_validation = market_data.get("validation")
    if not isinstance(raw_window, Mapping):
        raise ValueError("stored daily window is missing")
    if not isinstance(stored_validation, Mapping):
        raise ValueError("stored daily validation is missing")

    window = normalize_equity_bars(
        source_id=raw_window.get("source_id"),
        provider=raw_window.get("provider"),
        source_uri=raw_window.get("source_uri"),
        instrument_type=raw_window.get("instrument_type"),
        symbol=raw_window.get("symbol"),
        exchange=raw_window.get("exchange"),
        currency=raw_window.get("currency"),
        timeframe=raw_window.get("timeframe"),
        session_timezone=raw_window.get("session_timezone"),
        price_adjustment=raw_window.get("price_adjustment"),
        delayed=raw_window.get("delayed"),
        fetched_at=raw_window.get("fetched_at"),
        bars=raw_window.get("bars"),
    )
    validation = validate_okx_daily_window(str(market_id or ""), window)
    window_hash = validation["content_hash"]
    if (stored_validation.get("content_hash") != window_hash
            or evidence_content_hash != window_hash):
        raise ValueError("stored daily evidence hash does not match its window")

    def finite(value: float, metric: str) -> float:
        if not math.isfinite(value):
            raise ValueError(f"{metric} is not finite for this daily window")
        return value

    bars = window.bars
    ranges = [
        finite((bar.high - bar.low) / bar.open,
               "mean_intrabar_range_fraction")
        for bar in bars
    ]
    returns = [
        finite(current.close / previous.close - 1.0,
               "close_change_fraction")
        for previous, current in zip(bars, bars[1:])
    ]
    peak = bars[0].close
    max_drawdown = 0.0
    for bar in bars[1:]:
        peak = max(peak, bar.close)
        max_drawdown = min(max_drawdown, bar.close / peak - 1.0)

    try:
        mean_range = finite(statistics.fmean(ranges),
                            "mean_intrabar_range_fraction")
        mean_absolute_change = (
            finite(statistics.fmean(abs(value) for value in returns),
                   "mean_absolute_close_change_fraction")
            if returns else None
        )
        sample_std = (
            finite(statistics.stdev(returns),
                   "sample_std_close_change_fraction")
            if len(returns) >= 2 else None
        )
        close_change = finite(
            bars[-1].close / bars[0].close - 1.0,
            "close_change_fraction")
        max_drawdown = finite(max_drawdown, "max_close_drawdown_fraction")
    except OverflowError as exc:
        raise ValueError("daily summary metrics overflowed") from exc

    return {
        "method": "okx_daily_window_descriptives_v1",
        "source_id": window.source_id,
        "provider": window.provider,
        "symbol": window.symbol,
        "timeframe": window.timeframe,
        "bar_count": len(bars),
        "first_bar_at": bars[0].time,
        "last_bar_at": bars[-1].time,
        "data_as_of": window.data_as_of,
        "window_hash": window_hash,
        "metrics": {
            "close_change_fraction": close_change,
            "up_close_steps": sum(value > 0 for value in returns),
            "down_close_steps": sum(value < 0 for value in returns),
            "unchanged_close_steps": sum(value == 0 for value in returns),
            "mean_intrabar_range_fraction": mean_range,
            "mean_absolute_close_change_fraction": mean_absolute_change,
            "sample_std_close_change_fraction": sample_std,
            "max_close_drawdown_fraction": max_drawdown,
        },
        "is_authorisation": IS_AUTHORISATION,
        "trade_authority": TRADE_AUTHORITY,
        "read_only": True,
    }
