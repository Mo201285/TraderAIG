"""Shadow wiring: governor check, BLS calendar, account toggles.

Nothing here may veto: would_block is measurement, live_effect none.
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from accounts.trading_windows import (
    AccountTradingWindowsError, AccountTradingWindowsService)
from core.contracts import TradeDirection
from core.state import AccountState, CanonicalState, MarketState
from decision.candidate import TradeCandidate
from risk.governor import RiskGovernor, RiskDecisionKind
from risk.news_calendar import (
    BLS_SNAPSHOT_MAX_AGE, load_bls_calendar, merge_calendars,
    verify_bls_snapshot)
from risk.trading_windows import CalendarSnapshot, NewsEvent

UTC = timezone.utc
RETRIEVED = datetime(2026, 12, 21, 10, 18, tzinfo=UTC)
# Employment Situation 2027-01-08 08:30 ET = 13:30 UTC.
NFP = datetime(2027, 1, 8, 13, 30, tzinfo=UTC)


def make_governor(resolver=None, sink=None):
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    s.upsert_market(MarketState(
        symbol="XAUUSD", bid=2000.0, ask=2000.5, spread=0.5,
        last_price=2000.25, last_tick_time=1.0, tick_size=0.01,
        tick_value=1.0, volume_min=0.01, volume_step=0.01,
        volume_max=100.0))
    return RiskGovernor(
        state_ref=s,
        trading_windows_shadow_resolver=resolver,
        trading_windows_shadow_sink=sink)


def candidate():
    return TradeCandidate(
        candidate_id="c-tw", thesis_id="t1", symbol="XAUUSD",
        direction=TradeDirection.LONG, entry=2000.0, stop_loss=1990.0,
        take_profit=2020.0, size=0.1, risk_reward=2.0, confidence=0.8)


def shadow_check(decision):
    return next(c for c in decision.checks
                if c["name"] == "trading_windows_shadow")


def test_governor_shadow_inert_without_resolver():
    d = make_governor().veto_reason(candidate())
    check = shadow_check(d)
    assert check["passed"] and not check["active"]
    assert check["detail"]["reason"] == "shadow_resolver_not_wired"


def test_governor_shadow_would_block_never_vetoes():
    calendar = CalendarSnapshot(
        (NewsEvent("CPI", "USD", "high", NFP, "test"),),
        NFP - timedelta(hours=1), "test", ("USD",))
    records = []
    g = make_governor(
        resolver=lambda account_id, cand: {
            "settings": {}, "calendar": calendar,
            "now": NFP - timedelta(minutes=3)},
        sink=records.append)
    d = g.veto_reason(candidate(), account_id="acct-1")
    check = shadow_check(d)
    assert check["active"] and check["would_block"] and check["passed"]
    assert check["live_effect"] == "none"
    assert d.kind == RiskDecisionKind.APPROVED  # shadow never blocks
    assert records and records[0]["would_block"]
    assert records[0]["account_id"] == "acct-1"


def test_governor_shadow_resolver_failure_named_not_raised():
    def boom(account_id, cand):
        raise RuntimeError("calendar down")
    d = make_governor(resolver=boom).veto_reason(candidate())
    check = shadow_check(d)
    assert check["passed"] and not check["active"]
    assert check["detail"]["reason"] == "shadow_evaluation_failed"
    assert d.kind == RiskDecisionKind.APPROVED


def test_bls_snapshot_complete_usd_within_max_age():
    calendar, problems = load_bls_calendar(now=RETRIEVED + timedelta(days=2))
    assert problems == []
    assert calendar.complete_currencies == ("USD",)
    assert len(calendar.events) == 72
    assert BLS_SNAPSHOT_MAX_AGE == timedelta(days=10)


def test_bls_snapshot_stale_named_and_incomplete():
    calendar, problems = load_bls_calendar(
        now=RETRIEVED + timedelta(days=11))
    assert "news_calendar_stale:bls_snapshot_age_exceeded" in problems
    assert calendar.complete_currencies == ()


def test_bls_snapshot_tamper_breaks_seal(tmp_path):
    source = (Path(__file__).resolve().parents[2]
              / "config" / "news" / "bls-schedule-snapshot.json")
    snapshot = json.loads(source.read_text(encoding="utf-8"))
    snapshot["events"][0]["title"] = "Forged"
    forged = tmp_path / "forged.json"
    forged.write_text(json.dumps(snapshot), encoding="utf-8")
    calendar, problems = load_bls_calendar(forged, now=RETRIEVED)
    assert "bls_snapshot_seal_mismatch" in problems
    assert calendar.complete_currencies == ()
    assert verify_bls_snapshot(snapshot, now=RETRIEVED)


def test_merge_calendars_stale_source_loses_completeness():
    now = NFP
    fresh = CalendarSnapshot((), now - timedelta(hours=1), "fed", ("USD",))
    stale = CalendarSnapshot((), now - timedelta(days=30), "bls", ("EUR",))
    merged = merge_calendars(
        [(fresh, timedelta(hours=6)), (stale, BLS_SNAPSHOT_MAX_AGE)], now)
    assert merged.complete_currencies == ("USD",)
    assert merged.source == "fed+bls"


class FakeRepo:
    def __init__(self):
        self.rows = {"acct-1": {"account_id": "acct-1"}}
        self.windows = {"acct-1": {}}

    def get(self, account_id):
        return self.rows.get(account_id)

    def get_trading_windows(self, account_id):
        return self.windows.get(account_id)

    def set_trading_windows(self, account_id, settings):
        if account_id not in self.rows:
            return False
        self.windows[account_id] = settings
        return True


def test_account_toggles_defaults_and_update():
    svc = AccountTradingWindowsService(repo=FakeRepo())
    view = svc.get("acct-1")
    assert view["source"] == "approved_defaults"
    assert view["trading_windows"]["news_guard_enabled"] is True
    assert view["trading_windows"]["weekend_guard_enabled"] is False
    view = svc.update("acct-1", {"weekend_guard_enabled": True,
                                 "news_guard_enabled": False})
    assert view["source"] == "account"
    assert view["trading_windows"]["weekend_guard_enabled"] is True
    assert view["mode"] == "shadow" and view["live_effect"] == "none"


def test_account_toggles_refuse_live_mode_and_unknown_account():
    svc = AccountTradingWindowsService(repo=FakeRepo())
    for changes, code in (({"mode": "live"},
                           "unknown_trading_windows_fields"),
                          ({"news_minutes_before": 999},
                           "trading_windows_invalid"),
                          ({}, "empty_trading_windows")):
        try:
            svc.update("acct-1", changes)
            raise AssertionError("expected refusal")
        except AccountTradingWindowsError as exc:
            assert exc.code == code
    try:
        svc.get("nope")
        raise AssertionError("expected refusal")
    except AccountTradingWindowsError as exc:
        assert exc.status_code == 404
