"""Reproducible, read-only integrity checks for OKX UTC daily X-stock bars."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import re
from urllib.parse import parse_qs, urlparse

from research.equities.market_data import EquityMarketWindow
from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY

VALIDATION_VERSION = "okx_utc_daily_integrity_v1"
OKX_DAILY_EVIDENCE_TOPIC = "tokenized_equity_daily_window"
_MARKET_ID = re.compile(r"X[A-Z][A-Z0-9.]{0,9}-(?:USDT|USDC)\Z")
_MAX_DAILY_BARS = 300


def validate_okx_daily_window(
    market_id: str,
    window: EquityMarketWindow,
) -> dict:
    """Validate daily-bar structure and provenance, not strategy performance.

    Missing UTC dates are reported as observations only: this validator does
    not assume an exchange session calendar for tokenized equities.
    """
    clean_market_id = str(market_id or "").strip().upper()
    if not _MARKET_ID.fullmatch(clean_market_id):
        raise ValueError("market_id must be an OKX X-stock spot instrument")
    if window.source_id != "okx-xstocks-public":
        raise ValueError("window is not from the OKX X-stock source")
    if window.instrument_type != "tokenized_equity":
        raise ValueError("window is not a tokenized-equity instrument")
    if window.exchange.upper() != "OKX":
        raise ValueError("window exchange must be OKX")
    if window.timeframe.upper() != "D1":
        raise ValueError("daily validation requires timeframe D1")
    if window.session_timezone.upper() != "UTC":
        raise ValueError("daily validation requires UTC bar timestamps")
    if window.currency.upper() not in ("USDT", "USDC"):
        raise ValueError("OKX X-stock quote currency must be USDT or USDC")

    source = urlparse(window.source_uri)
    if (
        source.scheme != "https"
        or source.netloc.lower() != "www.okx.com"
        or source.path != "/api/v5/market/candles"
        or parse_qs(source.query).get("instId") != [clean_market_id]
        or parse_qs(source.query).get("bar") != ["1Dutc"]
    ):
        raise ValueError("window provenance does not match the OKX market ID")
    if not window.bars or len(window.bars) > _MAX_DAILY_BARS:
        raise ValueError(
            f"daily validation requires 1 through {_MAX_DAILY_BARS} bars")

    dates = []
    previous_timestamp = 0.0
    for index, bar in enumerate(window.bars):
        timestamp = bar.time
        if not math.isfinite(timestamp) or timestamp <= previous_timestamp:
            raise ValueError("daily bars must have increasing finite timestamps")
        if not timestamp.is_integer():
            raise ValueError(f"bars[{index}] timestamp must be a whole UTC second")
        moment = datetime.fromtimestamp(timestamp, timezone.utc)
        if (moment.hour, moment.minute, moment.second, moment.microsecond) != (
            0, 0, 0, 0
        ):
            raise ValueError(
                f"bars[{index}] must start at 00:00:00 UTC for D1 semantics")
        dates.append(moment.date())
        previous_timestamp = timestamp

    if len(set(dates)) != len(dates):
        raise ValueError("daily bars must represent unique UTC calendar dates")
    if window.fetched_at < window.bars[-1].time:
        raise ValueError("fetched_at cannot precede the latest daily bar")

    missing_days = sum(
        (current - previous).days - 1
        for previous, current in zip(dates, dates[1:])
    )
    content = {
        "validation_version": VALIDATION_VERSION,
        "market_id": clean_market_id,
        "source_id": window.source_id,
        "provider": window.provider,
        "source_uri": window.source_uri,
        "instrument_type": window.instrument_type,
        "symbol": window.symbol,
        "exchange": window.exchange,
        "currency": window.currency,
        "timeframe": window.timeframe,
        "session_timezone": window.session_timezone,
        "price_adjustment": window.price_adjustment,
        "delayed": window.delayed,
        "bars": [
            {
                "time": bar.time,
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "volume": bar.volume,
            }
            for bar in window.bars
        ],
    }
    encoded = json.dumps(
        content, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")

    return {
        "validation_version": VALIDATION_VERSION,
        "status": "structurally_valid",
        "scope": "daily_bar_structure_and_provenance_only",
        "market_id": clean_market_id,
        "timeframe": "D1",
        "session_timezone": "UTC",
        "bar_count": len(window.bars),
        "first_bar_date": dates[0].isoformat(),
        "last_bar_date": dates[-1].isoformat(),
        "observed_missing_utc_calendar_days": missing_days,
        "calendar_gaps_are_observations_only": True,
        "session_calendar_verified": False,
        "price_adjustment": window.price_adjustment,
        "delayed": window.delayed,
        "strategy_performance_validated": False,
        "content_hash": hashlib.sha256(encoded).hexdigest(),
        "production_asset_eligibility": {
            "eligible": False,
            "reason": "tokenized_equity_research_only",
        },
        "read_only": True,
        "is_authorisation": IS_AUTHORISATION,
        "trade_authority": TRADE_AUTHORITY,
    }
