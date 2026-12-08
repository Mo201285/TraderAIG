"""Tests for chart-alerts step (c): the outcome job.

The job measures each open alert's outcome from its own stored
venue window (design §3) -- entry on first wick touch of the
entry range, a gap entry at the open flagged, SL/TP on first wick
touch after entry, TP1 moving the stop to breakeven, TP2 closing
50%, expiry at the last close before expires_at, one candle
touching both stop and target indeterminate -- then writes the
settled outcome onto the alert record. The outcome is chart-only:
it never enters the growth ledger as money or the proof-of-fire
counters, and a settled outcome is final.
"""

import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, ".")

from operations.alert_outcome import (  # noqa: E402
    ChainBarSource,
    MirrorGateway,
    OutcomeError,
    OutcomeJob,
    check_window_for_record,
    measure_outcome,
)
from operations.evaluator_chain import VenueBar  # noqa: E402
from operations.mirror import (  # noqa: E402
    ALERT_STATUSES,
    OPEN_ALERT_STATUSES,
    SETTLED_ALERT_STATUSES,
    append_alert_bars,
    apply_alert_outcome,
    build_alert_record,
    build_alert_window,
    content_hash,
    validate_alert_record,
    validate_settled_alert_record,
)

TOKEN = "test-outcome-token"
BASE = 1796700000  # 2026-12-08T03:20:00Z, a minute boundary


def _iso(epoch):
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _bars(n=300, start=None, step=60.0):
    """Evaluation bars as VenueBar objects, ending one minute before issue."""
    first = BASE - n * 60 if start is None else start
    return [
        VenueBar(time=float(first + i * step), open=0.6565, high=0.6566,
                 low=0.6564, close=0.6565, tick_volume=5.0, volume=10.0)
        for i in range(n)
    ]


def _bar_dicts(n=300, start=None, step=60.0):
    return [
        {"time": bar.time, "open": bar.open, "high": bar.high,
         "low": bar.low, "close": bar.close, "volume": bar.volume,
         "tick_volume": bar.tick_volume}
        for bar in _bars(n=n, start=start, step=step)
    ]


def _bar(time, open_, high, low, close):
    return {"time": float(time), "open": open_, "high": high, "low": low,
            "close": close, "volume": 10.0, "tick_volume": 5.0}


def _event(**overrides):
    bars = _bars()
    event = {
        "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
        "symbol": "AUDUSD",
        "direction": "long",
        "entry": 0.6565,
        "entry_range": [0.656493, 0.656547],
        "entry_bar_time": _iso(bars[-1].time),
        "expires_at": _iso(BASE + 3600),
        "stop_loss": 0.65641,
        "sl_distance": 0.00009,
        "sl_distance_usd_per_lot": 9.0,
        "risk_usd": 1000.0,
        "risk_pct_equity": 1.0,
        "take_profit_1": 0.65659,
        "take_profit_2": 0.65668,
        "lots": 5.0,
        "volume_min": 0.01,
        "volume_max": 5.0,
        "volume_step": 0.01,
        "competition_max_lots": 5.0,
        "commission_usd": 30.0,
        "net_ev_usd": 459.0,
        "reason": {
            "strategy": "audusd:ict_liquidity_sweep_reversal:v1",
            "family": "ict_liquidity_sweep_reversal",
            "decision": "cleared_with_conditions",
            "expected_value_r": 0.489, "profit_factor": 2.392,
            "trades": 37, "oos_ev_r": 1.1401,
            "walkforward": "4/4", "survival": 0.977,
            "gates_passed": 7,
            "sensitivity_ev_r": 0.0345, "sensitivity_pf": 1.0661,
        },
        "invalidation": ("a candle close beyond the stop loss 0.656410, "
                         "or expiry at " + _iso(BASE + 3600)),
        "condition": "thin margin: sensitivity EV +0.0345R",
        "key": "audusd:ict_liquidity_sweep_reversal:v1:long:%d"
               % int(bars[-1].time),
        "issued_at": _iso(BASE),
        "bar_window_ref": {
            "venue": "match-trader", "symbol": "AUDUSD",
            "timeframe": "M1", "from": _iso(bars[0].time),
            "to": _iso(bars[-1].time), "bars": len(bars),
        },
        "account": "101377873",
        "venue": "match-trader",
        "server": "Match-Trader",
        "status": "open",
    }
    event["alert_id"] = event["key"]
    event.update(overrides)
    return event


def _record(**overrides):
    """A valid stored alert record (open), via the step (b) builder."""
    return build_alert_record(_event(**overrides),
                              published_by="TAIG-Evaluator-Chain",
                              collected_at=BASE)


def _window(record=None, bars=None, **overrides):
    """The stored evaluation window for the record (300 flat bars)."""
    record = record or _record()
    bars = bars if bars is not None else _bar_dicts()
    window = build_alert_window(
        record["alert_id"], record["venue"], record["symbol"],
        record["timeframe"], bars, issued_at=BASE,
        published_by="TAIG-Evaluator-Chain", collected_at=BASE)
    window.update(overrides)
    window["content_hash"] = content_hash(window)
    return window


def _merged(record, extra_bars):
    """The stored window plus the post-issue bars, as the job reads it."""
    return _window(record)["bars"] + list(extra_bars)


# ---------------------------------------------------------------------------
# measure_outcome: the §3 rules
# ---------------------------------------------------------------------------


def test_entry_touch_then_sl_is_lost_minus_one_r():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "lost"
    assert outcome["r"] == -1.0
    assert outcome["realised_r"] == -1.0
    assert outcome["unrealised_r"] is None
    assert outcome["entry_bar"] == BASE + 60
    assert outcome["entry_price"] == 0.6565
    assert outcome["exit_bar"] == BASE + 120
    assert outcome["exit_price"] == 0.65641
    assert outcome["path"] == ["entry"]
    assert outcome["gap_entry"] is False
    assert outcome["measured_from"]["bars"] == 302


def test_short_entry_then_tp1_then_breakeven_stop_is_won_zero_r():
    record = _record(direction="short", stop_loss=0.65659,
                     take_profit_1=0.65641, take_profit_2=0.65632)
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65652, 0.65640, 0.65645),
        _bar(BASE + 180, 0.65648, 0.65651, 0.65645, 0.65648),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "won"
    assert outcome["r"] == 0.0
    assert outcome["realised_r"] == 0.0
    assert outcome["path"] == ["entry", "tp1"]
    assert outcome["exit_price"] == 0.6565  # the breakeven stop


def test_tp2_then_breakeven_stop_is_won_plus_one_r():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65655, 0.65660, 0.65652, 0.65658),
        _bar(BASE + 180, 0.65660, 0.65670, 0.65655, 0.65665),
        _bar(BASE + 240, 0.65660, 0.65662, 0.65650, 0.65658),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "won"
    assert outcome["r"] == 1.0
    assert outcome["realised_r"] == 1.0
    assert outcome["path"] == ["entry", "tp1", "tp2"]


def test_tp1_and_tp2_on_one_bar_both_fire_in_price_order():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65655, 0.65670, 0.65652, 0.65665),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "entered"
    assert outcome["path"] == ["entry", "tp1", "tp2"]
    assert outcome["r"] is None


def test_tp2_then_expiry_is_expired_open_with_realised_plus_m2m():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65655, 0.65660, 0.65652, 0.65658),
        _bar(BASE + 180, 0.65660, 0.65670, 0.65655, 0.65665),
        _bar(BASE + 240, 0.65660, 0.65665, 0.65655, 0.65660),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 3600)
    assert outcome["status"] == "expired_open"
    assert outcome["realised_r"] == 1.0
    assert outcome["unrealised_r"] == 0.5556  # half at +1.1111R
    assert outcome["r"] == 1.5556
    assert outcome["exit_bar"] == BASE + 240


def test_entered_then_expiry_is_expired_open_with_signed_m2m():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65655, 0.65658, 0.65655, 0.65657),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 3600)
    assert outcome["status"] == "expired_open"
    assert outcome["realised_r"] == 0.0
    assert outcome["unrealised_r"] == 0.7778
    assert outcome["r"] == 0.7778
    # A close below entry marks negative, still expired_open.
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65648, 0.65650, 0.65644, 0.65645),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 3600)
    assert outcome["status"] == "expired_open"
    assert outcome["r"] == -0.5556


def test_never_entered_expires_untouched_with_no_r():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.65640, 0.65648, 0.65638, 0.65642),
        _bar(BASE + 120, 0.65642, 0.65647, 0.65639, 0.65644),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 3600)
    assert outcome["status"] == "expired_untouched"
    assert outcome["r"] is None
    assert outcome["entry_bar"] is None
    assert outcome["entry_price"] is None


def test_gap_entry_fills_at_the_open_and_is_flagged():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.65660, 0.65662, 0.65658, 0.65660),
        _bar(BASE + 120, 0.65658, 0.65658, 0.65650, 0.65655),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "entered"
    assert outcome["entry_bar"] == BASE + 60
    assert outcome["entry_price"] == 0.65660
    assert outcome["gap_entry"] is True
    assert outcome["path"] == ["entry", "gap_entry"]


def test_one_bar_touching_both_sl_and_tp_is_indeterminate():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65660, 0.65640, 0.65655),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "indeterminate"
    assert outcome["r"] is None
    assert outcome["entry_bar"] == BASE + 60
    assert outcome["exit_bar"] == BASE + 120
    assert outcome["exit_price"] is None


def test_one_bar_touching_tp2_and_breakeven_stop_is_indeterminate():
    # TP1 fires on its own bar; the NEXT bar touches TP2 and the
    # (live) breakeven stop together -- the order inside that
    # candle is unknowable, so the outcome is indeterminate.
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65655, 0.65660, 0.65652, 0.65658),
        _bar(BASE + 180, 0.65660, 0.65670, 0.65649, 0.65660),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "indeterminate"
    assert outcome["r"] is None
    assert outcome["path"] == ["entry", "tp1"]


def test_no_tp_exits_by_sl_or_expiry_m2m():
    # §3.7 is a future-only shape: intake still requires numeric
    # TPs, so the record here is hand-built from a valid one.
    record = _record()
    record["take_profit_1"] = None
    record["take_profit_2"] = None
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "lost"
    assert outcome["r"] == -1.0
    assert outcome["no_tp"] is True
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65655, 0.65658, 0.65655, 0.65657),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 3600)
    assert outcome["status"] == "expired_open"
    assert outcome["r"] == 0.7778
    assert outcome["no_tp"] is True


def test_bar_opened_at_expiry_never_counts():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65655, 0.65658, 0.65655, 0.65657),
        # Opened exactly at expiry: its SL touch must not fire.
        _bar(BASE + 3600, 0.65657, 0.65658, 0.65640, 0.65645),
        # A bar after expiry must not move the mark either.
        _bar(BASE + 3660, 0.65645, 0.65650, 0.65630, 0.65635),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 3600)
    assert outcome["status"] == "expired_open"
    assert outcome["r"] == 0.7778  # marked at the BASE+120 close
    assert outcome["exit_bar"] == BASE + 120


def test_bar_opened_at_issue_never_counts():
    record = _record()
    bars = _merged(record, [
        _bar(BASE, 0.6565, 0.65655, 0.65649, 0.6565),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "open"
    assert outcome["entry_bar"] is None


def test_pre_issue_bars_never_enter():
    record = _record()
    outcome = measure_outcome(record, _bar_dicts(), now=BASE + 300)
    assert outcome["status"] == "open"
    assert outcome["r"] is None
    assert outcome["note"] == "no entry yet"


def test_entry_bar_is_never_checked_for_sl_or_tp():
    record = _record()
    bars = _merged(record, [
        # Touches the range AND the stop AND TP1: entry only.
        _bar(BASE + 60, 0.6565, 0.65660, 0.65640, 0.65650),
        _bar(BASE + 120, 0.65652, 0.65658, 0.65650, 0.65655),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "entered"
    assert outcome["entry_bar"] == BASE + 60
    assert outcome["path"] == ["entry"]


def test_measure_outcome_refuses_a_corrupt_record():
    record = _record()
    record["direction"] = "sideways"
    with pytest.raises(OutcomeError, match="record_invalid"):
        measure_outcome(record, _bar_dicts(), now=BASE + 300)
    record = _record()
    record["sl_distance"] = 0.0
    with pytest.raises(OutcomeError, match="record_invalid"):
        measure_outcome(record, _bar_dicts(), now=BASE + 300)
    record = _record()
    record["take_profit_1"] = None
    with pytest.raises(OutcomeError, match="record_invalid"):
        measure_outcome(record, _bar_dicts(), now=BASE + 300)


def test_measure_outcome_refuses_an_empty_or_unsorted_window():
    record = _record()
    with pytest.raises(OutcomeError, match="window_mismatch"):
        measure_outcome(record, [], now=BASE + 300)
    bars = _merged(record, [_bar(BASE + 120, 0.6565, 0.65655, 0.65649, 0.6565)])
    bars = bars[::-1]
    with pytest.raises(OutcomeError, match="window_mismatch"):
        measure_outcome(record, bars, now=BASE + 300)

# ---------------------------------------------------------------------------
# apply_alert_outcome / validate_settled_alert_record
# ---------------------------------------------------------------------------


def _outcome_of(record, bars, now=BASE + 300):
    return measure_outcome(record, bars, now=now)


def test_status_groups_cover_the_seven_statuses():
    assert set(ALERT_STATUSES) == set(OPEN_ALERT_STATUSES) | set(
        SETTLED_ALERT_STATUSES)
    assert not set(OPEN_ALERT_STATUSES) & set(SETTLED_ALERT_STATUSES)
    assert OPEN_ALERT_STATUSES == ("open", "entered")


def test_apply_open_to_entered_then_to_won():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.65655, 0.65658, 0.65650, 0.65655),
    ])
    entered = apply_alert_outcome(
        record, _outcome_of(record, bars, now=BASE + 300),
        decided_at=BASE + 300)
    assert entered["status"] == "entered"
    assert entered["outcome"]["status"] == "entered"
    assert entered["outcome"]["r"] is None
    assert validate_alert_record(entered) is None
    assert validate_settled_alert_record(
        entered, stored_status="open", stored=record) is None
    assert entered["outcome"]["decided_at"] == _iso(BASE + 300)
    # The settled record is a new payload, never a mutation.
    assert record["status"] == "open"
    assert "outcome" not in record
    bars = bars + [_bar(BASE + 180, 0.65655, 0.65658, 0.65640, 0.65648)]
    won = apply_alert_outcome(
        entered, _outcome_of(record, bars, now=BASE + 300),
        decided_at=BASE + 300)
    assert won["status"] == "lost"
    assert won["outcome"]["r"] == -1.0


def test_apply_open_directly_to_a_settled_status():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    settled = apply_alert_outcome(
        record, _outcome_of(record, bars), decided_at=BASE + 300)
    assert settled["status"] == "lost"
    assert settled["outcome"]["measured_from"]["venue"] == "match-trader"
    assert settled["outcome"]["measured_from"]["bars"] == 302


def test_a_settled_outcome_is_final():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    settled = apply_alert_outcome(
        record, _outcome_of(record, bars), decided_at=BASE + 300)
    with pytest.raises(ValueError, match="already settled"):
        apply_alert_outcome(
            settled, _outcome_of(record, bars), decided_at=BASE + 400)
    assert validate_settled_alert_record(
        settled, stored_status="lost", stored=record) is not None


def test_apply_refuses_a_non_forward_transition():
    record = _record()
    outcome = _outcome_of(record, _bar_dicts(), now=BASE + 300)
    assert outcome["status"] == "open"
    with pytest.raises(ValueError, match="cannot move from open to open"):
        apply_alert_outcome(record, outcome, decided_at=BASE + 300)
    entered = apply_alert_outcome(
        record,
        _outcome_of(record, _merged(record, [
            _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565)]),
            now=BASE + 300),
        decided_at=BASE + 300)
    assert entered["status"] == "entered"
    with pytest.raises(ValueError, match="cannot move from entered"):
        apply_alert_outcome(entered, outcome, decided_at=BASE + 300)


def test_apply_refuses_a_bad_outcome_block():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    outcome = _outcome_of(record, bars)
    outcome["r"] = None  # a closed alert must carry its R
    with pytest.raises(ValueError, match="outcome r is required"):
        apply_alert_outcome(record, outcome, decided_at=BASE + 300)


def test_validate_settled_refuses_a_tampered_identity():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    settled = apply_alert_outcome(
        record, _outcome_of(record, bars), decided_at=BASE + 300)
    tampered = dict(settled)
    tampered["entry"] = 0.6566
    tampered["content_hash"] = content_hash(tampered)
    error = validate_settled_alert_record(
        tampered, stored_status="open", stored=record)
    assert error is not None and "entry" in error


def test_appended_bars_keep_the_window_measurable():
    record = _record()
    window = _window(record)
    extra = [_bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565)]
    merged = append_alert_bars(window, extra)
    assert len(merged["bars"]) == 301
    assert check_window_for_record(record, merged) is None


# ---------------------------------------------------------------------------
# check_window_for_record
# ---------------------------------------------------------------------------


def test_check_window_accepts_the_records_own_window():
    record = _record()
    assert check_window_for_record(record, _window(record)) is None


def test_check_window_refuses_a_mismatch():
    record = _record()
    assert "venue" in check_window_for_record(
        record, _window(record, venue="mt5"))
    assert "symbol" in check_window_for_record(
        record, _window(record, symbol="EURUSD"))
    assert "timeframe" in check_window_for_record(
        record, _window(record, timeframe="M15"))
    assert "alert_id" in check_window_for_record(
        record, _window(record, alert_id="other-id"))
    assert "truncated" in check_window_for_record(
        record, _window(record, bars=_bar_dicts(n=299)))


def test_check_window_refuses_a_window_starting_elsewhere():
    record = _record()
    shifted = _bar_dicts(start=BASE - 299 * 60)
    assert "start" in check_window_for_record(
        record, _window(record, bars=shifted))


# ---------------------------------------------------------------------------
# OutcomeJob with fakes
# ---------------------------------------------------------------------------


class _FakeMirror:
    def __init__(self, records, windows, append_error=None):
        self.records = list(records)
        self.windows = dict(windows)
        self.append_error = append_error
        self.appended = []
        self.settled = []

    def list_open_alerts(self):
        return [dict(record) for record in self.records]

    def get_window(self, alert_id):
        return self.windows.get(alert_id)

    def append_window(self, alert_id, bars):
        if self.append_error is not None:
            raise OutcomeError(self.append_error)
        self.appended.append((alert_id, list(bars)))
        return True

    def apply_outcome(self, alert_id, settled_record):
        self.settled.append((alert_id, settled_record))
        return {"ok": True}


class _FakeBars:
    def __init__(self, bars_by_key, fail_key=None):
        self.bars_by_key = dict(bars_by_key)
        self.fail_key = fail_key
        self.calls = []

    def fetch_bars(self, venue, symbol, timeframe, *, after, now):
        key = (venue, symbol, timeframe)
        self.calls.append(key)
        if key == self.fail_key:
            raise OutcomeError("bars_unavailable: terminal down")
        return [bar for bar in self.bars_by_key.get(key, [])
                if float(bar["time"]) > float(after)]


def _job_setup(extra_bars, now=BASE + 300, record=None):
    record = record or _record()
    window = _window(record)
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    bars = _FakeBars({("match-trader", "AUDUSD", "M1"): list(extra_bars)})
    return OutcomeJob(mirror, bars), mirror, bars


def test_job_settles_a_losing_alert():
    job, mirror, _bars_source = _job_setup([
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    summary = job.run_once(now=BASE + 300)
    assert summary == {"checked": 1, "settled": 1, "entered": 0,
                       "unchanged": 0, "skipped": []}
    assert len(mirror.appended) == 1
    assert len(mirror.settled) == 1
    alert_id, settled = mirror.settled[0]
    assert settled["status"] == "lost"
    assert settled["outcome"]["r"] == -1.0
    assert job.results[0]["action"] == "settled"


def test_job_moves_an_entered_alert_and_writes_it_once():
    job, mirror, _bars_source = _job_setup([
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
    ])
    summary = job.run_once(now=BASE + 300)
    assert summary["entered"] == 1
    assert summary["settled"] == 0
    assert mirror.settled[0][1]["status"] == "entered"


def test_job_leaves_a_still_open_alert_untouched():
    job, mirror, _bars_source = _job_setup([
        _bar(BASE + 60, 0.65640, 0.65648, 0.65638, 0.65642),
    ])
    summary = job.run_once(now=BASE + 300)
    assert summary["unchanged"] == 1
    assert mirror.settled == []
    # The post-issue bar is still appended to the window; only the
    # record is left alone.
    assert len(mirror.appended) == 1


def test_job_skips_an_alert_with_no_stored_window():
    record = _record()
    mirror = _FakeMirror([record], {})
    bars = _FakeBars({})
    job = OutcomeJob(mirror, bars)
    summary = job.run_once(now=BASE + 300)
    assert summary["checked"] == 1
    assert summary["skipped"][0]["reason"].startswith("window_missing")
    assert mirror.settled == []


def test_job_skips_a_mismatched_window():
    record = _record()
    window = _window(record, symbol="EURUSD")
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    job = OutcomeJob(mirror, _FakeBars({}))
    summary = job.run_once(now=BASE + 300)
    assert "window_mismatch" in summary["skipped"][0]["reason"]


def test_job_pauses_on_a_stale_feed_but_settles_past_expiry():
    record = _record()
    window = _window(record)
    # The last stored bar is the evaluation end, BASE-60: stale by
    # more than 2x M1 while the alert is still live.
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    job = OutcomeJob(mirror, _FakeBars({}))
    summary = job.run_once(now=BASE + 300)
    assert "window_stale" in summary["skipped"][0]["reason"]
    # Past expiry the bars up to expiry are complete: settlement
    # does not wait for the feed.
    summary = job.run_once(now=BASE + 3600)
    assert summary["settled"] == 1
    assert mirror.settled[0][1]["status"] == "expired_untouched"


def test_job_skips_when_the_append_fails():
    job, mirror, _bars_source = _job_setup(
        [_bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565)])
    mirror.append_error = "append_failed: mirror down"
    summary = job.run_once(now=BASE + 300)
    assert "append_failed" in summary["skipped"][0]["reason"]
    assert mirror.settled == []


def test_job_skips_when_the_window_is_full():
    record = _record()
    # 300 evaluation bars (matching the ref) + 700 appended bars:
    # the window is full, so one more append is refused.
    full = _bar_dicts(n=300) + [
        _bar(BASE + i * 60, 0.6565, 0.6566, 0.6564, 0.6565)
        for i in range(700)]
    window = _window(record, bars=full)
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    bars = _FakeBars({("match-trader", "AUDUSD", "M1"): [
        _bar(BASE + 700 * 60, 0.6565, 0.65655, 0.65649, 0.6565)]})
    job = OutcomeJob(mirror, bars)
    summary = job.run_once(now=BASE + 300)
    assert "window_full" in summary["skipped"][0]["reason"]
    assert mirror.settled == []


def test_job_fetches_bars_once_per_venue_symbol_timeframe():
    first = _record()
    second = _record()
    second["alert_id"] = "audusd:ict_liquidity_sweep_reversal:v1:long:2"
    second["bar_window_ref"] = dict(first["bar_window_ref"])
    windows = {first["alert_id"]: _window(first),
               second["alert_id"]: _window(second)}
    mirror = _FakeMirror([first, second], windows)
    bars = _FakeBars({("match-trader", "AUDUSD", "M1"): [
        _bar(BASE + 60, 0.65640, 0.65648, 0.65638, 0.65642)]})
    job = OutcomeJob(mirror, bars)
    summary = job.run_once(now=BASE + 300)
    assert summary["checked"] == 2
    assert len(bars.calls) == 1
    assert bars.calls[0] == ("match-trader", "AUDUSD", "M1")


def test_job_skips_when_the_bar_source_refuses():
    record = _record()
    window = _window(record)
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    bars = _FakeBars({}, fail_key=("match-trader", "AUDUSD", "M1"))
    job = OutcomeJob(mirror, bars)
    summary = job.run_once(now=BASE + 300)
    assert "bars_unavailable" in summary["skipped"][0]["reason"]


# ---------------------------------------------------------------------------
# MirrorGateway with a fake client
# ---------------------------------------------------------------------------


class _FakeClient:
    def __init__(self, alerts=None, window=None, append_status=200):
        self.alerts = alerts or {"alerts": []}
        self.window = window
        self.append_status = append_status
        self.pushed = []

    def fetch_alerts(self, *, statuses=None):
        return self.alerts

    def fetch_alert_window(self, alert_id):
        if self.window is None:
            return {"state": "missing", "payload": None}
        return {"state": "open", "payload": self.window}

    def append_alert_window(self, alert_id, bars):
        if self.append_status == 404:
            from operations.live_state import LiveStateError
            raise LiveStateError("POST /mirror/alert-window/append "
                                 "refused with HTTP 404")
        return {"ok": True}

    def push_alert_outcome(self, payload):
        self.pushed.append(payload)
        return {"ok": True}


def test_gateway_lists_open_alerts_and_reads_windows():
    record = _record()
    client = _FakeClient(
        alerts={"alerts": [{"payload": record}]},
        window=_window(record))
    gateway = MirrorGateway(client)
    assert gateway.list_open_alerts() == [record]
    assert gateway.get_window(record["alert_id"])["alert_id"] == (
        record["alert_id"])
    assert gateway.append_window(record["alert_id"], []) is True
    assert gateway.apply_outcome(record["alert_id"], record) == {"ok": True}


def test_gateway_returns_none_for_a_missing_window():
    gateway = MirrorGateway(_FakeClient())
    assert gateway.get_window("no-such-alert") is None


def test_gateway_maps_a_404_append_to_none():
    gateway = MirrorGateway(_FakeClient(append_status=404))
    assert gateway.append_window("x", []) is None


def test_gateway_refuses_an_unusable_alerts_response():
    gateway = MirrorGateway(_FakeClient(alerts={"alerts": "not-a-list"}))
    with pytest.raises(OutcomeError, match="mirror_unavailable"):
        gateway.list_open_alerts()


# ---------------------------------------------------------------------------
# ChainBarSource with a fake adapter
# ---------------------------------------------------------------------------


class _FakeAdapter:
    def __init__(self, bars):
        self.bars = list(bars)
        self.connected = []

    def connect(self, account):
        self.connected.append(account)
        return {"login": account.get("login")}

    def fetch_bars(self, symbol, limit=300, now_s=None):
        return list(self.bars), 0.0


def test_chain_bar_source_returns_only_bars_after_the_window():
    adapter = _FakeAdapter(_bar_dicts(n=5, start=BASE - 300) + [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565)])
    source = ChainBarSource(
        {"match-trader": (adapter, {"login": "101377873"})})
    bars = source.fetch_bars("match-trader", "AUDUSD", "M1", after=BASE - 60, now=BASE + 300)
    assert [bar["time"] for bar in bars] == [BASE + 60]
    assert adapter.connected == [{"login": "101377873"}]


def test_chain_bar_source_refuses_an_unwired_venue():
    source = ChainBarSource({})
    with pytest.raises(OutcomeError, match="bar_source_unavailable"):
        source.fetch_bars("match-trader", "AUDUSD", "M1", after=0.0, now=BASE + 300)


def test_chain_bar_source_refuses_a_non_m1_timeframe():
    source = ChainBarSource(
        {"match-trader": (_FakeAdapter([]), {})})
    with pytest.raises(OutcomeError, match="unsupported timeframe"):
        source.fetch_bars("match-trader", "AUDUSD", "H1", after=0.0, now=BASE + 300)


# ---------------------------------------------------------------------------
# API: POST /mirror/alert/outcome
# ---------------------------------------------------------------------------


@pytest.fixture()
def api_client():
    from fastapi.testclient import TestClient
    from operations.api import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _bridge_token(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def _clear_mirror_tables():
    """Mirror rows are per-test: a stored alert must never leak into
    the next test's 404/409 assertion."""
    from sqlalchemy import delete

    from persistence.db import make_live_session
    from persistence.models import MirrorAlertDB, MirrorAlertWindowDB

    session = make_live_session()
    try:
        for model in (MirrorAlertDB, MirrorAlertWindowDB):
            session.execute(delete(model))
        session.commit()
    finally:
        session.close()
    yield
    session = make_live_session()
    try:
        for model in (MirrorAlertDB, MirrorAlertWindowDB):
            session.execute(delete(model))
        session.commit()
    finally:
        session.close()


@pytest.fixture()
def _persistence(monkeypatch):
    monkeypatch.setenv("TRADERAIG_PERSIST", "1")


def _auth_headers(token=TOKEN):
    return {"Authorization": "Bearer %s" % token}


def _post_alert(api_client, record):
    return api_client.post(
        "/mirror/alert",
        json={"payload": record, "received_at": BASE, "source": "device"},
        headers=_auth_headers())


def _post_outcome(api_client, settled):
    return api_client.post(
        "/mirror/alert/outcome",
        json={"payload": settled, "received_at": BASE, "source": "device"},
        headers=_auth_headers())


def test_api_outcome_settles_then_re_settle_is_409(
        api_client, _persistence):
    record = _record()
    assert _post_alert(api_client, record).status_code == 200
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    settled = apply_alert_outcome(
        record, measure_outcome(record, bars, now=BASE + 300),
        decided_at=BASE + 300)
    response = _post_outcome(api_client, settled)
    assert response.status_code == 200
    stored = api_client.get(
        "/mirror/alert", params={"alert_id": record["alert_id"]},
        headers=_auth_headers()).json()
    assert stored["payload"]["status"] == "lost"
    assert stored["payload"]["outcome"]["r"] == -1.0
    assert _post_outcome(api_client, settled).status_code == 409


def test_api_outcome_unknown_alert_is_404(api_client, _persistence):
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    settled = apply_alert_outcome(
        record, measure_outcome(record, bars, now=BASE + 300),
        decided_at=BASE + 300)
    assert _post_outcome(api_client, settled).status_code == 404


def test_api_outcome_tampered_identity_is_400(api_client, _persistence):
    record = _record()
    assert _post_alert(api_client, record).status_code == 200
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    settled = apply_alert_outcome(
        record, measure_outcome(record, bars, now=BASE + 300),
        decided_at=BASE + 300)
    settled["entry"] = 0.6566
    settled["content_hash"] = content_hash(settled)
    assert _post_outcome(api_client, settled).status_code == 400


def test_api_outcome_needs_device_auth(api_client, _persistence):
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    settled = apply_alert_outcome(
        record, measure_outcome(record, bars, now=BASE + 300),
        decided_at=BASE + 300)
    response = api_client.post(
        "/mirror/alert/outcome",
        json={"payload": settled, "received_at": BASE, "source": "device"})
    assert response.status_code == 401
