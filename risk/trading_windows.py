"""Per-account news/weekend entry windows, shadow-first.

Approved 2026-12-21: block *new entries only* from 5 minutes before to
5 minutes after a high-impact event touching the symbol; existing
positions (including those opened an hour/day earlier) are never closed
or reduced by this guard. News guard defaults on, weekend guard off;
both are dynamic per-account toggles. Calendar blindness is named
fail-closed. Crypto is excluded from the weekend guard entirely (Mohamed, 2026-12-21).

This module is pure and shadow-only: it returns ``would_block`` with
``live_effect: none``. Wiring it as a live refusal is a separate
governance decision after a shadow week.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple

ENTRY_ACTIONS = frozenset({"open", "increase", "entry"})
SAFE_ACTIONS = frozenset({"close", "reduce", "cancel", "modify_sl_tp"})
DEFAULT_CALENDAR_MAX_AGE = timedelta(hours=6)

_CURRENCIES = ("EUR", "USD", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD")
_SYMBOL_CURRENCIES = {
    "XAUUSD": ("USD",), "XAGUSD": ("USD",),
    "BTCUSD": ("USD",), "ETHUSD": ("USD",),
    "US30": ("USD",), "NAS100": ("USD",), "SPX500": ("USD",),
    "UK100": ("GBP",), "DE40": ("EUR",), "JPN225": ("JPY",),
}
_CRYPTO_PREFIXES = ("BTC", "ETH", "LTC", "XRP", "SOL", "ADA", "DOGE")


def symbol_currencies(symbol: str) -> Tuple[str, ...]:
    s = (symbol or "").strip().upper()
    if s in _SYMBOL_CURRENCIES:
        return _SYMBOL_CURRENCIES[s]
    found = tuple(c for c in _CURRENCIES if c in s)
    return found or ("USD",)


def is_crypto(symbol: str) -> bool:
    return (symbol or "").strip().upper().startswith(_CRYPTO_PREFIXES)


@dataclass(frozen=True)
class TradingWindowsSettings:
    news_guard_enabled: bool = True
    weekend_guard_enabled: bool = False
    news_minutes_before: int = 5
    news_minutes_after: int = 5
    weekend_close_lead_minutes: int = 120
    mode: str = "shadow"

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "TradingWindowsSettings":
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("trading_windows must be an object")
        allowed = {f for f in cls.__dataclass_fields__}
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise ValueError(f"trading_windows unknown field(s): {unknown}")
        out = cls(**data)
        out.validate()
        return out

    def validate(self) -> None:
        for name in ("news_guard_enabled", "weekend_guard_enabled"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"trading_windows.{name} must be boolean")
        for name, hi in (("news_minutes_before", 120),
                         ("news_minutes_after", 120),
                         ("weekend_close_lead_minutes", 1440)):
            v = getattr(self, name)
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= hi:
                raise ValueError(f"trading_windows.{name} must be int 0..{hi}")
        if self.mode != "shadow":
            raise ValueError("trading_windows.mode must be 'shadow' until "
                             "live enforcement is separately approved")

    def as_dict(self) -> Dict[str, Any]:
        return {
            "news_guard_enabled": self.news_guard_enabled,
            "weekend_guard_enabled": self.weekend_guard_enabled,
            "news_minutes_before": self.news_minutes_before,
            "news_minutes_after": self.news_minutes_after,
            "weekend_close_lead_minutes": self.weekend_close_lead_minutes,
            "mode": self.mode,
        }


@dataclass(frozen=True)
class NewsEvent:
    title: str
    currency: str
    impact: str
    event_time: datetime
    source: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"title": self.title, "currency": self.currency,
                "impact": self.impact,
                "event_time": _utc(self.event_time).isoformat(),
                "source": self.source}


@dataclass(frozen=True)
class CalendarSnapshot:
    events: Tuple[NewsEvent, ...] = ()
    fetched_at: Optional[datetime] = None
    source: str = ""
    complete_currencies: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ExistingPosition:
    symbol: str
    opened_at: datetime


@dataclass(frozen=True)
class TradingWindowDecision:
    allowed: bool
    would_block: bool
    reasons: Tuple[str, ...] = ()
    details: Dict[str, Any] = field(default_factory=dict)
    live_effect: str = "none"
    mode: str = "shadow"

    def as_dict(self) -> Dict[str, Any]:
        return {"allowed": self.allowed, "would_block": self.would_block,
                "reasons": list(self.reasons), "details": self.details,
                "live_effect": self.live_effect, "mode": self.mode}


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def evaluate_trading_windows(
    *, symbol: str, now: datetime,
    settings: Optional[TradingWindowsSettings] = None,
    calendar: Optional[CalendarSnapshot] = None,
    action: str = "open",
    existing_positions: Sequence[ExistingPosition] = (),
    provider_block_reasons: Iterable[str] = (),
    calendar_max_age: timedelta = DEFAULT_CALENDAR_MAX_AGE,
) -> TradingWindowDecision:
    """Shadow-evaluate one proposed action. Never closes anything."""
    cfg = settings or TradingWindowsSettings()
    cfg.validate()
    now_utc = _utc(now)
    act = (action or "").strip().lower()
    ages = [
        {"symbol": p.symbol,
         "age_minutes": max(0.0, (now_utc - _utc(p.opened_at)).total_seconds() / 60),
         "action": "untouched"}
        for p in existing_positions
    ]
    details: Dict[str, Any] = {
        "symbol": symbol, "action": act, "settings": cfg.as_dict(),
        "existing_positions": ages,
    }
    if act in SAFE_ACTIONS:
        return TradingWindowDecision(True, False, (), details)
    if act not in ENTRY_ACTIONS:
        return TradingWindowDecision(
            True, True, ("unknown_action_fail_closed",), details)

    reasons = [f"provider:{r}" for r in provider_block_reasons if r]

    if cfg.news_guard_enabled:
        currencies = symbol_currencies(symbol)
        details["currencies"] = list(currencies)
        blind = None
        if calendar is None or calendar.fetched_at is None:
            blind = "news_calendar_unavailable"
        elif now_utc - _utc(calendar.fetched_at) > calendar_max_age:
            blind = "news_calendar_stale"
        elif not set(currencies).issubset(
                {c.upper() for c in calendar.complete_currencies}):
            blind = "news_calendar_incomplete"
        if blind:
            reasons.append(blind)
            details["calendar_source"] = getattr(calendar, "source", "")
        else:
            for event in calendar.events:
                if event.impact.strip().lower() != "high":
                    continue
                if event.currency.strip().upper() not in currencies:
                    continue
                start = _utc(event.event_time) - timedelta(
                    minutes=cfg.news_minutes_before)
                end = _utc(event.event_time) + timedelta(
                    minutes=cfg.news_minutes_after)
                if start <= now_utc < end:
                    reasons.append("news_window_high_impact")
                    details["event"] = event.as_dict()
                    details["window"] = {"start": start.isoformat(),
                                          "end": end.isoformat()}
                    break

    if cfg.weekend_guard_enabled:
        weekday = now_utc.weekday()  # Mon=0 .. Sun=6, UTC
        friday_lead = (
            weekday == 4
            and now_utc.hour * 60 + now_utc.minute
            >= 24 * 60 - cfg.weekend_close_lead_minutes)
        # Crypto is excluded from the weekend guard entirely.
        if (weekday >= 5 or friday_lead) and not is_crypto(symbol):
            reasons.append("weekend_window")
            details["weekend"] = {"weekday_utc": weekday,
                                   "friday_lead": friday_lead}

    would = bool(reasons)
    # Shadow: allowed stays True; would_block is the measurement.
    return TradingWindowDecision(True, would, tuple(reasons), details)
