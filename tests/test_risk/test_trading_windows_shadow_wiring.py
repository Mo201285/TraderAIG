"""Shadow wiring: governor check, BLS calendar, account toggles.

Nothing here may veto: would_block is measurement, live_effect none.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from accounts.trading_windows import (
    AccountTradingWindowsError, AccountTradingWindowsService)
from core.contracts import TradeDirection
from core.state import AccountState, CanonicalState, MarketState
from decision.candidate import TradeCandidate
from operations import trading_windows_shadow as shadow_module
from operations.trading_windows_shadow import (
    make_trading_windows_shadow_resolver,
    make_trading_windows_shadow_sink)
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


def _would_block_resolver(account_id, cand):
    calendar = CalendarSnapshot(
        (NewsEvent("CPI", "USD", "high", NFP, "test"),),
        NFP - timedelta(hours=1), "test", ("USD",))
    return {"settings": {}, "calendar": calendar,
            "now": NFP - timedelta(minutes=3)}


def _populated_state():
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    s.upsert_market(MarketState(
        symbol="XAUUSD", bid=2000.0, ask=2000.5, spread=0.5,
        last_price=2000.25, last_tick_time=1.0, tick_size=0.01,
        tick_value=1.0, volume_min=0.01, volume_step=0.01,
        volume_max=100.0))
    return s


def _neutralize_other_gates(governor):
    # Isolate the shadow check: other live gates are covered by
    # their own suites; here only would_block must not veto.
    governor._stage_resolver = None
    governor._require_strategy_linkage = False
    governor._live_execution = False
    governor._evaluation_scope_resolver = None
    governor._evaluation_halt_store = None


def test_shadow_sink_appends_jsonl_tagged_with_source(tmp_path):
    path = tmp_path / "shadow.jsonl"
    sink = make_trading_windows_shadow_sink(source="desk", path=path)
    sink({"candidate_id": "c1", "would_block": True,
          "live_effect": "none"})
    sink({"candidate_id": "c2", "would_block": False,
          "live_effect": "none"})
    rows = [json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["candidate_id"] for r in rows] == ["c1", "c2"]
    assert all(r["source"] == "desk" for r in rows)


def test_resolver_caches_calendar_and_db_settings_with_ttl(
        tmp_path, monkeypatch):
    bls = tmp_path / "bls.json"
    bls.write_text("{}", encoding="utf-8")
    calls = {"db": 0, "calendar": 0}

    def fake_db(account_id):
        calls["db"] += 1
        return {"news_guard_enabled": False}

    def fake_calendar(path, now=None):
        calls["calendar"] += 1
        return (CalendarSnapshot(
            (NewsEvent("CPI", "USD", "high", NFP, "test"),),
            RETRIEVED, "bls_official_snapshot", ("USD",)), [])

    monkeypatch.setattr(shadow_module, "_settings_from_db", fake_db)
    monkeypatch.setattr(shadow_module, "load_bls_calendar", fake_calendar)
    clock = {"now": RETRIEVED + timedelta(days=1)}
    resolve = make_trading_windows_shadow_resolver(
        bls_snapshot_path=bls, clock=lambda: clock["now"])

    first = resolve("acct-1", candidate())
    second = resolve("acct-1", candidate())
    assert calls == {"db": 1, "calendar": 1}  # cached, no re-parse
    assert first["settings"].news_guard_enabled is False
    assert second["calendar"].complete_currencies == ("USD",)

    clock["now"] += timedelta(seconds=61)  # toggle TTL expires
    resolve("acct-1", candidate())
    assert calls == {"db": 2, "calendar": 1}

    stat = bls.stat()  # snapshot file changed: re-read once
    os.utime(bls, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    resolve("acct-1", candidate())
    assert calls["calendar"] == 2

    # Cached snapshot still ages out by name on schedule.
    clock["now"] = RETRIEVED + timedelta(days=11)
    stale = resolve("acct-1", candidate())
    assert calls["calendar"] == 2  # no re-parse to learn staleness
    assert stale["calendar"].complete_currencies == ()
    assert ("news_calendar_stale:bls_snapshot_age_exceeded"
            in stale["calendar_problems"])


def test_resolver_caches_profile_registry_by_mtime(tmp_path, monkeypatch):
    profiles_file = tmp_path / "account_profiles.json"
    profiles_file.write_text("{}", encoding="utf-8")
    bls = tmp_path / "bls.json"
    bls.write_text("{}", encoding="utf-8")
    profile = SimpleNamespace(
        login="71001", server="S",
        effective_trading_windows=lambda: {"weekend_guard_enabled": True})
    calls = {"registry": 0}

    def fake_load_registry(path):
        calls["registry"] += 1
        return {"december-a": profile}

    monkeypatch.setattr(shadow_module, "_settings_from_db",
                        lambda account_id: None)
    monkeypatch.setattr("operations.account_profile.load_registry",
                        fake_load_registry)
    monkeypatch.setattr(
        shadow_module, "load_bls_calendar",
        lambda path, now=None: (CalendarSnapshot(
            (), RETRIEVED, "bls_official_snapshot", ("USD",)), []))
    resolve = make_trading_windows_shadow_resolver(
        profiles_path=profiles_file, bls_snapshot_path=bls,
        clock=lambda: RETRIEVED + timedelta(days=1))

    got = resolve("71001@S", candidate())
    assert got["settings"].weekend_guard_enabled is True
    resolve("71001@S", candidate())
    assert calls["registry"] == 1  # mtime cache hit

    stat = profiles_file.stat()
    os.utime(profiles_file,
             ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    resolve("71001@S", candidate())
    assert calls["registry"] == 2  # changed file re-read


def test_desk_governor_wired_shadow_and_never_vetoes(
        tmp_path, monkeypatch):
    import accounts.desk as desk_module

    records, sources = [], []
    monkeypatch.setattr(
        desk_module, "make_trading_windows_shadow_resolver",
        lambda: _would_block_resolver)
    monkeypatch.setattr(
        desk_module, "make_trading_windows_shadow_sink",
        lambda source: (sources.append(source), records.append)[1])
    manager = desk_module.AccountDecisionDeskManager(
        account_repo=object(), data_dir=tmp_path)
    governor = manager._governor("acct-1", _populated_state(),
                                 is_real=False)
    assert governor._trading_windows_shadow_resolver is not None
    assert governor._trading_windows_shadow_sink is not None
    assert sources == ["desk"]

    _neutralize_other_gates(governor)
    d = governor.veto_reason(candidate(), account_id="acct-1")
    check = shadow_check(d)
    assert check["active"] and check["would_block"] and check["passed"]
    assert d.kind == RiskDecisionKind.APPROVED
    assert records and records[0]["account_id"] == "acct-1"


def test_mt5_gate_wired_shadow_passes_login_server_never_vetoes(
        monkeypatch):
    import execution.mt5_adapter as adapter_module

    records, sources = [], []
    monkeypatch.setattr(
        adapter_module, "make_trading_windows_shadow_resolver",
        lambda: _would_block_resolver)
    monkeypatch.setattr(
        adapter_module, "make_trading_windows_shadow_sink",
        lambda source: (sources.append(source), records.append)[1])
    adapter = adapter_module.MT5Adapter(
        login=71001, server="S", password="")
    gate = adapter._gate
    assert gate._trading_windows_shadow_resolver is not None
    assert gate._trading_windows_shadow_sink is not None
    assert sources == ["mt5_gate"]

    gate._state = _populated_state()
    _neutralize_other_gates(gate)
    assert adapter._gate_enable(candidate(), None) is True
    assert records and records[0]["would_block"]
    assert records[0]["account_id"] == "71001@S"
