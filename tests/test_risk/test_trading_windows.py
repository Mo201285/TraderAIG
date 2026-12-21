import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.account_profile import AccountProfile
from risk.trading_windows import (
    CalendarSnapshot, ExistingPosition, NewsEvent,
    TradingWindowsSettings, evaluate_trading_windows,
)

UTC = timezone.utc
EVENT = datetime(2026, 12, 22, 13, 30, tzinfo=UTC)  # Tuesday


def cal(events=(), complete=("USD", "EUR")):
    return CalendarSnapshot(tuple(events), EVENT - timedelta(hours=1),
                            "official-test", complete)


def high(currency="USD", when=EVENT):
    return NewsEvent("CPI", currency, "high", when, "official-test")


def ev(now, **kw):
    kw.setdefault("calendar", cal([high()]))
    return evaluate_trading_windows(symbol="EURUSD", now=now, **kw)


def test_defaults_news_on_weekend_off_shadow():
    s = TradingWindowsSettings()
    assert s.news_guard_enabled and not s.weekend_guard_enabled
    assert (s.news_minutes_before, s.news_minutes_after) == (5, 5)
    assert s.mode == "shadow"


def test_five_minutes_before_and_after_would_block_entry_only():
    for now in (EVENT - timedelta(minutes=5), EVENT - timedelta(seconds=1),
                EVENT, EVENT + timedelta(minutes=4, seconds=59)):
        d = ev(now)
        assert d.would_block and d.allowed  # shadow: no live block
        assert d.reasons == ("news_window_high_impact",)
        assert d.live_effect == "none"
    assert not ev(EVENT - timedelta(minutes=5, seconds=1)).would_block
    assert not ev(EVENT + timedelta(minutes=5)).would_block


def test_existing_hour_and_day_old_positions_untouched():
    d = ev(EVENT - timedelta(minutes=1), existing_positions=[
        ExistingPosition("EURUSD", EVENT - timedelta(hours=1)),
        ExistingPosition("EURUSD", EVENT - timedelta(days=1)),
    ])
    assert d.would_block  # new entry only
    assert [p["action"] for p in d.details["existing_positions"]] == [
        "untouched", "untouched"]
    assert d.details["existing_positions"][0]["age_minutes"] == 59


def test_safe_actions_always_allowed_and_increase_blocked():
    for action in ("close", "reduce", "cancel", "modify_sl_tp"):
        assert not ev(EVENT, action=action).would_block
    assert ev(EVENT, action="increase").would_block


def test_non_touching_currency_and_low_impact_do_not_block():
    d = evaluate_trading_windows(
        symbol="EURUSD", now=EVENT,
        calendar=cal([high("JPY"),
                      NewsEvent("x", "USD", "low", EVENT)]))
    assert not d.would_block


def test_calendar_blindness_named_fail_closed():
    assert ev(EVENT, calendar=None).reasons == ("news_calendar_unavailable",)
    stale = CalendarSnapshot((), EVENT - timedelta(hours=7), "x", ("USD", "EUR"))
    assert ev(EVENT, calendar=stale).reasons == ("news_calendar_stale",)
    incomplete = cal((), complete=("USD",))
    assert ev(EVENT, calendar=incomplete).reasons == (
        "news_calendar_incomplete",)


def test_dynamic_toggles_per_account():
    off = TradingWindowsSettings(news_guard_enabled=False)
    assert not ev(EVENT, settings=off, calendar=None).would_block
    # Provider block is stricter: owner toggle cannot open it.
    d = ev(EVENT, settings=off, calendar=None,
           provider_block_reasons=["news_denied"])
    assert d.reasons == ("provider:news_denied",)


def test_weekend_blocks_non_crypto_only_crypto_excluded():
    saturday = datetime(2026, 12, 26, 12, tzinfo=UTC)
    fresh = CalendarSnapshot((), saturday, "official-test", ("USD", "EUR"))
    on = TradingWindowsSettings(weekend_guard_enabled=True)
    d = evaluate_trading_windows(symbol="EURUSD", now=saturday,
                                 settings=on, calendar=fresh)
    assert d.reasons == ("weekend_window",) and d.allowed
    # Mohamed correction: crypto never enters the weekend guard.
    c = evaluate_trading_windows(symbol="BTCUSD", now=saturday,
                                 settings=on, calendar=fresh)
    assert not c.would_block
    assert not evaluate_trading_windows(
        symbol="EURUSD", now=saturday, calendar=fresh).would_block


def test_profile_defaults_and_stored_toggle_roundtrip():
    p = AccountProfile.from_dict({"venue": "mt5"}, "a")
    assert p.effective_trading_windows()["news_guard_enabled"] is True
    assert p.effective_trading_windows()["weekend_guard_enabled"] is False
    q = AccountProfile.from_dict(
        {"venue": "mt5", "trading_windows": {
            "news_guard_enabled": False, "weekend_guard_enabled": True}}, "b")
    assert q.to_dict()["trading_windows"]["weekend_guard_enabled"] is True
    bad = AccountProfile.from_dict(
        {"venue": "mt5", "trading_windows": {"mode": "live"}}, "c")
    assert "trading_windows_invalid" in bad.validate().codes()
