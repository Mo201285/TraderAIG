"""Twelve Data market-data client: read-only OHLCV + indicators.

Feeds research/strategy generation and chart analysis with market data for
the fixed pairs provider's universe (``operations/pairs.yaml``: forex +
crypto + metal). The provider supplies the pair list; this client supplies
the market data for those pairs. It never trades, never binds a strategy,
and never changes any account.

Authentication
--------------
The API key is read ONLY from the ``TWELVEDATA_API_KEY`` environment
variable. The operator adds that line to the device ``.env`` (it is the
same key the user connected through the secure page as
``custom.twelvedata``). The key is never logged, never printed, and never
written to a file by this module; request URLs (which carry the key as the
``apikey`` query parameter) are never logged either.

API shape (verified live 2026-12-01 via the Muse-side connector)
---------------------------------------------------------------
- Base ``https://api.twelvedata.com``; REST GET, JSON.
- ``/time_series?symbol=EUR/USD&interval=1day&outputsize=30&timezone=UTC&apikey=KEY``
  returns ``{"meta": {...}, "values": [{datetime, open, high, low, close,
  volume}], "status": "ok"}``.
- One endpoint per indicator, e.g. ``/rsi?symbol=EUR/USD&interval=1day&
  time_period=14&outputsize=30&apikey=KEY`` returns ``{"meta": {...},
  "values": [{datetime, rsi}], "status": "ok"}``. The value key is the
  lowercase indicator name.
- Errors are a JSON object with ``code``, ``message`` and ``status`` keys.

Credits: Twelve Data charges API credits per call, so repeated reads of
the same pair + interval are served from a small in-memory TTL cache
(default 300 seconds) instead of hitting the API again.

Dependencies: standard library only (``urllib``). No new packages.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Sequence

log = logging.getLogger(__name__)

API_BASE = "https://api.twelvedata.com"
ENV_API_KEY = "TWELVEDATA_API_KEY"

#: Intervals the Twelve Data API accepts (from its documentation).
INTERVALS = (
    "1min", "5min", "15min", "30min", "45min",
    "1h", "2h", "4h", "8h", "1day", "1week", "1month",
)

#: Default cache lifetime in seconds (5 minutes).
DEFAULT_CACHE_TTL_SECONDS = 300

#: Default HTTP timeout in seconds.
DEFAULT_TIMEOUT_SECONDS = 30

_INDICATOR_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")

#: Numeric fields parsed to float in time-series bars.
_BAR_NUMERIC_FIELDS = ("open", "high", "low", "close", "volume")


class TwelveDataError(RuntimeError):
    """Any failure talking to Twelve Data (missing key, HTTP/API error,
    malformed response). The message never contains the API key."""


#: MT5 index symbol -> Twelve Data index symbol. Indices are not six
#: letters, so the generic rule below cannot map them; the table is explicit
#: on purpose. CANDIDATE map (bundle §5.2): verify every entry live against
#: Twelve Data before relying on it — a wrong entry is worse than a missing
#: one, because the feed would fetch the wrong index.
INDEX_SYMBOL_MAP: Dict[str, str] = {
    "US30": "DJI",
    "US100": "NDX",
    "US500": "SPX",
    "GER30": "DAX",
    "UK100": "FTSE",
    "AUS200": "AXJO",
    "EU50": "STOXX50E",
    "FRA40": "CAC",
}


def to_twelvedata_symbol(mt5_symbol: str) -> str:
    """Map one MT5 symbol to its Twelve Data symbol.

    MT5 symbols are six uppercase letters (three-letter base + three-letter
    quote): ``EURUSD`` -> ``EUR/USD``, ``BTCUSD`` -> ``BTC/USD``,
    ``XAUUSD`` -> ``XAU/USD``. Indices use the explicit ``INDEX_SYMBOL_MAP``
    above. Input is case-insensitive; anything that is neither an index nor
    six alphabetic characters raises ``ValueError``.
    """
    sym = str(mt5_symbol or "").strip().upper()
    if sym in INDEX_SYMBOL_MAP:
        return INDEX_SYMBOL_MAP[sym]
    if len(sym) != 6 or not sym.isalpha():
        raise ValueError(
            "cannot map %r to a Twelve Data symbol: expected six letters "
            "or a known index (e.g. EURUSD, US30)" % (mt5_symbol,)
        )
    return "%s/%s" % (sym[:3], sym[3:])


def provider_symbol_map(symbols: Sequence[str]) -> Dict[str, str]:
    """Map an iterable of MT5 symbols to ``{mt5_symbol: twelvedata_symbol}``.

    The caller passes the provider's list (``operations.pairs_provider.
    provider_symbols()``); this function maps it and does not invent its
    own list. Duplicate or unmappable symbols are skipped with a warning.
    """
    out: Dict[str, str] = {}
    for value in symbols or []:
        sym = str(value or "").strip().upper()
        if not sym or sym in out:
            continue
        try:
            out[sym] = to_twelvedata_symbol(sym)
        except ValueError:
            log.warning("twelvedata: skipping unmappable symbol %r", value)
    return out


def provider_universe_map() -> Dict[str, str]:
    """Map the whole fixed pairs provider universe to Twelve Data symbols.

    Reads the provider's list (``operations.pairs_provider.
    provider_symbols()``) and maps it. The import is lazy so this module
    stays importable without the provider.
    """
    from operations.pairs_provider import provider_symbols

    return provider_symbol_map(provider_symbols())


class TwelveDataClient:
    """Thin read-only Twelve Data client with a TTL cache.

    ``api_key`` defaults to the ``TWELVEDATA_API_KEY`` environment
    variable; a missing or empty key raises ``TwelveDataError`` on the
    first call (not at construction, so importing this module never fails
    for lack of a key). ``opener`` is the ``urlopen`` callable and exists
    only so tests can inject a fake transport; production code never
    passes it.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        opener=None,
    ) -> None:
        self._api_key = api_key if api_key is not None else os.environ.get(ENV_API_KEY, "")
        self._cache_ttl = max(0, int(cache_ttl_seconds))
        self._timeout = timeout_seconds
        self._opener = opener or urllib.request.urlopen
        self._cache: Dict[tuple, tuple] = {}

    # -- cache -----------------------------------------------------------
    def clear_cache(self) -> None:
        """Drop every cached response."""
        self._cache.clear()

    def has_api_key(self) -> bool:
        """True when a non-empty API key is configured (no network call)."""
        return bool((self._api_key or "").strip())

    def _cached(self, key: tuple):
        entry = self._cache.get(key)
        if entry is None:
            return None
        expires_at, payload = entry
        if time.monotonic() >= expires_at:
            del self._cache[key]
            return None
        return payload

    def _store(self, key: tuple, payload) -> None:
        if self._cache_ttl > 0:
            self._cache[key] = (time.monotonic() + self._cache_ttl, payload)

    # -- HTTP ------------------------------------------------------------
    def _require_key(self) -> str:
        key = (self._api_key or "").strip()
        if not key:
            raise TwelveDataError(
                "TWELVEDATA_API_KEY is not set. Add it to the device .env "
                "(TWELVEDATA_API_KEY=<the key connected as custom.twelvedata>) "
                "and restart the backend so the process picks it up."
            )
        return key

    def _get(self, path: str, params: Dict[str, object]) -> dict:
        """GET one Twelve Data endpoint and return the parsed JSON object.

        ``path`` is the endpoint without the leading slash (e.g.
        ``time_series``). The key is sent as the ``apikey`` query
        parameter, matching the registered placement. The full URL is
        never logged.
        """
        key = self._require_key()
        query = dict(params)
        query["apikey"] = key
        url = "%s/%s?%s" % (API_BASE, path, urllib.parse.urlencode(query))
        request = urllib.request.Request(url, method="GET")
        try:
            with self._opener(request, timeout=self._timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise TwelveDataError(
                "Twelve Data HTTP %s on /%s: %s"
                % (exc.code, path, _api_error_message(exc))
            ) from exc
        except urllib.error.URLError as exc:
            raise TwelveDataError(
                "Twelve Data request to /%s failed: %s" % (path, exc.reason)
            ) from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise TwelveDataError(
                "Twelve Data returned a malformed response on /%s" % path
            ) from exc
        if not isinstance(payload, dict):
            raise TwelveDataError(
                "Twelve Data returned an unexpected response on /%s" % path
            )
        if payload.get("status") == "error":
            raise TwelveDataError(
                "Twelve Data API error on /%s: %s"
                % (path, payload.get("message") or payload.get("code") or "unknown error")
            )
        return payload

    # -- public reads ----------------------------------------------------
    def time_series(
        self,
        mt5_symbol: str,
        interval: str = "1day",
        outputsize: int = 30,
    ) -> List[dict]:
        """OHLCV bars for one pair, newest first.

        ``mt5_symbol`` is the provider's symbol (``EURUSD``); ``interval``
        must be one of ``INTERVALS``; ``outputsize`` is 1..5000. Returns
        the ``values`` list with the numeric fields parsed to float
        (``datetime`` stays a string).

        Every request carries ``timezone=UTC`` so intraday bar labels
        are true UTC from the source: Twelve Data defaults to exchange
        time, which resolves to UTC+11 for forex and would stamp every
        forex bar 11 hours ahead. The parameter is hard-coded, not an
        .env setting; daily intervals ignore it (out of scope).
        """
        td_symbol = to_twelvedata_symbol(mt5_symbol)
        interval = _validate_interval(interval)
        outputsize = _validate_outputsize(outputsize)
        cache_key = ("time_series", td_symbol, interval, outputsize)
        cached = self._cached(cache_key)
        if cached is not None:
            return cached
        payload = self._get(
            "time_series",
            {
                "symbol": td_symbol,
                "interval": interval,
                "outputsize": outputsize,
                # True-UTC bar labels from the source (see the
                # docstring): never configurable, never shifted here.
                "timezone": "UTC",
            },
        )
        values = _values_list(payload, "time_series")
        bars = [_parse_bar(bar) for bar in values]
        self._store(cache_key, bars)
        return bars

    def indicator(
        self,
        mt5_symbol: str,
        name: str = "rsi",
        interval: str = "1day",
        time_period: int = 14,
        outputsize: int = 30,
    ) -> List[dict]:
        """One technical indicator's values for one pair, newest first.

        ``name`` is the lowercase indicator name as its endpoint
        (``rsi``, ``sma``, ``ema``, ``macd``, ...). ``time_period`` is
        the look-back in bars. Returns the ``values`` list with the
        indicator's value parsed to float (``datetime`` stays a string).
        """
        td_symbol = to_twelvedata_symbol(mt5_symbol)
        name = str(name or "").strip().lower()
        if not _INDICATOR_NAME_RE.match(name):
            raise ValueError("invalid indicator name %r" % (name,))
        interval = _validate_interval(interval)
        if int(time_period) <= 0:
            raise ValueError("time_period must be positive, got %r" % (time_period,))
        outputsize = _validate_outputsize(outputsize)
        cache_key = ("indicator", name, td_symbol, interval, int(time_period), outputsize)
        cached = self._cached(cache_key)
        if cached is not None:
            return cached
        payload = self._get(
            name,
            {
                "symbol": td_symbol,
                "interval": interval,
                "time_period": int(time_period),
                "outputsize": outputsize,
            },
        )
        values = _values_list(payload, name)
        rows = [_parse_indicator_row(row, name) for row in values]
        self._store(cache_key, rows)
        return rows

    def rsi(
        self,
        mt5_symbol: str,
        interval: str = "1day",
        time_period: int = 14,
        outputsize: int = 30,
    ) -> List[dict]:
        """RSI values for one pair (convenience wrapper around ``indicator``)."""
        return self.indicator(mt5_symbol, "rsi", interval, time_period, outputsize)

    def sma(
        self,
        mt5_symbol: str,
        interval: str = "1day",
        time_period: int = 50,
        outputsize: int = 30,
    ) -> List[dict]:
        """SMA values for one pair (convenience wrapper around ``indicator``)."""
        return self.indicator(mt5_symbol, "sma", interval, time_period, outputsize)


# -- helpers ---------------------------------------------------------------

def _validate_interval(interval: str) -> str:
    value = str(interval or "").strip()
    if value not in INTERVALS:
        raise ValueError(
            "unsupported interval %r; supported: %s" % (interval, ", ".join(INTERVALS))
        )
    return value


def _validate_outputsize(outputsize: int) -> int:
    try:
        value = int(outputsize)
    except (TypeError, ValueError) as exc:
        raise ValueError("outputsize must be an integer, got %r" % (outputsize,)) from exc
    if value < 1 or value > 5000:
        raise ValueError("outputsize must be 1..5000, got %r" % (outputsize,))
    return value


def _api_error_message(exc: urllib.error.HTTPError) -> str:
    """Best-effort message from an HTTP error body; never the API key."""
    try:
        payload = json.loads(exc.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - any unreadable body falls back below
        return "HTTP %s" % exc.code
    if isinstance(payload, dict):
        return str(payload.get("message") or payload.get("code") or "HTTP %s" % exc.code)
    return "HTTP %s" % exc.code


def _values_list(payload: dict, endpoint: str) -> list:
    values = payload.get("values")
    if not isinstance(values, list):
        raise TwelveDataError(
            "Twelve Data returned no values list on /%s" % endpoint
        )
    return values


def _parse_bar(bar: dict) -> dict:
    if not isinstance(bar, dict):
        raise TwelveDataError("Twelve Data returned a malformed bar: %r" % (bar,))
    out = dict(bar)
    for field in _BAR_NUMERIC_FIELDS:
        if field in out and out[field] is not None:
            try:
                out[field] = float(out[field])
            except (TypeError, ValueError) as exc:
                raise TwelveDataError(
                    "Twelve Data returned an unparseable %s value: %r"
                    % (field, out[field])
                ) from exc
    return out


def _parse_indicator_row(row: dict, name: str) -> dict:
    if not isinstance(row, dict):
        raise TwelveDataError(
            "Twelve Data returned a malformed %s row: %r" % (name, row)
        )
    out = dict(row)
    if name in out and out[name] is not None:
        try:
            out[name] = float(out[name])
        except (TypeError, ValueError) as exc:
            raise TwelveDataError(
                "Twelve Data returned an unparseable %s value: %r"
                % (name, out[name])
            ) from exc
    return out
