"""Provider-neutral FX/Crypto research bars; no network or execution path."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import re
import statistics
from typing import Any, Mapping, Optional, Sequence, Tuple

from core.market_plane import canonical_timeframe, is_known_timeframe
from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY

MAX_MARKET_BARS = 500
MAX_MARKET_EVIDENCE_BYTES = 262_144
_SOURCE_ID = re.compile(r"[a-z0-9][a-z0-9._-]*\Z")
_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9._/-]{0,31}\Z")


@dataclass(frozen=True)
class ResearchMarketBar:
    time: float
    open: float
    high: float
    low: float
    close: float
    volume: Optional[float] = None
    tick_volume: Optional[float] = None

    def as_dict(self) -> dict[str, float]:
        row = {
            "time": self.time,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
        }
        if self.volume is not None:
            row["volume"] = self.volume
        if self.tick_volume is not None:
            row["tick_volume"] = self.tick_volume
        return row


@dataclass(frozen=True)
class ResearchMarketWindow:
    source_id: str
    market_type: str
    provider: str
    source_uri: str
    symbol: str
    timeframe: str
    fetched_at: float
    bars: Tuple[ResearchMarketBar, ...]

    @property
    def data_as_of(self) -> float:
        return self.bars[-1].time

    def evidence_payload(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "market_type": self.market_type,
            "provider": self.provider,
            "source_uri": self.source_uri,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "fetched_at": self.fetched_at,
            "data_as_of": self.data_as_of,
            "bars": [bar.as_dict() for bar in self.bars],
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.evidence_payload(),
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

    @property
    def payload_hash(self) -> str:
        return market_payload_hash(self.evidence_payload())


def _text(value: Any, field: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise ValueError(f"{field} is required")
    return result


def market_payload_hash(payload: Mapping[str, Any]) -> str:
    """Hash normalized content, ignoring capture-time-only plane metadata."""
    canonical = dict(payload)
    canonical.pop("fetched_at", None)
    provenance = canonical.get("market_plane")
    if isinstance(provenance, Mapping):
        canonical["market_plane"] = {
            key: value for key, value in provenance.items()
            if key not in ("read_at", "freshness")
        }
    encoded = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def summarize_market_window(window: ResearchMarketWindow) -> dict[str, Any]:
    """Return bounded, reproducible OHLCV descriptives without raw bars."""
    def finite(value: float, metric: str) -> float:
        if not math.isfinite(value):
            raise ValueError(f"{metric} is not finite for this market window")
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
    except OverflowError as exc:
        raise ValueError("market summary metrics overflowed") from exc

    return {
        "method": "market_window_descriptives_v1",
        "source_id": window.source_id,
        "provider": window.provider,
        "symbol": window.symbol,
        "timeframe": window.timeframe,
        "bar_count": len(bars),
        "first_bar_at": bars[0].time,
        "last_bar_at": bars[-1].time,
        "data_as_of": window.data_as_of,
        "window_hash": window.payload_hash,
        "metrics": {
            "close_change_fraction": finite(
                bars[-1].close / bars[0].close - 1.0,
                "close_change_fraction"),
            "up_close_steps": sum(value > 0 for value in returns),
            "down_close_steps": sum(value < 0 for value in returns),
            "unchanged_close_steps": sum(value == 0 for value in returns),
            "mean_intrabar_range_fraction": mean_range,
            "mean_absolute_close_change_fraction": mean_absolute_change,
            "sample_std_close_change_fraction": sample_std,
            "max_close_drawdown_fraction": finite(
                max_drawdown, "max_close_drawdown_fraction"),
        },
        "is_authorisation": IS_AUTHORISATION,
        "trade_authority": TRADE_AUTHORITY,
        "read_only": True,
    }


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite number")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{field} must be a finite number")
    return result


def _timestamp(value: Any, field: str) -> float:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(
                f"{field} must be epoch seconds or timezone-aware ISO-8601"
            ) from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(f"{field} ISO-8601 timestamp must include a timezone")
        result = parsed.timestamp()
    else:
        result = _number(value, field)
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{field} must be a positive timestamp")
    return result


def normalize_market_bars(
    *,
    source_id: str,
    market_type: str,
    provider: str,
    source_uri: str,
    symbol: str,
    timeframe: str,
    fetched_at: Any,
    bars: Sequence[Mapping[str, Any]],
) -> ResearchMarketWindow:
    """Validate already-fetched bars against registered-source metadata.

    This function is deterministic and offline. It validates shape and
    provenance, but does not claim that a syntactically valid symbol is
    actually listed by a venue; the caller must check the source registry's
    declared market coverage before ingesting the returned window.
    """
    clean_source = _text(source_id, "source_id")
    if not _SOURCE_ID.fullmatch(clean_source):
        raise ValueError("source_id must be a canonical lowercase slug")
    clean_type = _text(market_type, "market_type").lower()
    if clean_type not in ("fx", "crypto"):
        raise ValueError("market_type must be fx or crypto")
    clean_provider = _text(provider, "provider")
    clean_uri = _text(source_uri, "source_uri")
    clean_symbol = _text(symbol, "symbol").upper()
    if not _SYMBOL.fullmatch(clean_symbol):
        raise ValueError("symbol must use a supported market-symbol format")
    clean_frame = _text(timeframe, "timeframe")
    if not is_known_timeframe(clean_frame):
        raise ValueError(f"unsupported timeframe {clean_frame!r}")
    clean_frame = canonical_timeframe(clean_frame)
    if (isinstance(bars, (str, bytes)) or not isinstance(bars, Sequence)
            or not bars):
        raise ValueError("bars must contain at least one normalized OHLC row")
    if len(bars) > MAX_MARKET_BARS:
        raise ValueError(f"bars cannot exceed {MAX_MARKET_BARS} rows")

    normalized = []
    previous_time = 0.0
    for index, row in enumerate(bars):
        if not isinstance(row, Mapping):
            raise ValueError(f"bars[{index}] must be an object")
        stamp = _timestamp(row.get("time"), f"bars[{index}].time")
        if stamp <= previous_time:
            raise ValueError("bar times must be strictly increasing and unique")
        prices = {
            name: _number(row.get(name), f"bars[{index}].{name}")
            for name in ("open", "high", "low", "close")
        }
        if any(price <= 0 for price in prices.values()):
            raise ValueError(f"bars[{index}] prices must be positive")
        if (prices["high"] < max(prices["open"], prices["close"])
                or prices["low"] > min(prices["open"], prices["close"])
                or prices["low"] > prices["high"]):
            raise ValueError(f"bars[{index}] has inconsistent OHLC values")

        volume = None
        tick_volume = None
        if row.get("volume") is not None:
            volume = _number(row["volume"], f"bars[{index}].volume")
            if volume < 0:
                raise ValueError(f"bars[{index}].volume cannot be negative")
        if row.get("tick_volume") is not None:
            tick_volume = _number(
                row["tick_volume"], f"bars[{index}].tick_volume")
            if tick_volume < 0:
                raise ValueError(
                    f"bars[{index}].tick_volume cannot be negative")
        normalized.append(ResearchMarketBar(
            time=stamp, **prices, volume=volume, tick_volume=tick_volume))
        previous_time = stamp

    fetched = _timestamp(fetched_at, "fetched_at")
    if fetched < normalized[-1].time:
        raise ValueError("fetched_at cannot precede the latest bar")
    window = ResearchMarketWindow(
        source_id=clean_source,
        market_type=clean_type,
        provider=clean_provider,
        source_uri=clean_uri,
        symbol=clean_symbol,
        timeframe=clean_frame,
        fetched_at=fetched,
        bars=tuple(normalized),
    )
    encoded = json.dumps(
        window.evidence_payload(), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_MARKET_EVIDENCE_BYTES:
        raise ValueError("normalized market evidence exceeds the 262144-byte limit")
    return window
