"""The live sync cycle observes the durable challenge baseline (step 4).

The governor deliberately does NOT observe (a veto must not move the
reference points), so the reconciliation pass is the only live writer:
after sync_account() the adapter folds the venue reading into the
challenge service, which persists the peak, the day's start and the
trading-day count. The durable peak is what the challenge verdict's
trailing drawdown is measured from; before this wiring it stayed NULL
on every worker-observed account, so the verdict measured trailing
drawdown from the static start_equity instead.

Tests use a ChallengeService with no store (store=None) so nothing
touches the live database.
"""

import datetime
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import challenge.live as live_mod
import challenge.service as service_mod
import execution.mt5_adapter as adapter_mod
from challenge.service import ChallengeService
from core.state import AccountState, state as _state
from execution.mt5_adapter import MT5Adapter


def _epoch(year, month, day, hour=0, minute=0):
    """UTC epoch for a civil time, so day boundaries are exact."""
    return datetime.datetime(year, month, day, hour, minute,
                             tzinfo=datetime.timezone.utc).timestamp()


def _account(equity, balance=None):
    return AccountState(login=123456,
                        balance=balance if balance is not None else equity,
                        equity=equity, margin=0.0, server="Broker-Demo")


@pytest.fixture(autouse=True)
def _reset_canonical_state():
    """Each observe test starts from clean canonical state, and the
    process-wide state is put back exactly as it was found afterwards.

    The canonical state is process-wide, so nulling it in teardown
    without restoring leaks account=None into every later file in the
    process (CI #325: the tournament-window tests crash on
    live_state.account being None before their cleanup runs, which
    strands their seeded policy and fails the routes file too). The
    saved objects are restored by reference: during a test the account
    is replaced (run_sync_cycle) or left None, so an attribute-wise
    restore onto the current object would write old values onto the
    wrong object -- or silently do nothing on None.
    """
    prev_account = _state.account
    prev_risk = _state.risk
    prev_market = dict(_state.market)
    _state.account = None
    _state.risk = _state.risk.__class__()
    _state.market.clear()
    try:
        yield
    finally:
        _state.account = prev_account
        _state.risk = prev_risk
        _state.market.clear()
        _state.market.update(prev_market)


@pytest.fixture
def svc(monkeypatch):
    """A test challenge service standing in for the module singleton."""
    service = ChallengeService(store=None, restore=False)
    service.declare_baseline("123456", 100000.0, source="test", verified=True)
    monkeypatch.setattr(service_mod, "challenge_service", service)
    # December has no registered broker offset: the day rolls on the
    # UTC day window the trading tables use.
    monkeypatch.setattr(live_mod, "live_policy",
                        lambda: SimpleNamespace(
                            server_utc_offset_hours=None))
    return service


@pytest.fixture
def adapter():
    a = MT5Adapter()
    # Observe every call in tests; the 60s throttle is covered by its own
    # test below.
    a._baseline_observe_min_interval_s = 0.0
    return a


def test_observe_folds_peak_day_and_trading_days(svc, adapter):
    """One observation turns the declared row into a live baseline."""
    adapter._observe_challenge_baseline(
        _account(100100.0), now=_epoch(2026, 12, 4, 12))

    status = svc.baseline_status("123456")
    assert status["equity_peak"] == 100100.0
    assert status["day_start_equity"] == 100100.0
    assert status["day_epoch"] == int(_epoch(2026, 12, 4) // 86400)
    assert status["trading_days"] == 1
    # The row stays declared+gradeable: observing never re-grades it.
    assert status["gradeable"] is True


def test_peak_rises_but_never_falls(svc, adapter):
    """The peak is a high-water mark, not a current value."""
    adapter._observe_challenge_baseline(
        _account(100100.0), now=_epoch(2026, 12, 4, 12))
    adapter._observe_challenge_baseline(
        _account(100050.0), now=_epoch(2026, 12, 4, 13))
    assert svc.baseline_status("123456")["equity_peak"] == 100100.0
    adapter._observe_challenge_baseline(
        _account(100200.0), now=_epoch(2026, 12, 4, 14))
    assert svc.baseline_status("123456")["equity_peak"] == 100200.0
    # The low-water mark is the declared start; a lower read never
    # rewrites the start.
    assert svc.baseline_status("123456")["equity_low"] == 100000.0


def test_day_rolls_on_a_new_utc_day(svc, adapter):
    """Midnight UTC opens a new trading day with its own start equity."""
    adapter._observe_challenge_baseline(
        _account(100100.0), now=_epoch(2026, 12, 4, 12))
    adapter._observe_challenge_baseline(
        _account(100150.0), now=_epoch(2026, 12, 5, 1))
    status = svc.baseline_status("123456")
    assert status["day_start_equity"] == 100150.0
    assert status["day_epoch"] == int(_epoch(2026, 12, 5) // 86400)
    assert status["trading_days"] == 2
    assert status["equity_peak"] == 100150.0


def test_registered_offset_rolls_on_the_broker_day(svc, adapter, monkeypatch):
    """A registered broker offset rolls the day on the broker's midnight."""
    monkeypatch.setattr(live_mod, "live_policy",
                        lambda: SimpleNamespace(
                            server_utc_offset_hours=2.0))
    # _Baseline.observe() reads the wall clock for the day boundary when
    # an offset is passed (the helper's `now` only drives its throttle),
    # so the test pins the clock to the same instants it observes at.
    clock = {"now": _epoch(2026, 12, 4, 12)}
    monkeypatch.setattr(service_mod.time, "time", lambda: clock["now"])
    # 12:00 UTC = 14:00 broker Dec 4: broker day Dec 4.
    adapter._observe_challenge_baseline(
        _account(100100.0), now=clock["now"])
    # 21:00 UTC = 23:00 broker Dec 4: still the same broker day.
    clock["now"] = _epoch(2026, 12, 4, 21)
    adapter._observe_challenge_baseline(
        _account(100120.0), now=clock["now"])
    status = svc.baseline_status("123456")
    assert status["trading_days"] == 1
    assert status["day_start_equity"] == 100100.0
    # 23:00 UTC = 01:00 broker Dec 5: the broker day rolls.
    clock["now"] = _epoch(2026, 12, 4, 23)
    adapter._observe_challenge_baseline(
        _account(100150.0), now=clock["now"])
    status = svc.baseline_status("123456")
    assert status["trading_days"] == 2
    assert status["day_start_equity"] == 100150.0
    assert status["day_epoch"] == int((_epoch(2026, 12, 4, 23) + 7200)
                                       // 86400)


def test_zero_equity_reading_is_skipped(svc, adapter):
    """A terminal reporting nothing must not fold a zero into the marks."""
    adapter._observe_challenge_baseline(
        _account(0.0, balance=0.0), now=_epoch(2026, 12, 4, 12))
    status = svc.baseline_status("123456")
    assert status["equity_peak"] is None
    assert status["day_start_equity"] is None
    assert status["trading_days"] == 0


def test_observe_failure_never_breaks_the_cycle(svc, adapter, monkeypatch):
    """A broken observation path degrades to not observing, silently."""
    def _boom(*args, **kwargs):
        raise RuntimeError("store gone")
    monkeypatch.setattr(svc, "observe", _boom)
    adapter._observe_challenge_baseline(
        _account(100100.0), now=_epoch(2026, 12, 4, 12))
    # No raise, and the baseline is untouched.
    assert svc.baseline_status("123456")["equity_peak"] is None


def test_throttle_observes_at_most_once_per_interval(svc, adapter):
    """The durable peak is sampled, not written on every 5s watch tick."""
    adapter._baseline_observe_min_interval_s = 60.0
    calls = []
    original = svc.observe

    def _counting(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    svc.observe = _counting
    adapter._observe_challenge_baseline(
        _account(100100.0), now=_epoch(2026, 12, 4, 12, 0))
    adapter._observe_challenge_baseline(
        _account(100110.0), now=_epoch(2026, 12, 4, 12, 0) + 10)
    assert len(calls) == 1
    adapter._observe_challenge_baseline(
        _account(100120.0), now=_epoch(2026, 12, 4, 12, 0) + 61)
    assert len(calls) == 2
    # The second write is the one that lands: the peak follows the
    # sampled reading, not the throttled-away one.
    assert svc.baseline_status("123456")["equity_peak"] == 100120.0


def test_run_sync_cycle_observes_the_synced_account(svc, adapter, monkeypatch):
    """Wiring: the polling cycle folds the synced account into the baseline."""
    fake = SimpleNamespace(
        account_info=lambda: SimpleNamespace(
            login=123456, company="FakeBroker", balance=100000.0,
            equity=100100.0, margin=0.0, margin_free=100100.0,
            leverage=100, currency="USD", server="Broker-Demo"),
    )
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    monkeypatch.setattr(adapter, "_lazy_connect_if_possible",
                        lambda: True)
    monkeypatch.setattr(adapter, "sync_positions", lambda: None)
    monkeypatch.setattr(adapter, "sync_history", lambda: None)
    monkeypatch.setattr(adapter, "_durable_sync_best_effort", lambda: None)
    adapter._initialized = True

    result = adapter.run_sync_cycle(symbols=[])
    assert result["account_syncs"] == 1
    status = svc.baseline_status("123456")
    assert status["equity_peak"] == 100100.0
    assert status["trading_days"] == 1


def test_foreign_reading_never_moves_the_baseline(svc):
    """Per-sync identity gate: a foreign session's equity reading must
    not fold into this account's durable peak/day marks."""
    adapter = MT5Adapter(login=123456, server="Broker-Demo", password="")
    adapter._baseline_observe_min_interval_s = 0.0
    foreign = AccountState(login=9990001, balance=98692.73,
                           equity=98692.73, margin=0.0,
                           server="Foreign-Server")
    adapter._observe_challenge_baseline(
        foreign, now=_epoch(2026, 12, 17, 12))
    status = svc.baseline_status("123456")
    assert status["equity_peak"] is None
    assert status["trading_days"] == 0
    assert adapter._sync_stats["identity_gate"] == "quarantined_mismatch"
    assert "MT5_IDENTITY_QUARANTINE" in adapter._last_error

    # Same login on the wrong server is a different account too.
    wrong_server = AccountState(login=123456, balance=1.0, equity=1.0,
                                margin=0.0, server="Foreign-Server")
    adapter._observe_challenge_baseline(
        wrong_server, now=_epoch(2026, 12, 17, 13))
    assert svc.baseline_status("123456")["equity_peak"] is None

    # The matching reading still observes normally.
    adapter._observe_challenge_baseline(
        _account(100100.0), now=_epoch(2026, 12, 17, 14))
    assert svc.baseline_status("123456")["equity_peak"] == 100100.0
    assert adapter._sync_stats["identity_gate"] == "ok"
