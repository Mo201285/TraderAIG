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

Recommendations step 4 generalises the job to every venue in the
register (mt5 / fundednext-mt5 / match-trader / cex): a CEX
record enters through the same intake and is measured from OKX
bars, a December-shaped record settles whatever its runner, and
a revoked record is never measured. A gap fill already beyond a
target counts that target as hit at entry (step 4 decision).
"""

import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from types import SimpleNamespace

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
    MEASURED_ALERT_STATUSES,
    OPEN_ALERT_STATUSES,
    SETTLED_ALERT_STATUSES,
    append_alert_bars,
    apply_alert_outcome,
    apply_alert_revocation,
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
    # Step 4: the fill sits below TP1 (0.65659), so no target is
    # hit at entry -- the gap is only flagged, as in step (c).
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.65658, 0.65658, 0.65656, 0.65658),
        _bar(BASE + 120, 0.65658, 0.65658, 0.65650, 0.65655),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "entered"
    assert outcome["entry_bar"] == BASE + 60
    assert outcome["entry_price"] == 0.65658
    assert outcome["gap_entry"] is True
    assert outcome["path"] == ["entry", "gap_entry"]


def test_gap_entry_beyond_tp1_hits_tp1_at_entry():
    # Step 4 (step (c) §8.6, decided): a gap fill already beyond
    # TP1 counts TP1 as hit at entry -- the stop moves to
    # breakeven from the next bar, and that bar touching the
    # breakeven stop closes at 0R, a win.
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.65660, 0.65662, 0.65658, 0.65660),
        _bar(BASE + 120, 0.65658, 0.65658, 0.65650, 0.65655),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "won"
    assert outcome["r"] == 0.0
    assert outcome["realised_r"] == 0.0
    assert outcome["entry_price"] == 0.65660
    assert outcome["gap_entry"] is True
    assert outcome["path"] == ["entry", "gap_entry", "tp1"]
    assert outcome["exit_bar"] == BASE + 120
    assert outcome["exit_price"] == 0.65660  # the breakeven stop


def test_gap_entry_beyond_tp2_hits_both_targets_at_entry():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.65670, 0.65672, 0.65669, 0.65670),
        _bar(BASE + 120, 0.65665, 0.65666, 0.65662, 0.65665),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "won"
    assert outcome["r"] == 1.0
    assert outcome["realised_r"] == 1.0
    assert outcome["path"] == ["entry", "gap_entry", "tp1", "tp2"]
    assert outcome["exit_price"] == 0.65670  # breakeven on the remainder
    # And when the remainder never touches the breakeven stop, the
    # alert expires open: +1.00R realised, the remainder marked.
    bars = _merged(record, [
        _bar(BASE + 60, 0.65670, 0.65672, 0.65669, 0.65670),
        _bar(BASE + 120, 0.65672, 0.65673, 0.65671, 0.65672),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 3600)
    assert outcome["status"] == "expired_open"
    assert outcome["realised_r"] == 1.0
    assert outcome["unrealised_r"] == 0.1111
    assert outcome["r"] == 1.1111


def test_gap_entry_beyond_tp1_short_hits_tp1_at_entry():
    record = _record(direction="short", stop_loss=0.65659,
                     take_profit_1=0.65641, take_profit_2=0.65632)
    bars = _merged(record, [
        _bar(BASE + 60, 0.65640, 0.65642, 0.65638, 0.65640),
        _bar(BASE + 120, 0.65642, 0.65645, 0.65642, 0.65644),
    ])
    outcome = measure_outcome(record, bars, now=BASE + 300)
    assert outcome["status"] == "won"
    assert outcome["r"] == 0.0
    assert outcome["entry_price"] == 0.65640
    assert outcome["gap_entry"] is True
    assert outcome["path"] == ["entry", "gap_entry", "tp1"]
    assert outcome["exit_price"] == 0.65640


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
    #: Timeframes this fake can fetch, like the real adapters.
    SUPPORTED_TIMEFRAMES = ("M1", "M15")

    def __init__(self, bars, supported=None):
        self.bars = list(bars)
        self.connected = []
        self.timeframes = []
        if supported is not None:
            self.SUPPORTED_TIMEFRAMES = tuple(supported)

    def connect(self, account):
        self.connected.append(account)
        return {"login": account.get("login")}

    def fetch_bars(self, symbol, limit=300, now_s=None,
                   timeframe="M1"):
        self.timeframes.append(timeframe)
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


def test_chain_bar_source_refuses_an_unsupported_timeframe():
    source = ChainBarSource(
        {"match-trader": (_FakeAdapter([]), {})})
    with pytest.raises(OutcomeError, match="unsupported timeframe"):
        source.fetch_bars("match-trader", "AUDUSD", "H1", after=0.0, now=BASE + 300)


def test_chain_bar_source_serves_m15_bars_for_mt5():
    adapter = _FakeAdapter(_bar_dicts(n=5, start=BASE - 300) + [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565)])
    source = ChainBarSource(
        {"mt5": (adapter, {"login": "1556265"})})
    bars = source.fetch_bars("mt5", "AUDUSD", "M15", after=BASE - 60,
                             now=BASE + 300)
    assert [bar["time"] for bar in bars] == [BASE + 60]
    assert adapter.timeframes == ["M15"]
    assert adapter.connected == [{"login": "1556265"}]


def test_chain_bar_source_refuses_m15_for_an_m1_only_adapter():
    adapter = _FakeAdapter([], supported=("M1",))
    source = ChainBarSource(
        {"cex": (adapter, {"login": "okx-demo"})})
    with pytest.raises(OutcomeError, match="unsupported timeframe"):
        source.fetch_bars("cex", "BTCUSDT", "M15", after=0.0,
                          now=BASE + 300)
    assert adapter.timeframes == []



class _FakeMt5:
    """Minimal MetaTrader5 stand-in with M1/M15 bars, ending at
    the forming bar. Bars are UTC-stamped (offset 0)."""

    TIMEFRAME_M1 = 1
    TIMEFRAME_M15 = 15

    def __init__(self, now, login="1556265",
                 server="FTTrading-Server"):
        self.now = float(now)
        self._login = login
        self._server = server
        self.copy_calls = []
        self.init_paths = []

    def initialize(self, path=None):
        self.init_paths.append(path)
        return True

    def last_error(self):
        return (1, "Success")

    def account_info(self):
        return SimpleNamespace(login=self._login, server=self._server,
                               balance=100000.0, equity=100000.0)

    def symbol_info(self, symbol):
        return SimpleNamespace(name=symbol)

    def symbol_select(self, symbol, enable):
        return True

    def copy_rates_from_pos(self, symbol, timeframe, pos, count):
        self.copy_calls.append((symbol, timeframe, pos, count))
        step = 60 if timeframe == self.TIMEFRAME_M1 else 900
        last_open = (int(self.now) // step) * step
        rows = []
        for i in range(count):
            ts = last_open - (count - 1 - i) * step
            rows.append({"time": ts, "open": 46800.0,
                         "high": 46805.0, "low": 46795.0,
                         "close": 46800.0, "tick_volume": 5,
                         "real_volume": 0})
        return rows


def _mt5_account():
    return {"login": "1556265", "server": "FTTrading-Server",
            "terminal_path": "C:\\terminal64.exe"}


def test_real_mt5_adapter_fetches_m15_bars_and_drops_the_forming_bar():
    from operations.evaluator_chain import Mt5VenueAdapter

    mt5 = _FakeMt5(now=BASE + 2700)
    adapter = Mt5VenueAdapter(mt5=mt5)
    adapter.connect(_mt5_account())
    bars, offset = adapter.fetch_bars("BTCUSD", limit=40,
                                      now_s=BASE + 2700,
                                      timeframe="M15")
    assert mt5.copy_calls == [("BTCUSD", 15, 0, 40)]
    assert offset == 0
    # The forming M15 bar (opened BASE+2400) is dropped; the 39
    # completed bars are 900s apart, ending at BASE+1500.
    assert [bar.time for bar in bars] == [
        BASE - 32700 + i * 900 for i in range(39)]


def test_real_mt5_adapter_still_fetches_m1_bars():
    from operations.evaluator_chain import Mt5VenueAdapter

    # M1 is the default: no timeframe argument, same call the
    # evaluator chain has always made. (A separate fake at the
    # matching now: the fake terminal generates bars ending at
    # its construction-time now.)
    mt5 = _FakeMt5(now=BASE + 300)
    adapter = Mt5VenueAdapter(mt5=mt5)
    adapter.connect(_mt5_account())
    bars_m1, offset = adapter.fetch_bars(
        "BTCUSD", limit=40, now_s=BASE + 300)
    assert mt5.copy_calls == [("BTCUSD", 1, 0, 40)]
    assert offset == 0
    assert [bar.time for bar in bars_m1] == [
        BASE - 2040 + i * 60 for i in range(39)]


def test_real_mt5_adapter_refuses_an_unsupported_timeframe():
    from operations.evaluator_chain import ChainError, Mt5VenueAdapter

    adapter = Mt5VenueAdapter(mt5=_FakeMt5(now=BASE + 300))
    with pytest.raises(ChainError, match="unsupported timeframe"):
        adapter.fetch_bars("BTCUSD", timeframe="H1")


# ---------------------------------------------------------------------------
# Step 4: every venue in the register (CEX, December, revoked)
# ---------------------------------------------------------------------------


def _cex_record(**overrides):
    """A valid stored CEX alert record (open), via the step (b) builder."""
    bars = _bars()
    event = _event(
        strategy_id="btcusdt:ob_mitigation:v3",
        symbol="BTCUSDT",
        direction="long",
        entry=50000.0,
        entry_range=[49990.0, 50010.0],
        stop_loss=49800.0,
        sl_distance=200.0,
        take_profit_1=50200.0,
        take_profit_2=50400.0,
        lots=0.01,
        risk_usd=2.0,
        account="okx-demo",
        venue="cex",
        server=None,
        bar_window_ref={
            "venue": "cex", "symbol": "BTCUSDT",
            "timeframe": "M1", "from": _iso(bars[0].time),
            "to": _iso(bars[-1].time), "bars": len(bars),
        },
    )
    event.update(overrides)
    return build_alert_record(event, published_by="TAIG-CEX-Evaluator",
                              collected_at=BASE)


def test_outcome_job_cadence_is_five_minutes():
    from operations.alert_outcome import OUTCOME_JOB_CADENCE_SECONDS

    assert OUTCOME_JOB_CADENCE_SECONDS == 300


def test_cex_record_enters_the_register_and_settles_from_okx_bars():
    # Step 4: the cex venue joins MIRROR_VENUES, so a CEX alert
    # enters through the same intake as an MT5 one, and the job
    # settles it from its own venue's bars.
    record = _cex_record()
    assert record["venue"] == "cex"
    window = _window(record)
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    bars = _FakeBars({("cex", "BTCUSDT", "M1"): [
        _bar(BASE + 60, 50000.0, 50005.0, 49995.0, 50000.0),
        _bar(BASE + 120, 49990.0, 49995.0, 49790.0, 49850.0),
    ]})
    job = OutcomeJob(mirror, bars)
    summary = job.run_once(now=BASE + 300)
    assert summary == {"checked": 1, "settled": 1, "entered": 0,
                       "unchanged": 0, "skipped": []}
    assert bars.calls == [("cex", "BTCUSDT", "M1")]
    settled = mirror.settled[0][1]
    assert settled["status"] == "lost"
    assert settled["outcome"]["r"] == -1.0
    assert settled["outcome"]["measured_from"]["venue"] == "cex"
    assert settled["outcome"]["measured_from"]["symbol"] == "BTCUSDT"


def test_chain_bar_source_serves_the_cex_venue():
    adapter = _FakeAdapter(_bar_dicts(n=5, start=BASE - 300) + [
        _bar(BASE + 60, 50000.0, 50005.0, 49995.0, 50000.0)])
    source = ChainBarSource(
        {"cex": (adapter, {"login": "okx-demo"})})
    bars = source.fetch_bars("cex", "BTCUSDT", "M1", after=BASE - 60,
                             now=BASE + 300)
    assert [bar["time"] for bar in bars] == [BASE + 60]
    assert adapter.connected == [{"login": "okx-demo"}]


class _FakeOkxVenue:
    """Public OKX history candles, as the real CEX adapter reads them."""

    def __init__(self, rows):
        self.rows = list(rows)

    def fetch_history_candles(self, inst, timeframe="M1", count=300):
        assert inst == "BTC-USDT"
        assert timeframe == "M1"
        return list(self.rows[-int(count):])


class _OkxRow:
    def __init__(self, time, open_, high, low, close):
        self.time = float(time)
        self.open = open_
        self.high = high
        self.low = low
        self.close = close
        self.tick_volume = 5.0
        self.volume = 10.0


def _okx_rows(now):
    """300 completed M1 OKX candles ending one minute before `now`.

    Flat rows sit far below the CEX test record's entry range, so
    they neither touch it nor gap over it; only the rows at BASE+60
    (entry touch) and BASE+120 (stop touch) move the measurement.
    """
    rows = []
    for i in range(300):
        moment = now - (300 - i) * 60
        rows.append(_OkxRow(moment, 49000.0, 49005.0, 48995.0, 49000.0))
    rows[-4] = _OkxRow(BASE + 60, 50000.0, 50005.0, 49995.0, 50000.0)
    rows[-3] = _OkxRow(BASE + 120, 49990.0, 49995.0, 49790.0, 49850.0)
    return rows


def test_real_cex_adapter_measures_a_cex_alert_from_okx_bars():
    # Step 4: the real CEX adapter (not a fake) behind
    # ChainBarSource -- the job settles a cex alert from OKX
    # public candles, the same contract the MT5 adapter meets.
    from operations.evaluator_chain import CexVenueAdapter

    record = _cex_record()
    window = _window(record)
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    adapter = CexVenueAdapter(venue=_FakeOkxVenue(_okx_rows(BASE + 300)))
    source = ChainBarSource(
        {"cex": (adapter, {"login": "okx-demo"})})
    job = OutcomeJob(mirror, source)
    summary = job.run_once(now=BASE + 300)
    assert summary == {"checked": 1, "settled": 1, "entered": 0,
                       "unchanged": 0, "skipped": []}
    settled = mirror.settled[0][1]
    assert settled["status"] == "lost"
    assert settled["outcome"]["r"] == -1.0


def test_december_shaped_record_settles_whatever_its_runner():
    # Step 4: the job measures any open record in the register,
    # whatever issued it -- a December automated recommendation
    # (runner evaluator-chain:december) settles like any other
    # once it lands in the register.
    bars = _bars()
    record = _record(
        strategy_id="btcusd:v1", symbol="BTCUSD", direction="short",
        entry=50216.1, entry_range=[50210.0, 50222.0],
        stop_loss=50332.2, sl_distance=116.1,
        take_profit_1=50100.0, take_profit_2=49983.9,
        lots=0.06, risk_usd=1000.0, account="1556265",
        venue="mt5", server="FTTrading-Server",
        source="evaluator-chain:december",
        bar_window_ref={
            "venue": "mt5", "symbol": "BTCUSD",
            "timeframe": "M1", "from": _iso(bars[0].time),
            "to": _iso(bars[-1].time), "bars": len(bars),
        },
    )
    assert record["runner"] == "evaluator-chain:december"
    window = _window(record)
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    bars_source = _FakeBars({("mt5", "BTCUSD", "M1"): [
        _bar(BASE + 60, 50216.0, 50220.0, 50212.0, 50215.0),
        _bar(BASE + 120, 50220.0, 50335.0, 50218.0, 50230.0),
    ]})
    job = OutcomeJob(mirror, bars_source)
    summary = job.run_once(now=BASE + 300)
    assert summary == {"checked": 1, "settled": 1, "entered": 0,
                       "unchanged": 0, "skipped": []}
    settled = mirror.settled[0][1]
    assert settled["status"] == "lost"
    assert settled["outcome"]["r"] == -1.0
    assert settled["runner"] == "evaluator-chain:december"


def test_december_m15_alert_is_measured_from_m15_venue_bars():
    # The live case: a December M15 alert in the register (the
    # bridge pushes M15 recommendations) is measured from M15
    # venue bars, not skipped as an unsupported timeframe.
    bars = _bars(n=300, start=BASE - 300 * 900, step=900.0)
    record = _record(
        strategy_id="btcusd:ict_liquidity_sweep_reversal:v3",
        symbol="BTCUSD", direction="long",
        entry=46869.9, entry_range=[46860.0, 46880.0],
        entry_bar_time=_iso(bars[-1].time),
        stop_loss=46600.0, sl_distance=269.9,
        take_profit_1=47141.6, take_profit_2=47400.0,
        lots=0.06, risk_usd=1000.0, account="1556265",
        venue="mt5", server="FTTrading-Server",
        source="evaluator-chain:december",
        bar_window_ref={
            "venue": "mt5", "symbol": "BTCUSD",
            "timeframe": "M15", "from": _iso(bars[0].time),
            "to": _iso(bars[-1].time), "bars": len(bars),
        },
    )
    window = _window(record, bars=_bar_dicts(
        n=300, start=BASE - 300 * 900, step=900.0))
    mirror = _FakeMirror([record], {record["alert_id"]: window})
    # The real ChainBarSource (not the _FakeBars stand-in), so
    # this test fails on the old M1-only gate and passes once
    # M15 is served: the adapter is a fake, the gate is real.
    adapter = _FakeAdapter([
        _bar(BASE + 900, 46870.0, 46875.0, 46865.0, 46870.0),
        _bar(BASE + 1800, 46870.0, 46875.0, 46590.0, 46850.0),
    ])
    bars_source = ChainBarSource(
        {"mt5": (adapter, {"login": "1556265"})})
    job = OutcomeJob(mirror, bars_source)
    summary = job.run_once(now=BASE + 2700)
    assert summary == {"checked": 1, "settled": 1, "entered": 0,
                       "unchanged": 0, "skipped": []}
    assert adapter.timeframes == ["M15"]
    settled = mirror.settled[0][1]
    assert settled["status"] == "lost"
    assert settled["outcome"]["r"] == -1.0


def test_job_never_measures_a_revoked_record():
    # Step 4 / step 3: "revoked" is settled but never measured --
    # it is not in MEASURED_ALERT_STATUSES, and the job skips it
    # before touching its window or any bar source.
    assert "revoked" not in MEASURED_ALERT_STATUSES
    record = _record()
    revoked = apply_alert_revocation(record, {
        "status": "revoked",
        "reason": "clearance withdrawn",
        "revoked_at": _iso(BASE + 10),
        "revoked_by": "governance (user decision)",
    })
    assert revoked["status"] == "revoked"
    mirror = _FakeMirror([revoked], {revoked["alert_id"]: _window(record)})
    job = OutcomeJob(mirror, _FakeBars({}))
    summary = job.run_once(now=BASE + 300)
    assert summary["checked"] == 1
    assert summary["settled"] == 0
    assert summary["skipped"][0]["reason"].startswith("not_open")
    assert "revoked" in summary["skipped"][0]["reason"]
    assert mirror.settled == []


def test_job_never_remeasures_a_settled_record():
    record = _record()
    bars = _merged(record, [
        _bar(BASE + 60, 0.6565, 0.65655, 0.65649, 0.6565),
        _bar(BASE + 120, 0.6565, 0.65655, 0.65640, 0.65648),
    ])
    settled = apply_alert_outcome(
        record, measure_outcome(record, bars, now=BASE + 300),
        decided_at=BASE + 300)
    assert settled["status"] == "lost"
    mirror = _FakeMirror([settled], {settled["alert_id"]: _window(record)})
    job = OutcomeJob(mirror, _FakeBars({}))
    summary = job.run_once(now=BASE + 300)
    assert summary["skipped"][0]["reason"].startswith("not_open")
    assert mirror.settled == []


def test_cli_parses_the_cex_profile_flags():
    from operations.alert_outcome import _parse_args

    args = _parse_args(["--cex-profile", "okx-demo",
                        "--cex-paper-equity", "100000"])
    assert args.cex_profile == "okx-demo"
    assert args.cex_paper_equity == 100000.0
    assert args.cex_registry is None


def test_cli_without_bridge_env_fails_closed(monkeypatch):
    # No bridge env: the job cannot reach the register, so the
    # pass fails loudly (exit 2), never measuring on an assumption.
    from operations.alert_outcome import main

    monkeypatch.delenv("TRADERAIG_LIVE_STATE_CLOUD_URL", raising=False)
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_TOKEN", raising=False)
    assert main([]) == 2



# ---------------------------------------------------------------------------
# MirrorGateway.from_env: the cloud service token for mirror reads
# ---------------------------------------------------------------------------


def _gateway_env(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_CLOUD_URL",
                       "https://api.example.invalid")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", TOKEN)
    monkeypatch.setenv("TRADERAIG_CLOUD_SERVICE_TOKEN",
                       "fake-cloud-service-token")


def test_gateway_from_env_requires_cloud_service_token(monkeypatch):
    """The outcome job fails closed without the cloud service token.

    Old behaviour: MirrorGateway.from_env required only the cloud URL
    and the bridge token, so the job started and then every register
    read was refused 401 and the pass failed on mirror_unavailable.
    The cloud service token is now required up front, named.
    """
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_CLOUD_URL",
                       "https://api.example.invalid")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", TOKEN)
    monkeypatch.delenv("TRADERAIG_CLOUD_SERVICE_TOKEN", raising=False)
    with pytest.raises(OutcomeError,
                       match="TRADERAIG_CLOUD_SERVICE_TOKEN"):
        MirrorGateway.from_env()


class _GatewayFakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _GatewayMiddlewareOpener:
    """Fake cloud middleware: mirror GETs need the service token."""

    def __init__(self, expected_service_token, responses):
        self.expected = expected_service_token
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        headers = {k.lower(): v for k, v in request.headers.items()}
        if request.get_method() == "GET":
            if headers.get("x-service-token") != self.expected:
                raise urllib.error.HTTPError(
                    request.full_url, 401, "Unauthorized", {}, None)
        return _GatewayFakeResponse(self.responses.pop(0))


def test_gateway_list_open_alerts_reads_with_service_token(monkeypatch):
    """End to end: from_env -> client -> middleware -> alerts.

    The exact live failure, replayed: the outcome job's first step,
    list_open_alerts, GETs /mirror/alerts. With the cloud service
    token enrolled, the read lands 200 and the alerts come back.
    Old behaviour: the client sent only the bridge Bearer token, the
    middleware refused 401, and the gateway raised
    OutcomeError("mirror_unavailable: ...").
    """
    record = _record()
    opener = _GatewayMiddlewareOpener("fake-cloud-service-token", [
        {"alerts": [{"payload": record}]}])
    _gateway_env(monkeypatch)
    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda: opener)
    gateway = MirrorGateway.from_env()
    assert gateway.list_open_alerts() == [record]
    assert [c.full_url for c in opener.requests] == [
        "https://api.example.invalid/mirror/alerts?status=open,entered",
    ]
    headers = {k.lower(): v
               for k, v in opener.requests[0].headers.items()}
    assert headers.get("x-service-token") == "fake-cloud-service-token"
    assert "authorization" not in headers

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


def test_api_outcome_settles_a_cex_alert(api_client, _persistence):
    record = _cex_record()
    assert _post_alert(api_client, record).status_code == 200
    bars = _merged(record, [
        _bar(BASE + 60, 50000.0, 50005.0, 49995.0, 50000.0),
        _bar(BASE + 120, 49990.0, 49995.0, 49790.0, 49850.0),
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
    assert stored["payload"]["outcome"]["measured_from"]["venue"] == "cex"
