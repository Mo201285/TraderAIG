"""Provider-neutral input contract for equity-linked research bars.

This boundary accepts data already obtained by an approved provider. It does
not fetch, persist, publish to the live MarketPlane, or authorize execution.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse

from core.market_plane import is_known_timeframe
from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY

_EQUITY_SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}\Z")
_SOURCE_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_CURRENCY = re.compile(r"(?:[A-Z]{3}|USDT|USDC)\Z")
_INSTRUMENT_TYPES = frozenset({
    "listed_equity",
    "tokenized_equity",
    "equity_cfd",
})
_PRICE_ADJUSTMENTS = frozenset({
    "unadjusted",
    "split_adjusted",
    "split_and_dividend_adjusted",
    "unknown",
})


@dataclass(frozen=True)
class EquityBar:
    """OHLCV bar preserving traded volume without inventing tick volume."""

    time: float
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class EquityMarketWindow:
    """Validated bars with the provider and instrument context kept attached."""

    source_id: str
    provider: str
    source_uri: str
    instrument_type: str
    symbol: str
    exchange: str
    currency: str
    timeframe: str
    session_timezone: str
    price_adjustment: str
    delayed: Optional[bool]
    fetched_at: float
    bars: Tuple[EquityBar, ...]

    @property
    def data_as_of(self) -> float:
        return self.bars[-1].time

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "provider": self.provider,
            "source_uri": self.source_uri,
            "instrument_type": self.instrument_type,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "currency": self.currency,
            "timeframe": self.timeframe,
            "session_timezone": self.session_timezone,
            "price_adjustment": self.price_adjustment,
            "delayed": self.delayed,
            "fetched_at": self.fetched_at,
            "data_as_of": self.data_as_of,
            "bars": [
                {
                    "time": bar.time,
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "volume": bar.volume,
                }
                for bar in self.bars
            ],
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }


def _required_text(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{name} is required")
    return text


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _epoch_seconds(value: Any, name: str) -> float:
    if isinstance(value, str):
        text = value.strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(
                f"{name} must be epoch seconds or an ISO-8601 timestamp"
            ) from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(f"{name} ISO-8601 timestamp must include a timezone")
        stamp = parsed.timestamp()
    else:
        stamp = _finite_number(value, name)
    if not math.isfinite(stamp) or stamp <= 0:
        raise ValueError(f"{name} must be a positive timestamp")
    return stamp


def normalize_equity_bars(
    *,
    source_id: str,
    provider: str,
    source_uri: str,
    instrument_type: str,
    symbol: str,
    exchange: str,
    currency: str,
    timeframe: str,
    session_timezone: str,
    price_adjustment: str,
    fetched_at: Any,
    bars: Sequence[Mapping[str, Any]],
    delayed: Optional[bool] = None,
) -> EquityMarketWindow:
    """Validate normalized OHLCV rows for research; never infer missing facts.

    Bar ``time`` values are epoch seconds or timezone-aware ISO-8601 strings.
    Input order must already be strictly chronological. The ticker syntax is
    checked, but this function does not claim that a symbol is exchange-listed;
    membership must come from the registered provider's instrument universe.
    The caller must resolve ``source_id`` through the source registry before
    any persistence or API ingestion; this pure validator checks its shape only.
    """
    clean_source_id = _required_text(source_id, "source_id")
    if not _SOURCE_ID.fullmatch(clean_source_id):
        raise ValueError("source_id must be a canonical lowercase slug")

    clean_provider = _required_text(provider, "provider")
    clean_uri = _required_text(source_uri, "source_uri")
    parsed_uri = urlparse(clean_uri)
    if parsed_uri.scheme != "https" or not parsed_uri.netloc:
        raise ValueError("source_uri must be an absolute HTTPS URL")

    clean_instrument_type = _required_text(
        instrument_type, "instrument_type").lower()
    if clean_instrument_type not in _INSTRUMENT_TYPES:
        raise ValueError(
            "instrument_type must be one of "
            + ", ".join(sorted(_INSTRUMENT_TYPES))
        )

    clean_symbol = _required_text(symbol, "symbol").upper()
    if not _EQUITY_SYMBOL.fullmatch(clean_symbol):
        raise ValueError("symbol must use a supported US equity ticker format")

    clean_exchange = _required_text(exchange, "exchange").upper()
    clean_currency = _required_text(currency, "currency").upper()
    if not _CURRENCY.fullmatch(clean_currency):
        raise ValueError(
            "currency must be a three-letter code, USDT, or USDC")

    clean_timeframe = _required_text(timeframe, "timeframe").upper()
    if not is_known_timeframe(clean_timeframe):
        raise ValueError(f"unsupported timeframe {clean_timeframe!r}")

    clean_timezone = _required_text(session_timezone, "session_timezone")
    clean_adjustment = _required_text(
        price_adjustment, "price_adjustment").lower()
    if clean_adjustment not in _PRICE_ADJUSTMENTS:
        raise ValueError(
            "price_adjustment must be one of "
            + ", ".join(sorted(_PRICE_ADJUSTMENTS))
        )
    if delayed is not None and not isinstance(delayed, bool):
        raise ValueError("delayed must be true, false, or unknown")

    if isinstance(bars, (str, bytes)) or not bars:
        raise ValueError("bars must contain at least one normalized OHLCV row")

    normalized = []
    previous_time = 0.0
    for index, row in enumerate(bars):
        if not isinstance(row, Mapping):
            raise ValueError(f"bars[{index}] must be an object")

        stamp = _epoch_seconds(row.get("time"), f"bars[{index}].time")
        if stamp <= previous_time:
            raise ValueError("bar times must be strictly increasing and unique")

        prices = {
            name: _finite_number(row.get(name), f"bars[{index}].{name}")
            for name in ("open", "high", "low", "close")
        }
        volume = _finite_number(row.get("volume"), f"bars[{index}].volume")
        if any(value <= 0 for value in prices.values()):
            raise ValueError(f"bars[{index}] prices must be positive")
        if volume < 0:
            raise ValueError(f"bars[{index}].volume cannot be negative")
        if (prices["high"] < max(prices["open"], prices["close"])
                or prices["low"] > min(prices["open"], prices["close"])
                or prices["low"] > prices["high"]):
            raise ValueError(f"bars[{index}] has inconsistent OHLC values")

        normalized.append(EquityBar(
            time=stamp,
            open=prices["open"],
            high=prices["high"],
            low=prices["low"],
            close=prices["close"],
            volume=volume,
        ))
        previous_time = stamp

    return EquityMarketWindow(
        source_id=clean_source_id,
        provider=clean_provider,
        source_uri=clean_uri,
        instrument_type=clean_instrument_type,
        symbol=clean_symbol,
        exchange=clean_exchange,
        currency=clean_currency,
        timeframe=clean_timeframe,
        session_timezone=clean_timezone,
        price_adjustment=clean_adjustment,
        delayed=delayed,
        fetched_at=_epoch_seconds(fetched_at, "fetched_at"),
        bars=tuple(normalized),
    )
