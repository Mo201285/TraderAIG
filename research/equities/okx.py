"""Read-only access to OKX's public X-stock spot market data."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from typing import Any, Callable, Dict, List, Mapping
from urllib.parse import urlencode

from research.equities.market_data import EquityMarketWindow, normalize_equity_bars

_BASE_URL = "https://www.okx.com/api/v5"
_INSTRUMENT_ID = re.compile(
    r"X(?P<symbol>[A-Z][A-Z0-9.]{0,9})-(?P<quote>USDT|USDC)\Z")
_OKX_BARS = {
    "M1": "1m",
    "M3": "3m",
    "M5": "5m",
    "M15": "15m",
    "M30": "30m",
    "H1": "1H",
    "H2": "2H",
    "H4": "4H",
    "H6": "6Hutc",
    "H12": "12Hutc",
    "D1": "1Dutc",
    "W1": "1Wutc",
}


class OkxMarketDataError(RuntimeError):
    """The public provider could not return a trustworthy market-data result."""


def _curl_get_json(url: str) -> Mapping[str, Any]:
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        raise OkxMarketDataError("curl is required for OKX public market data")
    try:
        result = subprocess.run(
            [curl, "-4", "-sS", "--fail", "--max-time", "12", url],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OkxMarketDataError("OKX public market request failed") from exc
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise OkxMarketDataError("OKX returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise OkxMarketDataError("OKX returned an unexpected response")
    return payload


class OKXPublicMarketData:
    """Fetch only public instrument metadata and confirmed OHLCV bars."""

    def __init__(
        self,
        request_json: Callable[[str], Mapping[str, Any]] = _curl_get_json,
    ) -> None:
        self._request_json = request_json

    def _get(
        self,
        path: str,
        params: Mapping[str, str],
        *,
        allow_empty: bool = False,
    ) -> List[Any]:
        query = urlencode(params)
        payload = self._request_json(f"{_BASE_URL}{path}?{query}")
        if str(payload.get("code", "")) != "0":
            raise OkxMarketDataError("OKX rejected the public market-data request")
        rows = payload.get("data")
        if not isinstance(rows, list) or (not rows and not allow_empty):
            raise OkxMarketDataError("OKX returned no public market data")
        return rows

    def list_instruments(self) -> List[Dict[str, Any]]:
        rows = self._get(
            "/public/instruments", {"instType": "SPOT"}, allow_empty=True)
        instruments = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            instrument_id = str(row.get("instId") or "").upper()
            match = _INSTRUMENT_ID.fullmatch(instrument_id)
            if not match or str(row.get("state") or "").lower() != "live":
                continue
            if (str(row.get("baseCcy") or "").upper()
                    != "X" + match.group("symbol")
                    or str(row.get("quoteCcy") or "").upper()
                    != match.group("quote")):
                continue
            instruments.append({
                "market_id": instrument_id,
                "symbol": match.group("symbol"),
                "quote_currency": match.group("quote"),
                "state": "live",
                "tick_size": row.get("tickSz"),
                "lot_size": row.get("lotSz"),
                "listed_at": row.get("listTime"),
            })
        return sorted(instruments, key=lambda item: item["market_id"])

    def fetch_window(
        self,
        market_id: str,
        timeframe: str = "D1",
        limit: int = 100,
    ) -> EquityMarketWindow:
        clean_market_id = str(market_id or "").strip().upper()
        match = _INSTRUMENT_ID.fullmatch(clean_market_id)
        if not match:
            raise ValueError("market_id must be an OKX X-stock spot instrument")
        if timeframe not in _OKX_BARS:
            raise ValueError(
                f"timeframe must be one of {', '.join(_OKX_BARS)}")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 30 <= limit <= 300:
            raise ValueError("limit must be an integer from 30 through 300")

        instrument = next(
            (row for row in self.list_instruments()
             if row["market_id"] == clean_market_id),
            None,
        )
        if instrument is None:
            raise ValueError("market_id is not a live OKX X-stock spot instrument")

        bar = _OKX_BARS[timeframe]
        rows = self._get(
            "/market/candles",
            {"instId": clean_market_id, "bar": bar, "limit": str(limit)},
        )
        normalized = []
        for row in reversed(rows):
            if not isinstance(row, list) or len(row) < 9 or str(row[8]) != "1":
                continue
            try:
                normalized.append({
                    "time": float(row[0]) / 1000.0,
                    "open": row[1],
                    "high": row[2],
                    "low": row[3],
                    "close": row[4],
                    "volume": row[5],
                })
            except (TypeError, ValueError, OverflowError) as exc:
                raise OkxMarketDataError(
                    "OKX returned a malformed confirmed candle") from exc
        if not normalized:
            raise OkxMarketDataError("OKX returned no confirmed candles")

        source_uri = (
            f"{_BASE_URL}/market/candles?"
            + urlencode({
                "instId": clean_market_id,
                "bar": bar,
                "limit": str(limit),
            })
        )
        try:
            return normalize_equity_bars(
                source_id="okx-xstocks-public",
                provider="OKX public market API",
                source_uri=source_uri,
                instrument_type="tokenized_equity",
                symbol=instrument["symbol"],
                exchange="OKX",
                currency=instrument["quote_currency"],
                timeframe=timeframe,
                session_timezone="UTC",
                price_adjustment="unknown",
                delayed=None,
                fetched_at=time.time(),
                bars=normalized,
            )
        except ValueError as exc:
            raise OkxMarketDataError(
                "OKX confirmed candles failed research-data validation") from exc
