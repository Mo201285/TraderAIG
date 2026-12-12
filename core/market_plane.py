"""Canonical market data plane (Phase B — 28.6, §3.1 rank-3 Market Data).

The plane is the ONE sanctioned read path for market data in this system:

    producers (MT5 adapter, CEX venues, MT5 bridge/EA, demo/backtest)
        -> publish_*()  ->  MarketPlane (canonical store)
        -> read()/candles()/quote()  ->  consumers
            (pipeline, schools, evidence, strategy lab, chart API, health)

Why it exists (measured, not speculative):
  * there was NO candle store at all — every consumer received candles as a
    function parameter, and `fetch_candles` was re-hit from 4 independent call
    sites with no cache, so two consumers could read two different windows;
  * a quote and a candle for the same symbol were fetched independently, so a
    decision could pair a fresh tick with a stale bar;
  * the CEX rail never wrote any market state, so risk/execution/schools saw
    `None` for CEX symbols;
  * symbol + timeframe normalization was duplicated (BTCUSD / BTCUSDT /
    BTC-USDT, MT5 constants vs venue interval strings) in five places.

Design rules (institutional, not clever):
  * Single authority: the plane never *decides* and never *invents* a value.
    A window is always some real feed's real bars, tagged with its source and
    a monotonic version, so any feature can be traced to the read it came from
    (§3.1: Market Data -> Derived Features -> Evidence -> Decision).
  * No silent mixing: a symbol's window carries exactly one source. Publishing
    from a *lower* priority source than the one already owning the window is
    recorded (`shadowed`) and never replaces live data.
  * Honest freshness: every quote/window reports `fresh` / `stale` / `missing`
    from real timestamps. Nothing is reported healthy because a file exists.
  * No silent sticky fallback: when a pull falls back past a failed
    higher-ranked feed, the window records what it fell back from, the
    re-own is logged at warning level, and the window periodically probes
    the highest-ranked feed and returns to it once recovery is confirmed
    (see `DEFAULT_FALLBACK_RETRY_SECONDS`). A transient feed failure must
    never silently change the effective signal source until a restart.
  * Never brick the trading path: feed pulls and bridge reads are best-effort,
    failures are logged and return empty, exactly like the durable boards.
  * Isolation: the module exposes a singleton for the live process, but the
    class is instantiable so backtests, the strategy lab and tests get their
    own plane and can never contaminate (or read) the live one.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.contracts import Candle, MarketSnapshot
from core.logging import get_logger
from core.state import MarketState, state


log = get_logger("core.market_plane")

# Quote-freshness rule: a quote is fresh while its age is at most this many
# seconds. The Risk Governor's feed-health check reuses this exact rule
# (it imports this constant) so the threshold is defined once, here.
DEFAULT_STALE_QUOTE_SECONDS: float = 120.0

# Timeframe -> bar duration in seconds. MT5 naming is the canonical internal
# vocabulary; venue interval strings are normalized on ingest.
TIMEFRAME_SECONDS: Dict[str, int] = {
    "M1": 60, "M3": 180, "M5": 300, "M15": 900, "M30": 1800,
    "H1": 3600, "H2": 7200, "H4": 14400, "H6": 21600, "H12": 43200,
    "D1": 86400, "W1": 604800,
}

# Venue interval strings (Binance/OKX/Bybit) -> canonical timeframe.
VENUE_TIMEFRAME_ALIASES: Dict[str, str] = {
    "1m": "M1", "3m": "M3", "5m": "M5", "15m": "M15", "30m": "M30",
    "1h": "H1", "2h": "H2", "4h": "H4", "6h": "H6", "12h": "H12",
    "1d": "D1", "1w": "W1",
}

# Source priority: a direct live feed outranks the file bridge, which outranks
# a local pull used only as a fallback. Equal priorities never mix.
SOURCE_PRIORITY: Dict[str, int] = {
    "cloud": 115,  # the cloud-served Twelve Data feed
    "twelvedata": 110,
    "mt5": 100,
    "cex": 90,
    "bridge": 50,
    "fallback": 20,
    "backtest": 10,
    "demo": 10,
}

# Fallback expiry (2026-12-12 incident: a one-off cloud-candle HTTP 504
# re-owned a December window to venue bars, where it then stayed silently
# for ~7.5 hours because the owner is always tried first and the
# highest-ranked feed was never retried). A window that fell back past a
# failed higher-ranked feed now probes the highest-ranked feed at most
# once per retry interval and returns to it only after that many
# *consecutive* successful probes. The interval bounds how often the
# window can change source; the consecutive-success requirement means one
# lucky answer from a flapping feed never moves the window, and
# alternating success/failure never re-owns at all.
DEFAULT_FALLBACK_RETRY_SECONDS: float = 300.0
DEFAULT_FALLBACK_RECOVERY_SUCCESSES: int = 2


def _now() -> float:
    return time.time()


def canonical_timeframe(timeframe: Optional[str], default: str = "M15") -> str:
    """Normalize any venue/MT5 timeframe spelling to the canonical vocabulary.

    `M15` -> `M15`, `15m` -> `M15`, `TIMEFRAME_M15` -> `M15`, junk -> default.
    One vocabulary everywhere removes the five-way normalization drift.
    """
    if not timeframe:
        return default
    raw = str(timeframe).strip()
    if not raw:
        return default
    upper = raw.upper()
    if upper.startswith("TIMEFRAME_"):
        upper = upper[len("TIMEFRAME_"):]
    if upper in TIMEFRAME_SECONDS:
        return upper
    alias = VENUE_TIMEFRAME_ALIASES.get(raw.lower())
    if alias:
        return alias
    return default


def is_known_timeframe(timeframe: Optional[str]) -> bool:
    """Strict check: is this spelling a real timeframe we can price?

    `canonical_timeframe` is a *normalizer* (junk -> default) so callers
    always get a usable name. Ingest of externally published data needs the
    stricter question: was the publisher's spelling real? Defaulting a broker
    frame's timeframe would silently put a bar in the wrong window.
    """
    if not timeframe:
        return False
    raw = str(timeframe).strip()
    if not raw:
        return False
    upper = raw.upper()
    if upper.startswith("TIMEFRAME_"):
        upper = upper[len("TIMEFRAME_"):]
    if upper in TIMEFRAME_SECONDS:
        return True
    return bool(VENUE_TIMEFRAME_ALIASES.get(raw.lower()))


def canonical_symbol(symbol: Optional[str], default: str = "XAUUSD") -> str:
    """One symbol spelling: uppercase, dash-free for the CEX `-` form.

    `btc-usdt`, `BTCUSDT` and `BTC-USDT` all normalize to `BTCUSDT`, so a
    feature and its provenance can never disagree about which symbol was read.
    """
    if not symbol:
        return default
    raw = str(symbol).strip().upper()
    if not raw:
        return default
    return raw.replace("-", "")


def timeframe_seconds(timeframe: Optional[str]) -> int:
    """Bar duration in seconds for any accepted timeframe spelling."""
    return TIMEFRAME_SECONDS.get(canonical_timeframe(timeframe), 900)


def current_bar_start(timeframe: Optional[str], now: Optional[float] = None) -> float:
    """Start time (epoch seconds) of the bar that is forming right now.

    Bar timestamps are aligned to their own duration (MT5 and the venues all
    align to the epoch), so this is exact integer arithmetic — no clock guess.
    """
    now = _now() if now is None else now
    step = timeframe_seconds(timeframe)
    return float(int(now // step) * step)


def source_rank(source: Optional[str]) -> int:
    """Priority of a feed name; unknown feeds rank just above a bare pull."""
    if not source:
        return SOURCE_PRIORITY["fallback"]
    name = str(source).strip().lower()
    if name in SOURCE_PRIORITY:
        return SOURCE_PRIORITY[name]
    # `cex:okx`, `bridge:session-123` -> family rank
    family = name.split(":", 1)[0]
    return SOURCE_PRIORITY.get(family, SOURCE_PRIORITY["fallback"] + 1)


@dataclass
class FeedWindow:
    """One symbol+timeframe window plus the provenance of its bars."""

    symbol: str
    timeframe: str
    bars: List[Candle] = field(default_factory=list)
    source: str = ""
    version: int = 0
    fetched_at: float = 0.0
    # Monotonic publish sequence. `fetched_at` is a wall clock and its
    # resolution is coarse on some platforms (time.time() steps every ~15ms on
    # CPython/Windows < 3.13), so several publishes inside one tick tie and any
    # "keep the newest windows" eviction would then drop the newest data and
    # keep the oldest. The sequence makes that order exact and clock-independent.
    seq: int = 0
    shadowed: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    # Fallback state: set only when a pull fell back past a failed
    # higher-ranked feed (never for a window that merely happens to be
    # owned by a lower-ranked publisher). `fallback_from` is the
    # highest-ranked feed whose recovery is awaited; "" means the window
    # is not on fallback. The probe schedule and the consecutive-success
    # count live on the window so snapshot/status can report them and a
    # reset/prune drops them with the window.
    fallback_from: str = ""
    fallback_since: float = 0.0
    fallback_next_retry_at: float = 0.0
    fallback_recovery_successes: int = 0

    @property
    def last_bar_time(self) -> float:
        return float(self.bars[-1].time) if self.bars else 0.0

    def is_current_bar(self, now: Optional[float] = None) -> bool:
        """True when the newest bar is the one currently forming.

        A window whose last bar belongs to an already-closed bar is *behind the
        market*: the feed may already have a newer bar, so it is a pull trigger.
        This is what keeps a cache-only read from silently serving an old bar
        after a rollover.
        """
        if not self.bars:
            return False
        return self.last_bar_time >= current_bar_start(self.timeframe, now)

    def staleness(self, now: Optional[float] = None) -> float:
        """Seconds since the newest bar's time (0 when the window is empty)."""
        if not self.bars:
            return 0.0
        now = _now() if now is None else now
        return max(0.0, now - self.last_bar_time)

    def freshness(self, now: Optional[float] = None) -> str:
        """`fresh` | `stale` | `missing` from the real bar clock.

        A bar goes stale once two of its own durations have elapsed without a
        newer bar: an honest "the feed stopped moving" signal, never a guess
        based on a file's existence.
        """
        if not self.bars:
            return "missing"
        age = self.staleness(now)
        return "fresh" if age <= 2 * timeframe_seconds(self.timeframe) else "stale"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "bars": len(self.bars),
            "source": self.source or None,
            "version": self.version,
            "fetched_at": self.fetched_at or None,
            "last_bar_time": self.last_bar_time or None,
            "age_seconds": round(self.staleness(), 3),
            "freshness": self.freshness(),
            "bar_span": ([self.bars[0].time, self.last_bar_time]
                         if self.bars else None),
            "shadowed_sources": self.shadowed[-5:],
            "errors": self.errors[-3:],
            "fallback_from": self.fallback_from or None,
            "fallback_since": self.fallback_since or None,
            "fallback_next_retry_at": self.fallback_next_retry_at or None,
            "fallback_recovery_successes":
                self.fallback_recovery_successes,
        }


@dataclass
class MarketRead:
    """One consistent market read: bars + quote + where both came from.

    Consumers that need reproducibility (§3.1) keep `provenance`; consumers
    that only need bars use `candles`, which is exactly what the pipeline and
    the schools already take as a parameter.
    """

    symbol: str
    timeframe: str
    candles: List[Candle] = field(default_factory=list)
    quote: Optional[MarketState] = None
    source: str = ""
    version: int = 0
    read_at: float = field(default_factory=_now)
    quote_source: str = ""
    quote_age_seconds: Optional[float] = None
    freshness: str = "missing"
    derived_quote: bool = False

    @property
    def provenance(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "source": self.source or None,
            "version": self.version,
            "bars": len(self.candles),
            "read_at": self.read_at,
            "quote_source": self.quote_source or None,
            "quote_age_seconds": (round(self.quote_age_seconds, 3)
                                  if self.quote_age_seconds is not None else None),
            "freshness": self.freshness,
            "single_source": self.single_source,
        }

    @property
    def single_source(self) -> Optional[bool]:
        """Whether bars and quote come from one ranked source.

        `True` = both from the same precedence tier (e.g. the `mt5` owner),
        `False` = a genuine mix (reportable, not silent), `None` = not
        enough information (a bars-only or quote-only read). Compared by rank,
        not by string, so `bridge:file` and `bridge:abc` are one tier.
        """
        if not self.source or not self.quote_source:
            return None
        return source_rank(self.source) == source_rank(self.quote_source)

    def last_bar_snapshot(self) -> Optional[MarketSnapshot]:
        """Real OHLCV of the newest bar, with the real quote sides.

        Returns None when no bar or no quote exists, or when the quote is not
        two-sided: a `MarketSnapshot` needs honest bid/ask, and inventing them
        from a close would be fabrication.
        """
        if not self.candles or self.quote is None:
            return None
        bid = float(getattr(self.quote, "bid", 0.0) or 0.0)
        ask = float(getattr(self.quote, "ask", 0.0) or 0.0)
        if bid <= 0 or ask <= 0:
            return None
        bar = self.candles[-1]
        return MarketSnapshot(
            symbol=bar.symbol, timestamp=bar.time,
            bid=bid, ask=ask,
            spread=float(self.quote.spread or 0.0),
            high=bar.high, low=bar.low, close=bar.close, open=bar.open,
            volume=bar.volume or bar.tick_volume)

    def as_dict(self) -> Dict[str, Any]:
        snap = self.last_bar_snapshot()
        return {
            **self.provenance,
            "candles": [c.__dict__ for c in self.candles],
            "quote": self.quote.as_dict() if self.quote else None,
            "last_bar_snapshot": snap.__dict__ if snap else None,
            "derived_quote": self.derived_quote,
        }


# A feed is any callable (symbol, timeframe, count) -> Sequence[Candle].
CandleFetcher = Callable[[str, str, int], Sequence[Candle]]


class MarketPlane:
    """Canonical store + read path for quotes and candles.

    Thread-safe: producers publish from feed threads while consumers read from
    API request threads and the decision loop at the same time.
    """

    def __init__(self, *, max_bars: int = 600, max_windows: int = 64,
                 max_shadow: int = 5, max_errors: int = 5,
                 stale_quote_seconds: float = DEFAULT_STALE_QUOTE_SECONDS,
                 min_pull_interval: float = 5.0,
                 fallback_retry_interval: float =
                 DEFAULT_FALLBACK_RETRY_SECONDS,
                 fallback_recovery_successes: int =
                 DEFAULT_FALLBACK_RECOVERY_SUCCESSES) -> None:
        self._lock = threading.RLock()
        self._windows: Dict[Tuple[str, str, str], FeedWindow] = {}
        self._last_pull_at: Dict[Tuple[str, str, str], float] = {}
        self._quotes: Dict[Tuple[str, str], MarketState] = {}
        self._quote_meta: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._quote_shadow: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        self._feeds: Dict[Tuple[str, str], CandleFetcher] = {}
        # Per-window source preference (step 6): a pinned window is
        # pulled and published from one named source only, and never
        # falls back. Keyed (account_scope, symbol, timeframe); empty
        # until an engine pins its windows. A preference is a
        # governance switch, not a fallback list: when the pinned feed
        # is down, reads fail closed (empty) instead of serving
        # another source's bars.
        self._source_preferences: Dict[Tuple[str, str, str], str] = {}
        self._max_bars = max_bars
        self._max_windows = max_windows
        self._max_shadow = max_shadow
        self._max_errors = max_errors
        self._stale_quote_seconds = stale_quote_seconds
        self._min_pull_interval = float(min_pull_interval)
        self._fallback_retry_interval = max(
            0.0, float(fallback_retry_interval))
        self._fallback_recovery_successes = max(
            1, int(fallback_recovery_successes))
        self._publishes = 0
        self._reads = 0
        self._pulls = 0
        self._appends = 0
        # Never reset: it is the plane's monotonic publish order, not a counter
        # an operator or test resets.
        self._seq = 0

    def scope(self, account_id: str) -> "MarketPlaneScope":
        scope = str(account_id or "").strip()
        if not scope:
            raise ValueError("an account-scoped market plane needs an account_id")
        return MarketPlaneScope(self, scope)

    # -- feed registry ---------------------------------------------------
    def register_feed(self, source: str, fetcher: CandleFetcher, *,
                      account_scope: str = "") -> None:
        """Register a live fetcher the plane may pull on a cache miss.

        Dependency inversion on purpose: the plane never imports a venue or a
        terminal adapter. Engines register their own feed at startup.
        """
        scope = str(account_scope or "").strip()
        with self._lock:
            self._feeds[(scope, str(source).strip().lower())] = fetcher
        log.info(f"market plane: feed registered source={source} "
                 f"scope={scope or 'shared'}")

    def unregister_feed(self, source: str, *, account_scope: str = "") -> None:
        with self._lock:
            self._feeds.pop((str(account_scope or "").strip(),
                             str(source).strip().lower()), None)

    def feeds(self, *, account_scope: str = "") -> List[str]:
        scope = str(account_scope or "").strip()
        with self._lock:
            return sorted(source for feed_scope, source in self._feeds
                          if feed_scope == scope)

    # -- source preference (step 6) ------------------------------------
    def _preference_for(self, scope: str, symbol: str,
                        timeframe: str) -> Optional[str]:
        """The pinned source for one window, or None (no preference)."""
        return self._source_preferences.get(
            (scope, canonical_symbol(symbol),
             canonical_timeframe(timeframe)))

    def set_source_preference(self, symbol: str, timeframe: str,
                              source: str, *,
                              account_scope: str = "") -> None:
        """Pin one window to one source (governance switch, step 6).

        A pinned window is pulled and published from `source` only:
        any other source's publish is shadowed and a pull from any
        other feed is never attempted. When the pinned feed is
        unavailable the read fails closed (empty) -- it never falls
        back to another source. `source` is the feed name as
        registered ("mt5" for venue bars).
        """
        scope = str(account_scope or "").strip()
        src = str(source or "").strip().lower()
        if not src:
            raise ValueError("source preference needs a non-empty source")
        key = (scope, canonical_symbol(symbol),
               canonical_timeframe(timeframe))
        with self._lock:
            self._source_preferences[key] = src
        log.info("market plane: %s/%s pinned to source %s",
                 key[1], key[2], src)

    def clear_source_preference(self, symbol: str, timeframe: str, *,
                                account_scope: str = "") -> bool:
        """Remove one window's source pin. Returns True if one existed."""
        key = (str(account_scope or "").strip(),
               canonical_symbol(symbol), canonical_timeframe(timeframe))
        with self._lock:
            return self._source_preferences.pop(key, None) is not None

    def source_preference(self, symbol: str, timeframe: str, *,
                          account_scope: str = "") -> Optional[str]:
        """The pinned source for one window, or None."""
        return self._preference_for(str(account_scope or "").strip(),
                                    symbol, timeframe)

    def source_preferences(self, *,
                           account_scope: str = "") -> Dict[str, str]:
        """All pins for one scope, as "SYMBOL/TIMEFRAME" -> source."""
        scope = str(account_scope or "").strip()
        with self._lock:
            return {f"{sym}/{tf}": src
                    for (item_scope, sym, tf), src
                    in self._source_preferences.items()
                    if item_scope == scope}

    # -- quotes (ticks) --------------------------------------------------
    def publish_quote(self, quote: MarketState, source: str = "mt5",
                      *, derived: bool = False,
                      mirror_state: bool = True,
                      account_scope: str = "") -> MarketState:
        """Single writer path for a quote/tick.

        The plane keeps the canonical copy and mirrors the *same object* into
        `core.state`, so existing consumers (risk, execution, schools) keep
        working without a second, divergent store. `derived=True` marks a
        quote reconstructed from a bar close rather than a real tick, so no
        consumer can mistake a bar price for a tick.

        Quotes follow the same precedence as candles: a publish from a
        strictly lower-ranked source is recorded in `quote_shadow` and the
        canonical quote is left untouched, and a `derived` (bar-close) quote
        can never displace a real tick at any rank. Without that, a venue rail
        (cex) or a terminal file bridge could replace the quote of the window
        owner (mt5) and the pair would silently read as two sources. A higher-
        or equal-ranked real tick takes over.
        """
        scope = str(account_scope or "").strip()
        with self._lock:
            sym = canonical_symbol(quote.symbol)
            src = source or "unknown"
            key = (scope, sym)
            prior = self._quote_meta.get(key)
            if prior is not None:
                prior_derived = bool(prior.get("derived"))
                if (source_rank(str(prior.get("source"))) > source_rank(src)
                        or (derived and not prior_derived)):
                    shadow = self._quote_shadow.setdefault(key, [])
                    shadow.append({
                        "source": src, "at": _now(), "derived": bool(derived),
                        "owner": prior.get("source"),
                        "why": ("derived close cannot replace a live tick"
                                if derived and not prior_derived
                                else "lower priority than the quote owner"),
                    })
                    del shadow[:-self._max_shadow]
                    return self._quotes[key]
            quote.symbol = sym
            self._quotes[key] = quote
            # Stamp the wall-clock publish time ON the quote itself, next
            # to the meta copy below: the Risk Governor reads feed health
            # from the MarketState alone (it holds no plane reference),
            # and this is the only wall-clock timestamp on the quote --
            # `last_tick_time` is the venue's (server-local) clock. A
            # publish refused into `quote_shadow` above keeps the
            # canonical quote's earlier stamp, which is the honest age.
            quote.published_at = _now()
            self._quote_meta[key] = {
                "source": src,
                "published_at": quote.published_at,
                "derived": bool(derived),
                "tick_time": float(getattr(quote, "last_tick_time", 0.0) or 0.0),
            }
            if mirror_state:
                state.upsert_market(quote)
            self._publishes += 1
        return quote

    def quote_shadow(self, symbol: str, *,
                     account_scope: str = "") -> List[Dict[str, Any]]:
        """Lower-priority quote publishes that were refused for a symbol."""
        with self._lock:
            key = (str(account_scope or "").strip(), canonical_symbol(symbol))
            return list(self._quote_shadow.get(key, []))

    def quote(self, symbol: str, *,
              account_scope: str = "") -> Optional[MarketState]:
        """The canonical MarketState object (same instance mirrored to state)."""
        with self._lock:
            key = (str(account_scope or "").strip(), canonical_symbol(symbol))
            return self._quotes.get(key)

    def quote_read(self, symbol: str, now: Optional[float] = None, *,
                   account_scope: str = "") -> MarketRead:
        """Canonical quote read with real age + provenance."""
        scope = str(account_scope or "").strip()
        with self._lock:
            sym = canonical_symbol(symbol)
            key = (scope, sym)
            quote = self._quotes.get(key)
            meta = dict(self._quote_meta.get(key) or {})
        now = _now() if now is None else now
        age = self._age_of(quote, now)
        if quote is None:
            freshness = "missing"
        elif age is None:
            freshness = "stale"   # a quote with no tick time cannot be fresh
        else:
            freshness = "fresh" if age <= self._stale_quote_seconds else "stale"
        return MarketRead(symbol=sym, timeframe="", candles=[], quote=quote,
                         read_at=now, quote_source=meta.get("source", ""),
                         quote_age_seconds=age, freshness=freshness,
                         derived_quote=bool(meta.get("derived")))

    def quote_age(self, symbol: str, now: Optional[float] = None, *,
                  account_scope: str = "") -> Optional[float]:
        return self._age_of(self.quote(symbol, account_scope=account_scope),
                            _now() if now is None else now)

    def quote_freshness(self, symbol: str, now: Optional[float] = None, *,
                        account_scope: str = "") -> str:
        return self.quote_read(symbol, now,
                               account_scope=account_scope).freshness

    @staticmethod
    def _age_of(quote: Optional[MarketState], now: float) -> Optional[float]:
        if quote is None:
            return None
        tick_time = float(getattr(quote, "last_tick_time", 0.0) or 0.0)
        return max(0.0, now - tick_time) if tick_time else None

    def symbols(self, *, account_scope: str = "") -> List[str]:
        scope = str(account_scope or "").strip()
        with self._lock:
            return sorted(
                {symbol for item_scope, symbol in self._quotes
                 if item_scope == scope}
                | {symbol for item_scope, symbol, _ in self._windows
                   if item_scope == scope})

    # -- window ownership: re-own logging + fallback state ---------------
    @staticmethod
    def _clear_fallback(win: FeedWindow) -> None:
        win.fallback_from = ""
        win.fallback_since = 0.0
        win.fallback_next_retry_at = 0.0
        win.fallback_recovery_successes = 0

    @staticmethod
    def _log_reown(win: FeedWindow, old_source: str, new_source: str,
                   cause: str) -> None:
        """A window changing owner is always visible, never silent.

        The 2026-12-12 defect was not the fallback itself (serving venue
        bars beats serving nothing) but that nobody could see it: status
        kept reporting the configured source and no log line named the
        change. Every owner change now logs at warning level with the
        symbol/timeframe, old -> new owner, and the cause. There is no
        feed-health alert emitter in the plane to route through (the
        governor's feed-health check is candidate-time, not an event
        source), so the warning log is the mechanism.
        """
        if old_source and new_source and old_source != new_source:
            log.warning(
                "market plane: window %s %s re-owned %s -> %s (%s)",
                win.symbol, win.timeframe, old_source, new_source,
                cause or "owner change")

    def _note_owner(self, win: FeedWindow, old_source: str,
                    new_source: str, cause: str,
                    pinned: bool = False) -> None:
        """Record an owner assignment: log a change, maintain fallback.

        A pinned window is a governance decision, not a fallback, so the
        pin clears fallback state. Publishing from the feed the window
        fell back from (or a higher-ranked one) ends the fallback;
        publishing from the fallback owner itself, or from a feed still
        below the awaited one, preserves it.
        """
        self._log_reown(win, old_source, new_source, cause)
        if pinned:
            self._clear_fallback(win)
        elif win.fallback_from and (
                new_source == win.fallback_from
                or source_rank(new_source)
                > source_rank(win.fallback_from)):
            self._clear_fallback(win)

    # -- candles (bars): full-series publish ----------------------------
    def publish_candles(self, symbol: str, timeframe: str,
                        candles: Sequence[Candle], source: str = "mt5",
                        *, fetched_at: Optional[float] = None,
                        account_scope: str = "", reown: bool = False,
                        reown_reason: str = "",
                        ) -> Optional[FeedWindow]:
        """Publish a real bar window for (symbol, timeframe) from a live feed.

        The window is replaced by the incoming series (that is what a full
        fetch means). Never mixes sources: a publish from a lower-ranked
        source than the window's owner is recorded in `shadowed` and the live
        window is left untouched — unless `reown` is set, which only the
        plane's own fallback pull passes after the window's owner failed, so
        the fallback visibly takes over instead of being shadowed.
        """
        if not candles:
            return None
        scope = str(account_scope or "").strip()
        with self._lock:
            sym = canonical_symbol(symbol)
            tf = canonical_timeframe(timeframe)
            key = (scope, sym, tf)
            win = self._existing(sym, tf, scope)
            pref = self._preference_for(scope, sym, tf)
            if pref is not None and str(source or "").strip().lower() != pref:
                # A pinned window takes bars from the pinned source only:
                # any other source is shadowed, never merged and never
                # a fallback. (Step 6: the venue pin.)
                if win is not None:
                    win.shadowed.append({"source": source, "at": _now(),
                                         "bars": len(candles),
                                         "why": f"window pinned to source {pref}"})
                    del win.shadowed[:-self._max_shadow]
                return None
            # The pin is authoritative: the pinned source re-owns the
            # window even when a higher-ranked source owned it, so the
            # rank check below applies only to unpinned windows.
            if (pref is None and not reown and win is not None
                    and win.source
                    and source_rank(win.source) > source_rank(source)):
                win.shadowed.append({"source": source, "at": _now(),
                                     "bars": len(candles),
                                     "why": "lower priority than the window owner"})
                del win.shadowed[:-self._max_shadow]
                return None
            bars = [self._normalize_bar(b, sym, tf) for b in candles]
            if not bars:
                return None
            if win is None:
                win = FeedWindow(symbol=sym, timeframe=tf)
                self._windows[key] = win
            old_source = win.source
            win.bars = bars[-self._max_bars:]
            win.source = source or win.source or "unknown"
            cause = reown_reason or (
                "source preference pin" if pref is not None
                else "higher-ranked publish"
                if source_rank(win.source) > source_rank(old_source)
                else "re-own publish")
            self._note_owner(win, old_source, win.source, cause,
                             pinned=pref is not None)
            win.version += 1
            win.fetched_at = float(fetched_at) if fetched_at else _now()
            self._seq += 1
            win.seq = self._seq
            self._publishes += 1
            self._prune_windows()
            return win

    # -- candles (bars): streaming append (bridge / EA) -----------------
    def append_bars(self, symbol: str, timeframe: str,
                    bars: Sequence[Candle], source: str = "bridge",
                    *, fetched_at: Optional[float] = None,
                    account_scope: str = "") -> int:
        """Append streaming bars by bar time (bridge/terminal semantics).

        A streaming producer sends the newest bar(s), not the full history, so
        this never wipes a window: a bar whose time equals the last bar replaces
        it in place (a live bar re-published with a newer close), a newer bar
        appends, and an older bar is ignored as an out-of-order frame. Returns
        the number of bars accepted.
        """
        if not bars:
            return 0
        scope = str(account_scope or "").strip()
        with self._lock:
            sym = canonical_symbol(symbol)
            tf = canonical_timeframe(timeframe)
            key = (scope, sym, tf)
            win = self._existing(sym, tf, scope)
            pref = self._preference_for(scope, sym, tf)
            if pref is not None and str(source or "").strip().lower() != pref:
                # A pinned window takes bars from the pinned source only.
                if win is not None:
                    win.shadowed.append({"source": source, "at": _now(),
                                         "bars": len(bars),
                                         "why": f"window pinned to source {pref}"})
                    del win.shadowed[:-self._max_shadow]
                return 0
            if (pref is None and win is not None and win.source
                    and source_rank(win.source) > source_rank(source)):
                win.shadowed.append({"source": source, "at": _now(),
                                     "bars": len(bars),
                                     "why": "lower priority than the window owner"})
                del win.shadowed[:-self._max_shadow]
                return 0
            if win is None:
                win = FeedWindow(symbol=sym, timeframe=tf)
                self._windows[key] = win
            accepted = 0
            for bar in bars:
                bar = self._normalize_bar(bar, sym, tf)
                if not win.bars:
                    win.bars.append(bar)
                    accepted += 1
                    continue
                last_time = win.bars[-1].time
                if bar.time == last_time:
                    win.bars[-1] = bar
                    accepted += 1
                elif bar.time > last_time:
                    win.bars.append(bar)
                    accepted += 1
                else:
                    continue  # out-of-order frame: never rewrite history
            if accepted:
                del win.bars[:-self._max_bars]
                old_source = win.source
                win.source = source or win.source or "unknown"
                self._note_owner(
                    win, old_source, win.source,
                    "source preference pin" if pref is not None
                    else "streaming append",
                    pinned=pref is not None)
                win.version += 1
                win.fetched_at = float(fetched_at) if fetched_at else _now()
                self._seq += 1
                win.seq = self._seq
                self._appends += 1
                self._prune_windows()
            return accepted

    def publish_tick_bar(self, payload: Dict[str, Any], source: str = "bridge",
                         *, fetched_at: Optional[float] = None,
                         account_scope: str = "") -> Optional[FeedWindow]:
        """Ingest one streaming bar frame (the MQL5/file-bridge wire format).

        Nothing is invented: a frame missing o/h/l/c is rejected, not defaulted.
        """
        try:
            bar = self._bar_from_payload(payload)
        except (KeyError, TypeError, ValueError) as exc:
            log.warning(f"market plane: rejected {source} bar frame ({exc})")
            return None
        if not self.append_bars(bar.symbol, bar.timeframe, [bar], source=source,
                                fetched_at=fetched_at,
                                account_scope=account_scope):
            return self.window(bar.symbol, bar.timeframe,
                               account_scope=account_scope)
        return self.window(bar.symbol, bar.timeframe,
                           account_scope=account_scope)

    @staticmethod
    def _bar_from_payload(payload: Dict[str, Any]) -> Candle:
        sym = canonical_symbol(payload.get("symbol"))
        tf = canonical_timeframe(payload.get("timeframe"), default="M1")
        t = float(payload.get("time") or payload.get("timestamp") or 0.0)
        if not t:
            raise ValueError("bar frame has no time")
        return Candle(
            symbol=sym, timeframe=tf, time=t,
            open=float(payload["open"]), high=float(payload["high"]),
            low=float(payload["low"]), close=float(payload["close"]),
            volume=float(payload.get("volume") or 0.0),
            tick_volume=float(payload.get("tick_volume") or 0.0))

    def _tick_bar(self, quote: MarketState, timeframe: str) -> Optional[Candle]:
        """Represent a real tick as a one-price bar (o=h=l=c=last).

        A tick legitimately has a single traded price, so this is the honest
        representation of a tick bar — not a fabricated OHLC range.
        """
        price = float(getattr(quote, "last_price", 0.0) or 0.0)
        t = float(getattr(quote, "last_tick_time", 0.0) or 0.0)
        if price <= 0 or t <= 0:
            return None
        return Candle(symbol=canonical_symbol(quote.symbol),
                      timeframe=canonical_timeframe(timeframe, default="M1"),
                      time=t, open=price, high=price, low=price, close=price,
                      volume=0.0, tick_volume=1.0)

    def publish_bridge_quote(self, quote: MarketState, source: str = "bridge",
                             timeframe: str = "M1",
                             fetched_at: Optional[float] = None,
                             account_scope: str = "") -> Optional[FeedWindow]:
        """Ingest a terminal tick frame: the quote plus its tick bar."""
        self.publish_quote(quote, source=source,
                           account_scope=account_scope)
        bar = self._tick_bar(quote, timeframe)
        if bar is None:
            return None
        self.append_bars(bar.symbol, bar.timeframe, [bar], source=source,
                         fetched_at=fetched_at,
                         account_scope=account_scope)
        return self.window(bar.symbol, bar.timeframe,
                           account_scope=account_scope)

    def ingest_bridge_frame(self, payload: Dict[str, Any], source: str = "bridge",
                            *, fetched_at: Optional[float] = None,
                            account_scope: str = "") -> Dict[str, Any]:
        """Ingest a full bridge market frame: `{symbol, timeframe, quote, bars}`.

        The proxy/EA may send a tick quote, a bar list, or both. Every value
        present is real and tagged with its source; anything missing or
        unusable is *reported* — a frame that carries a junk value, a
        default-filled symbol or an unparseable time is rejected with the
        reason instead of being quietly accepted with a fabricated price.
        """
        rejected: Optional[str] = None
        if not isinstance(payload, dict) or not payload:
            return {"rejected": "frame must be a non-empty object"}
        raw_sym = payload.get("symbol")
        if raw_sym is None or not str(raw_sym).strip():
            rejected = "frame has no symbol (a market frame is never defaulted)"
        sym = canonical_symbol(raw_sym)
        raw_tf = payload.get("timeframe")
        tf = canonical_timeframe(raw_tf, default="M1")
        if not rejected and raw_tf is not None and not is_known_timeframe(raw_tf):
            rejected = (f"unrecognized timeframe {raw_tf!r} (a bar window "
                        f"would be fabricated)")
        got: Dict[str, Any] = {"symbol": sym, "timeframe": tf, "source": source}
        if rejected:
            got["rejected"] = rejected
            log.warning(f"market plane: rejected {source} frame ({rejected})")
            return got
        bars = payload.get("bars")
        published = 0
        if isinstance(bars, list) and bars:
            try:
                parsed = [self._bar_from_payload(b) for b in bars]
            except (KeyError, TypeError, ValueError) as exc:
                log.warning(f"market plane: rejected {source} bars frame ({exc})")
                parsed = []
                if not isinstance(payload.get("quote"), dict):
                    got["rejected"] = f"unusable bars: {exc}"
                    return got
            if parsed:
                published = self.append_bars(sym, tf, parsed, source=source,
                                             fetched_at=fetched_at,
                                             account_scope=account_scope)
        quote = payload.get("quote")
        if isinstance(quote, dict) and quote:
            try:
                parsed_quote = self._quote_from_payload(sym, quote, payload,
                                                        fetched_at)
            except (TypeError, ValueError) as exc:
                log.warning(f"market plane: rejected {source} quote frame ({exc})")
                parsed_quote = None
                if not published:
                    got["rejected"] = f"unusable quote: {exc}"
                    return got
            if parsed_quote is not None:
                self.publish_quote(parsed_quote, source=source,
                                   derived=bool(payload.get("derived")),
                                   account_scope=account_scope)
                got["quote"] = True
        if not got.get("quote") and not published:
            got["rejected"] = "frame carried no quote and no usable bars"
            log.warning(f"market plane: rejected empty bridge frame "
                        f"symbol={sym} source={source}")
        else:
            got["bars"] = published
        return got

    @staticmethod
    def _quote_from_payload(sym: str, quote: Dict[str, Any],
                            frame: Dict[str, Any],
                            fetched_at: Optional[float]) -> MarketState:
        """Build a quote from a published frame — real sides or nothing.

        A bridge quote with only one side is refused: consumers that need a
        spread would otherwise have to invent the missing side, and a
        fabricated ask is exactly the kind of number that must never reach a
        risk decision.
        """
        bid = float(quote.get("bid") or 0.0)
        ask = float(quote.get("ask") or 0.0)
        if bid <= 0 or ask <= 0:
            raise ValueError("quote needs a real positive bid and ask")
        if ask < bid:
            raise ValueError("crossed quote: ask is below bid, not a real book")
        tick_time = float(quote.get("time") or quote.get("timestamp")
                          or quote.get("tick_time") or frame.get("time")
                          or fetched_at or 0.0)
        if tick_time <= 0:
            raise ValueError("quote has no real tick time")
        # Many venues never report a last trade (every crypto CFD here fills
        # bid/ask only). Leaving last_price at 0 would not be "honest", it
        # would be dangerous: risk/governor.py computes spread_ratio as
        # spread/last_price, so a 0 silently turns that check off. The mid of
        # two real sides is the same substitution execution/mt5_adapter.py
        # already makes for this terminal's ticks.
        reported_last = float(quote.get("last_price") or quote.get("price")
                              or quote.get("last") or 0.0)
        last_price = reported_last if reported_last > 0 else (bid + ask) / 2.0
        return MarketState(
            symbol=sym,
            bid=bid, ask=ask,
            spread=float(quote.get("spread") or (ask - bid)),
            last_price=last_price,
            last_tick_time=tick_time,
            tick_size=float(quote.get("tick_size") or 0.0),
            contract_size=float(quote.get("contract_size") or 0.0),
            volume_min=float(quote.get("volume_min") or 0.0),
            volume_step=float(quote.get("volume_step") or 0.0),
            volume_max=float(quote.get("volume_max") or 0.0))

    # -- the canonical read ---------------------------------------------
    def window(self, symbol: str, timeframe: str, *,
               account_scope: str = "") -> Optional[FeedWindow]:
        with self._lock:
            return self._windows.get((
                str(account_scope or "").strip(),
                canonical_symbol(symbol),
                canonical_timeframe(timeframe)))

    def window_sources(self, symbols: Optional[Sequence[str]] = None,
                       timeframes: Optional[Sequence[str]] = None, *,
                       account_scope: str = "",
                       ) -> Dict[str, Optional[str]]:
        """Actual window owner per "SYMBOL/TIMEFRAME" (None = no window).

        This is the truth status surfaces must report alongside any
        *configured* source: a configured "cloud" engine whose window
        fell back to venue bars reads {"BTCUSD/M15": "mt5"} here, so
        status can never claim cloud while serving venue bars. With no
        symbols/timeframes, every existing window in the scope is
        reported; with them, exactly that grid (missing windows are
        None, never guessed).
        """
        scope = str(account_scope or "").strip()
        with self._lock:
            if symbols is None and timeframes is None:
                return {f"{sym}/{tf}": (win.source or None)
                        for (item_scope, sym, tf), win
                        in sorted(self._windows.items())
                        if item_scope == scope}
            out: Dict[str, Optional[str]] = {}
            for symbol in symbols or []:
                sym = canonical_symbol(symbol)
                for timeframe in timeframes or []:
                    tf = canonical_timeframe(timeframe)
                    win = self._windows.get((scope, sym, tf))
                    out[f"{sym}/{tf}"] = (
                        (win.source or None) if win is not None else None)
            return out

    def candles(self, symbol: str, timeframe: str,
                limit: Optional[int] = None, *,
                account_scope: str = "") -> List[Candle]:
        """Canonical bar read from cache only. Use `read()` to allow a pull."""
        win = self.window(symbol, timeframe, account_scope=account_scope)
        if win is None:
            return []
        return list(win.bars[-int(limit):] if limit else win.bars)

    def read(self, symbol: str, timeframe: str, count: int = 300,
             *, allow_pull: bool = True,
             max_age_seconds: Optional[float] = None,
             account_scope: str = "") -> MarketRead:
        """THE canonical market read (28.6): bars + quote + provenance.

        On a cache miss — or when the window is behind the market, stale, or
        older than the caller's poll interval — the plane pulls from a
        registered feed once and caches it, so N consumers share one read
        instead of N terminal round-trips. A pull failure is logged and yields
        the cached window: never an exception into the trading path.

        `max_age_seconds` is for a *polling producer* (the live engine), which
        needs a re-read of the forming bar on its own cadence. Analytics, the
        API and the schools leave it None and take the shared cached window.
        """
        sym = canonical_symbol(symbol)
        tf = canonical_timeframe(timeframe)
        scope = str(account_scope or "").strip()
        now = _now()
        win = self.window(sym, tf, account_scope=scope)
        if allow_pull and self._needs_pull(win, sym, tf, count, now,
                                           max_age_seconds, scope):
            self._pull(sym, tf, count, now, scope)
            win = self.window(sym, tf, account_scope=scope)
        quote_read = self.quote_read(sym, now, account_scope=scope)
        with self._lock:
            self._reads += 1
            if win is None or not win.bars:
                return MarketRead(symbol=sym, timeframe=tf, candles=[],
                                  quote=quote_read.quote, read_at=now,
                                  quote_source=quote_read.quote_source,
                                  quote_age_seconds=quote_read.quote_age_seconds,
                                  freshness=quote_read.freshness,
                                  derived_quote=quote_read.derived_quote)
            bars = list(win.bars[-int(count):]) if count else list(win.bars)
            return MarketRead(
                symbol=sym, timeframe=tf, candles=bars,
                quote=quote_read.quote, source=win.source, version=win.version,
                read_at=now, quote_source=quote_read.quote_source,
                quote_age_seconds=quote_read.quote_age_seconds,
                freshness=win.freshness(now),
                derived_quote=quote_read.derived_quote)

    def _existing(self, sym: str, tf: str,
                  account_scope: str = "") -> Optional[FeedWindow]:
        return self._windows.get((account_scope, sym, tf))

    def _needs_pull(self, win: Optional[FeedWindow], symbol: str, timeframe: str,
                    count: int, now: float,
                    max_age_seconds: Optional[float] = None,
                    account_scope: str = "") -> bool:
        """True only when a pull is genuinely due (never more often than the
        throttle). Without the throttle, a feed that stopped moving would be
        re-hammered on every read by every consumer — the exact N-round-trip
        problem the plane exists to remove."""
        with self._lock:
            feeds = {source: fetcher for (scope, source), fetcher
                     in self._feeds.items() if scope == account_scope}
            if not feeds:
                return False
            last_pull = self._last_pull_at.get(
                (account_scope, symbol, timeframe), 0.0)
            if last_pull and now - last_pull < self._min_pull_interval:
                return False
            owner_registered = win.source in feeds if win is not None else False
            pref = self._preference_for(account_scope, symbol, timeframe)
            # Fallback expiry: a window that fell back past a failed
            # higher-ranked feed is due a recovery probe once its retry
            # time arrives, even while its fallback bars are fresh and
            # current -- freshness of the *wrong* source must not make
            # the fallback permanent. (The min-pull throttle above still
            # bounds probe frequency from below.)
            fallback_due = bool(
                pref is None and win is not None and win.bars
                and win.fallback_from and win.source
                and win.source != win.fallback_from
                and now >= win.fallback_next_retry_at
                and any(source_rank(feed) > source_rank(win.source)
                        for feed in feeds))
        if win is None or not win.bars:
            return True
        # A pinned window owned by another source must be re-pulled from
        # the pinned feed: the pin, not the owner, decides the source.
        if (pref is not None and win is not None and win.source
                and win.source.lower() != pref):
            return True
        if fallback_due:
            return True
        # A window owned by a publishing producer that is NOT a registered
        # feed (e.g. `bridge:file` appending frames) must still be able to yield
        # to a higher-ranked registered feed holding real history. Without
        # this, once such a producer creates the window it is current-bar and
        # fresh forever, so the rank-100 owner is never consulted and the
        # canonical read stays history-starved while health reports "fresh".
        if not owner_registered:
            if win.source and any(source_rank(f) > source_rank(win.source)
                                  for f in feeds):
                return True
        # The window is behind the market: a newer bar may already exist.
        if not win.is_current_bar(now):
            return True
        if owner_registered and count and len(win.bars) < int(count):
            return True          # the owner can serve a longer window
        if max_age_seconds is not None and now - win.fetched_at >= float(max_age_seconds):
            return True          # a polling producer asked for a fresh read
        return win.freshness(now) == "stale"

    def _pull(self, symbol: str, timeframe: str, count: int,
              now: float, account_scope: str = "") -> Optional[FeedWindow]:
        """Pull from the highest-ranked registered feed for this symbol.

        A source preference (step 6) overrides all of the above: the
        pinned feed alone is tried, and when it is unavailable the pull
        fails closed with no fallback to another feed.

        Preference: the source that already owns the window *if it is a
        registered feed*, else the highest priority registered feed. An owner
        that is not a registered feed (a publishing producer such as
        `bridge:file`, which appends bars as frames arrive) is never a pull
        target — otherwise a low-ranked publisher can hold a window forever and
        starve a higher-ranked feed that holds real history.

        On failure the pull tries the next-ranked feed, so a dead primary
        never starves the window while a lower-ranked feed holds real
        history. The fallback publish re-owns the window — visibly, in
        `win.source`, the window's error record, and a warning log line —
        and the window records what it fell back from. The fallback then
        *expires*: once its retry time arrives, a pull first probes the
        highest-ranked feed and returns the window to it after
        `fallback_recovery_successes` consecutive successful probes,
        probing at most once per `fallback_retry_interval`. A transient
        failure therefore cannot change the effective signal source
        indefinitely, and a flapping primary cannot thrash the window.
        Provenance is never faked: the window's source is always the
        feed whose bars it actually holds.
        """
        with self._lock:
            feeds = {source: fetcher for (scope, source), fetcher
                     in self._feeds.items() if scope == account_scope}
            win = self._windows.get((account_scope, symbol, timeframe))
            owner = win.source if win is not None else ""
        if not feeds:
            return None
        ranked = sorted(feeds, key=lambda s: (source_rank(s), s), reverse=True)
        highest = ranked[0]
        pref = self._preference_for(account_scope, symbol, timeframe)
        if pref is not None:
            if pref not in feeds:
                # Fail closed: the pinned feed is not registered, so
                # there is nothing to pull from and no silent fallback.
                log.warning("market plane: pinned feed %s is not registered "
                            "for %s %s; refusing pull",
                            pref, symbol, timeframe)
                with self._lock:
                    win = self._windows.get((account_scope, symbol,
                                             timeframe))
                    if win is None:
                        win = FeedWindow(symbol=symbol, timeframe=timeframe)
                        self._windows[(account_scope, symbol, timeframe)] = win
                    win.errors.append(f"pinned feed {pref} is not registered")
                    del win.errors[:-self._max_errors]
                return None
            # The pinned feed alone, and it re-owns the window when the
            # owner is another source (the pin is the governance decision
            # that this window now belongs to the pinned feed).
            candidates = [pref]
            reown_flags = [owner != pref]
            for index, source in enumerate(candidates):
                window = self._fetch_into(
                    source, feeds[source], symbol, timeframe, count, now,
                    account_scope, reown=reown_flags[index],
                    reown_reason="source preference pin",
                )
                if window is not None:
                    return window
            return None

        # Fallback recovery probe: due, unpinned, and a higher-ranked
        # feed than the fallback owner is registered. Probe the
        # highest-ranked feed only -- stepping back up through
        # intermediate feeds would re-own the window (and change its
        # bars) once per step for no benefit.
        probed = ""
        with self._lock:
            win = self._windows.get((account_scope, symbol, timeframe))
            owner = win.source if win is not None else ""
            probe_due = bool(
                win is not None and win.fallback_from and owner
                and owner != highest
                and source_rank(highest) > source_rank(owner)
                and now >= win.fallback_next_retry_at)
            if probe_due and win.fallback_from != highest:
                # The registry changed under the fallback (e.g. the
                # awaited feed was unregistered): await the current
                # highest-ranked feed, and restart the success count --
                # successes against another feed prove nothing here.
                win.fallback_from = highest
                win.fallback_recovery_successes = 0
        if probe_due:
            probed = highest
            window = self._probe_recovery(
                highest, feeds[highest], symbol, timeframe, count, now,
                account_scope, owner)
            if window is not None:
                return window
            # Unconfirmed or failed probe: fall through to the normal
            # owner-first pull below, excluding the probed feed so one
            # pull never fetches it twice and an unconfirmed success
            # cannot re-own through the fallback chain.

        if owner in feeds:
            candidates = [owner] + [s for s in ranked if s != owner]
        else:
            # Highest rank wins; a rank tie resolves by name so the pull target
            # is never left to dict ordering.
            candidates = list(ranked)
        if probed:
            candidates = [s for s in candidates if s != probed]
        failed = []
        for index, source in enumerate(candidates):
            if failed and source != highest:
                reason = (
                    f"fallback after {', '.join(failed)} failed; "
                    f"will retry {highest} every "
                    f"{self._fallback_retry_interval:.0f}s")
            elif failed and owner and owner != source:
                reason = ("recovery to highest-ranked feed after "
                          f"{', '.join(failed)} failed")
            else:
                reason = ""
            window = self._fetch_into(
                source, feeds[source], symbol, timeframe, count, now,
                account_scope, reown=index > 0,
                reown_reason=reason,
            )
            if window is not None:
                self._note_pull_outcome(
                    window, owner_before=owner, source=source,
                    highest=highest, failed=failed, now=now)
                return window
            failed.append(source)
            if index + 1 < len(candidates):
                log.warning(
                    "market plane: feed %s failed for %s %s; trying the next feed",
                    source, symbol, timeframe,
                )
        return None

    def _probe_recovery(self, source: str, fetcher: CandleFetcher,
                        symbol: str, timeframe: str, count: int,
                        now: float, account_scope: str,
                        owner: str) -> Optional[FeedWindow]:
        """One recovery probe of the highest-ranked feed.

        Returns the re-owned window only once recovery is confirmed
        (`fallback_recovery_successes` consecutive successful probes);
        otherwise returns None and the caller serves/pulls the fallback
        owner as usual. A successful-but-unconfirmed probe's bars are
        deliberately not published: publishing them would move the
        window on a single lucky answer from a possibly flapping feed.
        """
        bars = self._fetch_bars(source, fetcher, symbol, timeframe,
                                count, now, account_scope)
        if bars:
            with self._lock:
                win = self._windows.get((account_scope, symbol, timeframe))
                successes = 1
                if win is not None:
                    win.fallback_recovery_successes += 1
                    successes = win.fallback_recovery_successes
                    if successes < self._fallback_recovery_successes:
                        win.fallback_next_retry_at = (
                            now + self._fallback_retry_interval)
            if successes >= self._fallback_recovery_successes:
                return self.publish_candles(
                    symbol, timeframe, list(bars), source=source,
                    fetched_at=now, account_scope=account_scope,
                    reown=True,
                    reown_reason=(
                        f"fallback recovery confirmed: {source} succeeded "
                        f"{successes} consecutive probe(s)"))
            log.warning(
                "market plane: window %s %s fallback recovery probe %s "
                "succeeded (%d/%d); staying on fallback %s until "
                "recovery is confirmed",
                symbol, timeframe, source, successes,
                self._fallback_recovery_successes, owner)
            return None
        with self._lock:
            win = self._windows.get((account_scope, symbol, timeframe))
            if win is not None:
                win.fallback_recovery_successes = 0
                win.fallback_next_retry_at = (
                    now + self._fallback_retry_interval)
        log.warning(
            "market plane: window %s %s fallback recovery probe %s "
            "failed; staying on fallback %s, next retry in %.0fs",
            symbol, timeframe, source, owner,
            self._fallback_retry_interval)
        return None

    def _note_pull_outcome(self, win: FeedWindow, *, owner_before: str,
                           source: str, highest: str,
                           failed: List[str], now: float) -> None:
        """Maintain fallback state after a successful pull.

        Reaching the highest-ranked feed ends any fallback. Succeeding
        only after a higher-ranked feed failed in this pull *enters*
        fallback (awaiting the highest-ranked feed). An owner refresh
        with no failure preserves whatever state the window already had
        -- in particular a lower-ranked owner that was published, not
        fallen back to, never acquires fallback state.
        """
        with self._lock:
            if source == highest:
                self._clear_fallback(win)
                return
            if not any(source_rank(feed) > source_rank(source)
                       for feed in failed):
                return
            newly = not win.fallback_from
            if newly:
                win.fallback_since = now
            win.fallback_from = highest
            win.fallback_recovery_successes = 0
            win.fallback_next_retry_at = now + self._fallback_retry_interval
            if newly and not owner_before:
                # Initial acquisition from a fallback has no previous
                # owner, so the re-own log cannot name it; log the
                # fallback entry explicitly instead of silently.
                log.warning(
                    "market plane: window %s %s acquired from fallback "
                    "%s after %s failed; will retry %s every %.0fs",
                    win.symbol, win.timeframe, source,
                    ", ".join(failed), highest,
                    self._fallback_retry_interval)

    def _fetch_bars(self, source: str, fetcher: CandleFetcher, symbol: str,
                    timeframe: str, count: int,
                    now: float,
                    account_scope: str = "",
                    ) -> Optional[List[Candle]]:
        """Fetch bars without publishing (None = the feed failed)."""
        with self._lock:
            key = (account_scope, symbol, timeframe)
            self._last_pull_at[key] = now
        try:
            bars = fetcher(symbol, timeframe, int(count) or 300)
        except Exception as exc:  # noqa: BLE001 - a dead feed is not a crash
            with self._lock:
                # Record the failure on a real window (created empty if the feed
                # has never answered), so health and the operator surface can see
                # *why* a symbol has no data instead of showing a silent gap.
                win = self._windows.get(key)
                if win is None:
                    win = FeedWindow(symbol=symbol, timeframe=timeframe)
                    self._windows[key] = win
                win.errors.append(f"{source}: {exc}")
                del win.errors[:-self._max_errors]
            log.warning(f"market plane: pull failed {source} {symbol} "
                        f"{timeframe} ({exc})")
            return None
        with self._lock:
            self._pulls += 1
        return list(bars or [])

    def _fetch_into(self, source: str, fetcher: CandleFetcher, symbol: str,
                    timeframe: str, count: int,
                    now: float,
                    account_scope: str = "", reown: bool = False,
                    reown_reason: str = "",
                    ) -> Optional[FeedWindow]:
        bars = self._fetch_bars(source, fetcher, symbol, timeframe,
                                count, now, account_scope)
        if bars is None:
            return None
        return self.publish_candles(symbol, timeframe, bars,
                                    source=source, fetched_at=now,
                                    account_scope=account_scope, reown=reown,
                                    reown_reason=reown_reason)

    def refresh(self, symbol: str, timeframe: str, count: int = 300,
                source: Optional[str] = None, *,
                account_scope: str = "") -> Optional[FeedWindow]:
        """Force a pull now, optionally from one specific registered feed."""
        sym = canonical_symbol(symbol)
        tf = canonical_timeframe(timeframe)
        now = _now()
        pref = self._preference_for(str(account_scope or "").strip(),
                                    sym, tf)
        if pref is not None and source and str(source).strip().lower() != pref:
            log.warning("market plane: refresh asked for %s on %s %s, "
                        "which is pinned to %s; refusing",
                        source, sym, tf, pref)
            return None
        if source:
            key = str(source).strip().lower()
            with self._lock:
                fetcher = self._feeds.get((str(account_scope or "").strip(),
                                           key))
            if fetcher is None:
                log.warning(f"market plane: refresh asked for unregistered "
                            f"feed {source}")
                return None
            return self._fetch_into(key, fetcher, sym, tf, count, now,
                                    str(account_scope or "").strip())
        return self._pull(sym, tf, count, now,
                          str(account_scope or "").strip())

    def expire_stale(self, max_age_seconds: Optional[float] = None) -> int:
        """Drop windows whose newest bar is older than the operator's ceiling.

        Explicit expiry, never silent retention: a stale window kept around
        looks live to any consumer that only checks `len(bars)`.
        """
        limit = float(max_age_seconds) if max_age_seconds else 24 * 3600.0
        now = _now()
        dropped = 0
        with self._lock:
            for key, win in list(self._windows.items()):
                if win.bars and win.staleness(now) > limit:
                    del self._windows[key]
                    self._last_pull_at.pop(key, None)
                    dropped += 1
        if dropped:
            log.info(f"market plane: expired {dropped} stale window(s)")
        return dropped

    # -- housekeeping ---------------------------------------------------
    def _prune_windows(self) -> None:
        """Bound memory: keep the most recently published windows."""
        with self._lock:
            if len(self._windows) <= self._max_windows:
                return
            # `seq` first: a coarse wall clock (time.time() steps ~15ms on
            # CPython/Windows < 3.13) ties several publishes into one tick, and
            # a tie would evict the newest windows and keep the oldest.
            ordered = sorted(self._windows.items(),
                             key=lambda kv: (kv[1].seq, kv[1].fetched_at),
                             reverse=True)
            for key, _ in ordered[self._max_windows:]:
                self._windows.pop(key, None)
                self._last_pull_at.pop(key, None)

    @staticmethod
    def _normalize_bar(bar: Candle, symbol: str, timeframe: str) -> Candle:
        """One bar, one spelling: a window can never mix symbols/timeframes."""
        bar.symbol = symbol
        bar.timeframe = timeframe
        return bar

    def reset(self, symbol: Optional[str] = None,
              timeframe: Optional[str] = None, *,
              account_scope: Optional[str] = None) -> int:
        """Drop market data (windows + quotes) for one symbol/timeframe, one
        symbol, or everything. Used by tests, reboots and a venue handover.

        Omitting `account_scope` keeps the historical reset-all behaviour. A
        named scope limits the reset to one account's partition.
        """
        scope = (None if account_scope is None
                 else str(account_scope or "").strip())
        with self._lock:
            if symbol is None and scope is None:
                n = len(self._windows) + len(self._quotes)
                self._windows.clear()
                self._last_pull_at.clear()
                self._quotes.clear()
                self._quote_meta.clear()
                self._quote_shadow.clear()
                self._source_preferences.clear()
                return n

            sym = canonical_symbol(symbol) if symbol is not None else None
            if timeframe is None:
                window_keys = [
                    key for key in self._windows
                    if (sym is None or key[1] == sym)
                    and (scope is None or key[0] == scope)
                ]
            else:
                tf = canonical_timeframe(timeframe)
                window_keys = [
                    key for key in self._windows
                    if (sym is None or key[1] == sym)
                    and key[2] == tf
                    and (scope is None or key[0] == scope)
                ]
            for key in window_keys:
                self._windows.pop(key, None)
                self._last_pull_at.pop(key, None)
            # A reset of a window drops its pin too: a stale pin would
            # otherwise re-source a window the operator just cleared.
            pref_tf = (canonical_timeframe(timeframe)
                       if timeframe is not None else None)
            pref_keys = [
                key for key in self._source_preferences
                if (sym is None or key[1] == sym)
                and (pref_tf is None or key[2] == pref_tf)
                and (scope is None or key[0] == scope)
            ]
            for key in pref_keys:
                self._source_preferences.pop(key, None)

            quote_keys = []
            if timeframe is None:
                quote_keys = [
                    key for key in self._quotes
                    if (sym is None or key[1] == sym)
                    and (scope is None or key[0] == scope)
                ]
            for key in quote_keys:
                self._quotes.pop(key, None)
                self._quote_meta.pop(key, None)
                self._quote_shadow.pop(key, None)
            return len(window_keys) + len(quote_keys)

    def reset_counters(self) -> None:
        """Zero the publish/read/pull statistics (not the market data)."""
        with self._lock:
            self._publishes = 0
            self._reads = 0
            self._pulls = 0
            self._appends = 0

    # -- honest snapshot (API + health) ---------------------------------
    def _snapshot_scope(self, scope: str, now: float) -> Dict[str, Any]:
        """One partition's feed truth. The caller holds the lock."""
        windows = [w.as_dict() for (item_scope, _, _), w
                   in self._windows.items() if item_scope == scope]
        quotes: Dict[str, Any] = {}
        for (item_scope, sym), meta in self._quote_meta.items():
            if item_scope != scope:
                continue
            key = (item_scope, sym)
            q = self._quotes.get(key)
            age = self._age_of(q, now)
            if q is None:
                freshness = "missing"
            elif age is None:
                freshness = "stale"
            else:
                freshness = ("fresh" if age <= self._stale_quote_seconds
                             else "stale")
            quotes[sym] = {
                "source": meta.get("source"),
                "bid": float(getattr(q, "bid", 0.0) or 0.0),
                "ask": float(getattr(q, "ask", 0.0) or 0.0),
                "last_price": float(getattr(q, "last_price", 0.0) or 0.0),
                "tick_time": meta.get("tick_time") or None,
                "age_seconds": None if age is None else round(age, 3),
                "freshness": freshness,
                "derived": bool(meta.get("derived")),
                "published_at": meta.get("published_at"),
                "shadowed": list(self._quote_shadow.get(key, [])),
            }
        windows.sort(key=lambda w: (w["symbol"], w["timeframe"]))
        # `windows`/`quotes` are gauges, so they describe this partition.
        # `publishes`/`appends`/`reads`/`pulls` are process counters and stay
        # global; a scoped read must not make them look like they restarted.
        counters = {"publishes": self._publishes, "appends": self._appends,
                    "reads": self._reads, "pulls": self._pulls,
                    "windows": len(windows),
                    "quotes": len(quotes)}
        # `feeds` = sources the plane may *pull* from (registered
        # fetchers). `sources` = sources that actually *published* the
        # data in this snapshot. They are different things: a registered
        # puller that never published must never be reported as the
        # origin of a price, or the health line would name a source the
        # data did not come from.
        feeds = sorted(source for item_scope, source in self._feeds
                       if item_scope == scope)
        sources = sorted({w["source"] for w in windows if w.get("source")}
                         | {q["source"] for q in quotes.values()
                            if q.get("source")})
        symbols = sorted(set(quotes) | {w["symbol"] for w in windows})
        return {
            "at": now,
            "feeds": feeds,
            "sources": sources,
            "symbols": symbols,
            "windows": windows,
            "quotes": quotes,
            "counters": counters,
            "source_preferences": {
                f"{sym}/{tf}": src
                for (item_scope, sym, tf), src
                in self._source_preferences.items()
                if item_scope == scope},
            "summary": {
                "quotes_total": len(quotes),
                "quotes_fresh": sum(1 for q in quotes.values()
                                    if q["freshness"] == "fresh"),
                "windows_total": len(windows),
                "windows_fresh": sum(1 for w in windows
                                     if w["freshness"] == "fresh"),
                "live": bool(any(q["freshness"] == "fresh" for q in quotes.values())
                             or any(w["freshness"] == "fresh" for w in windows)),
            },
        }

    def snapshot(self, *, account_scope: str = "",
                 include_account_scopes: bool = False) -> Dict[str, Any]:
        """Real feed truth for the operator surface: sources, freshness, ages.

        A snapshot is scoped: by default it describes the shared partition,
        which is what the pre-partition plane always held. With
        `include_account_scopes=True` every partition is merged, because a
        desk that publishes only into its own account scope is otherwise
        invisible to `/system/health` and the operator reads "no market feed"
        while the desks are running.

        Merged quotes are keyed `scope/symbol` for account partitions (the
        shared partition keeps the bare symbol): two accounts can hold the
        same symbol at different prices, and collapsing them would invent a
        quote that no feed published.
        """
        scope = str(account_scope or "").strip()
        merge = bool(include_account_scopes) and not scope
        now = _now()
        with self._lock:
            if merge:
                present = sorted(
                    {item for item, _, _ in self._windows}
                    | {item for item, _ in self._quote_meta}
                    | {item for item, _ in self._feeds})
                scopes = present or [""]
            else:
                scopes = [scope]
            parts = [self._snapshot_scope(item, now) for item in scopes]
        if not merge:
            return parts[0]
        merged: Dict[str, Any] = {
            "at": now,
            "scopes": scopes,
            "feeds": sorted({feed for part in parts for feed in part["feeds"]}),
            "sources": sorted({source for part in parts
                               for source in part["sources"]}),
            "symbols": sorted({symbol for part in parts
                               for symbol in part["symbols"]}),
            "windows": [],
            "quotes": {},
            "counters": {},
        }
        for item, part in zip(scopes, parts):
            for window in part["windows"]:
                merged["windows"].append({**window, "account_scope": item})
            for symbol, quote_row in part["quotes"].items():
                key = f"{item}/{symbol}" if item else symbol
                merged["quotes"][key] = {**quote_row, "account_scope": item}
        merged["windows"].sort(key=lambda w: (w["account_scope"], w["symbol"],
                                              w["timeframe"]))
        # Every partition repeats these process-wide counters; retain one copy.
        for counter in ("publishes", "appends", "reads", "pulls"):
            merged["counters"][counter] = parts[0]["counters"][counter]
        for counter in ("windows", "quotes"):
            merged["counters"][counter] = sum(
                part["counters"][counter] for part in parts)
        merged["summary"] = {
            "quotes_total": len(merged["quotes"]),
            "quotes_fresh": sum(1 for q in merged["quotes"].values()
                                if q["freshness"] == "fresh"),
            "windows_total": len(merged["windows"]),
            "windows_fresh": sum(1 for w in merged["windows"]
                                 if w["freshness"] == "fresh"),
            "live": bool(any(q["freshness"] == "fresh"
                             for q in merged["quotes"].values())
                         or any(w["freshness"] == "fresh"
                                for w in merged["windows"])),
        }
        return merged


@dataclass(frozen=True)
class MarketPlaneScope:
    """Account view over the single process-wide market plane."""

    plane: MarketPlane
    account_scope: str

    def register_feed(self, source: str, fetcher: CandleFetcher) -> None:
        self.plane.register_feed(source, fetcher,
                                 account_scope=self.account_scope)

    def unregister_feed(self, source: str) -> None:
        self.plane.unregister_feed(source, account_scope=self.account_scope)

    def feeds(self) -> List[str]:
        return self.plane.feeds(account_scope=self.account_scope)

    def publish_quote(self, quote: MarketState, source: str = "mt5", *,
                      derived: bool = False,
                      mirror_state: bool = False) -> MarketState:
        return self.plane.publish_quote(
            quote, source, derived=derived, mirror_state=mirror_state,
            account_scope=self.account_scope)

    def publish_candles(self, symbol: str, timeframe: str,
                        candles: Sequence[Candle], source: str = "mt5", *,
                        fetched_at: Optional[float] = None) -> Optional[FeedWindow]:
        return self.plane.publish_candles(
            symbol, timeframe, candles, source, fetched_at=fetched_at,
            account_scope=self.account_scope)

    def append_bars(self, symbol: str, timeframe: str,
                    bars: Sequence[Candle], source: str = "bridge", *,
                    fetched_at: Optional[float] = None) -> int:
        return self.plane.append_bars(
            symbol, timeframe, bars, source, fetched_at=fetched_at,
            account_scope=self.account_scope)

    def read(self, symbol: str, timeframe: str, count: int = 300, *,
             allow_pull: bool = True,
             max_age_seconds: Optional[float] = None) -> MarketRead:
        return self.plane.read(
            symbol, timeframe, count, allow_pull=allow_pull,
            max_age_seconds=max_age_seconds,
            account_scope=self.account_scope)

    def window(self, symbol: str, timeframe: str) -> Optional[FeedWindow]:
        return self.plane.window(symbol, timeframe,
                                 account_scope=self.account_scope)

    def window_sources(self, symbols: Optional[Sequence[str]] = None,
                       timeframes: Optional[Sequence[str]] = None,
                       ) -> Dict[str, Optional[str]]:
        return self.plane.window_sources(
            symbols, timeframes, account_scope=self.account_scope)

    def candles(self, symbol: str, timeframe: str,
                limit: Optional[int] = None) -> List[Candle]:
        return self.plane.candles(symbol, timeframe, limit,
                                  account_scope=self.account_scope)

    def quote(self, symbol: str) -> Optional[MarketState]:
        return self.plane.quote(symbol, account_scope=self.account_scope)

    def quote_read(self, symbol: str,
                   now: Optional[float] = None) -> MarketRead:
        return self.plane.quote_read(symbol, now,
                                     account_scope=self.account_scope)

    def refresh(self, symbol: str, timeframe: str, count: int = 300,
                source: Optional[str] = None) -> Optional[FeedWindow]:
        return self.plane.refresh(symbol, timeframe, count, source,
                                  account_scope=self.account_scope)

    def reset(self, symbol: Optional[str] = None,
              timeframe: Optional[str] = None) -> int:
        return self.plane.reset(symbol, timeframe,
                                account_scope=self.account_scope)

    def snapshot(self) -> Dict[str, Any]:
        return self.plane.snapshot(account_scope=self.account_scope)

    def set_source_preference(self, symbol: str, timeframe: str,
                              source: str) -> None:
        self.plane.set_source_preference(
            symbol, timeframe, source, account_scope=self.account_scope)

    def clear_source_preference(self, symbol: str,
                                timeframe: str) -> bool:
        return self.plane.clear_source_preference(
            symbol, timeframe, account_scope=self.account_scope)

    def source_preference(self, symbol: str,
                          timeframe: str) -> Optional[str]:
        return self.plane.source_preference(
            symbol, timeframe, account_scope=self.account_scope)

    def source_preferences(self) -> Dict[str, str]:
        return self.plane.source_preferences(
            account_scope=self.account_scope)


# The live process-wide plane. Backtests/labs/tests instantiate their own.
market_plane = MarketPlane()
