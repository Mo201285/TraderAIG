"""Manual pre-trade check (integration-design step 8).

(a) the pass case: a well-formed AUDUSD ICT v1 recommendation on a
    trading FundedNext profile, 1% size, live stop at/above the
    floor, cleared symbol, fresh feed, risk lines intact;
(b) every refusal reason the check can name, one test per reason,
    each with a fixture that fires ONLY that reason where the
    reasons are separable (a few tests assert membership, not
    equality, where two reasons genuinely overlap);
(c) the record: complete by construction, round-trip through the
    repository, and the fail-closed record_check;
(d) the CLI: exit 0 on PASS, 2 on FAIL and on input errors, and
    the record path behind a fake;
(e) the Dec 7 motivating case: the XAUUSD trade that had no stop
    and no cleared symbol would have been refused.

Fixtures use the evaluator's AUDUSD numbers (entry 0.65650, SL
0.65635, 0.00015 distance, 15.0 USD per lot of SL distance, 66.66
lots risking $999.90 of the $1,000 1% target on $100,000 equity).
The SL floor is max(2x spread 0.00002, 10x tick 0.00001) = 0.0001,
so the base stop at 0.00015 clears it and the 0.00009 variant
does not.
"""
from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.account_profile import AccountProfile  # noqa: E402
import operations.manual_pretrade_check as mpc  # noqa: E402
from operations.manual_pretrade_check import (  # noqa: E402
    AccountState,
    ClearedFileError,
    FeedSnapshot,
    PretradeReasonCode,
    build_check_record,
    check_recommendation,
    load_cleared_file,
    record_check,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import PretradeCheckRepository  # noqa: E402

NOW = datetime(2026, 12, 9, 14, 0, 0, tzinfo=timezone.utc)
NOW_EPOCH = NOW.timestamp()

# A valid profile, FundedNext-shaped (step-7 BASE), but TRADING with
# a cleared file -- the state the check is for.
BASE_PROFILE = {
    "venue": "mt5",
    "server": "FundedNext-Server3",
    "login": "35609990",
    "symbols_offered": None,
    "execution_mode": "advisory",
    "limits_provider": {"daily_pct": 5.0, "overall_pct": 10.0},
    "limits_owner": {
        "per_trade_pct": 1.0,
        "daily_pct": 3.0,
        "trailing_dd_pct": 10.0,
    },
    "sizing_base": {
        "basis": "equity",
        "risk_per_trade_pct": 1.0,
        "nominal_cap_pct": 6.0,
    },
    "session": {
        "start": "2026-12-09T12:00:00Z",
        "end": "2026-12-10T12:00:00Z",
        "mode": "trading",
    },
    "competition_id": 67,
}

CLEARED_ENTRY = {
    "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
    "asset": "AUDUSD",
    "family": "ict_liquidity_sweep_reversal",
    "status": "active",
    "decision": "cleared_with_conditions",
    "cleared_at": "2026-12-07T05:03:00Z",
    "cleared_by": "user",
    "evidence": "test",
    "revocation_reason": None,
    "revoked_at": None,
    "venue": "mt5",
}


def _cleared_doc(entries=(CLEARED_ENTRY,), **top):
    doc = {
        "account": "35609990",
        "broker": "FundedNext",
        "server": "FundedNext-Server3",
        "venue": "mt5",
        "updated_at": "2026-12-07T05:03:00Z",
        "cleared": list(entries),
    }
    doc.update(top)
    return doc


def _profile(tmp_path, cleared=None, **overrides):
    """A trading profile whose cleared file lives in tmp_path."""
    cleared_path = tmp_path / "cleared.json"
    cleared_path.write_text(
        json.dumps(_cleared_doc() if cleared is None else cleared),
        encoding="utf-8")
    data = dict(BASE_PROFILE)
    data["cleared_file"] = str(cleared_path)
    data.update(overrides)
    return AccountProfile.from_dict(data, "test")


def _rec(**overrides):
    rec = {
        "key": "audusd-20261209-1400",
        "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
        "symbol": "AUDUSD",
        "direction": "long",
        "entry": 0.65650,
        "entry_range": [0.65647, 0.65653],
        "entry_bar_time": "2026-12-09T14:00:00Z",
        "expires_at": "2026-12-09T16:00:00Z",
        "stop_loss": 0.65635,
        "sl_distance": 0.00015,
        "sl_distance_usd_per_lot": 15.0,
        "take_profit_1": 0.65680,
        "take_profit_2": 0.65710,
        "lots": 66.66,
        "risk_usd": 1000.0,
        "risk_pct_equity": 1.0,
        "volume_min": 0.01,
        "volume_max": 5.0,
        "volume_step": 0.01,
        "competition_max_lots": 5.0,
        "commission_usd": 19.998,
        "net_ev_usd": 489.0,
        "reason": "test",
        "invalidation": "test",
        "condition": None,
    }
    rec.update(overrides)
    return rec


def _state(**overrides):
    values = {
        "equity": 100000.0,
        "equity_peak": 100120.69,
        "day_start_equity": 100000.0,
        "start_equity": 100000.0,
    }
    values.update(overrides)
    return AccountState(**values)


def _feed(**overrides):
    values = {
        "last_bar_time": NOW_EPOCH - 30.0,
        "timeframe_minutes": 1.0,
        "spread": 0.00002,
        "tick": 0.00001,
        "per_lot_usd": 100000.0,
    }
    values.update(overrides)
    return FeedSnapshot(**values)


def _run(tmp_path, *, rec=None, state=None, feed=None, profile=None,
         now=NOW_EPOCH):
    return check_recommendation(
        recommendation=rec if rec is not None else _rec(),
        profile=profile if profile is not None else _profile(tmp_path),
        state=state if state is not None else _state(),
        feed=feed if feed is not None else _feed(),
        now=now)


# ---------------------------------------------------------------------------
# (a) the pass case and the record
# ---------------------------------------------------------------------------

def test_pass_case_all_conditions_green(tmp_path):
    result = _run(tmp_path)
    assert result.ok is True
    assert result.codes() == ()
    assert result.unknowns == ()
    guards = result.guard_values
    assert guards["symbol"] == "AUDUSD"
    assert guards["strategy_id"] == (
        "audusd:ict_liquidity_sweep_reversal:v1")
    assert guards["cleared_status"] == "active"
    assert guards["cleared_decision"] == "cleared_with_conditions"
    assert guards["sl_floor"] == pytest.approx(0.0001)
    assert guards["actual_risk_usd"] == pytest.approx(999.90)
    assert guards["target_risk_usd"] == pytest.approx(1000.0)
    assert guards["dd_rule"]["kind"] == "trailing"
    assert guards["dd_rule"]["pct"] == 10.0
    assert guards["dd_rule"]["basis"] == "owner"


def test_record_is_complete_by_construction(tmp_path):
    result = _run(tmp_path)
    record = build_check_record(
        recommendation=_rec(), profile=_profile(tmp_path),
        result=result, checked_at=NOW_EPOCH)
    assert record["verdict"] == "pass"
    assert record["reason_codes"] == []
    assert record["reasons"] == []
    assert record["account_id"] == "35609990"
    assert record["profile_name"] == "test"
    assert record["venue"] == "mt5"
    assert record["server"] == "FundedNext-Server3"
    assert record["symbol"] == "AUDUSD"
    assert record["strategy_id"] == (
        "audusd:ict_liquidity_sweep_reversal:v1")
    assert record["direction"] == "long"
    assert record["recommendation_key"] == "audusd-20261209-1400"
    assert record["checked_at"] == NOW_EPOCH
    assert record["source"] == "manual_pretrade_check"
    assert record["guard_values"]["actual_risk_usd"] == pytest.approx(
        999.90)
    # The recommendation itself is snapshotted, not referenced.
    assert record["recommendation"]["entry"] == 0.65650
    assert record["recommendation"]["stop_loss"] == 0.65635
    assert record["recommendation"]["lots"] == 66.66
    assert record["unknowns"] == []
    uuid.UUID(record["check_id"])  # parses as a uuid


def test_failed_record_carries_reasons_and_guards(tmp_path):
    result = _run(tmp_path, feed=_feed(spread=0.0))
    assert result.ok is False
    record = build_check_record(
        recommendation=_rec(), profile=_profile(tmp_path),
        result=result, checked_at=NOW_EPOCH)
    assert record["verdict"] == "fail"
    assert record["reason_codes"] == ["spread_unreadable"]
    assert record["reasons"][0]["code"] == "spread_unreadable"
    assert "0.0" in record["reasons"][0]["message"]


# ---------------------------------------------------------------------------
# (b) the profile layer
# ---------------------------------------------------------------------------

def test_invalid_profile_refuses_with_profile_invalid(tmp_path):
    profile = _profile(tmp_path, login="<login>")
    result = _run(tmp_path, profile=profile)
    assert result.ok is False
    assert result.codes() == ("profile_invalid",)
    assert "login_placeholder" in result.reasons[0].message


def test_non_profile_object_refuses(tmp_path):
    result = _run(tmp_path, profile="not-a-profile")
    assert result.ok is False
    assert result.codes() == ("profile_invalid",)


def test_monitoring_only_session_refuses(tmp_path):
    # A monitoring-only advisory profile with a null cleared file is
    # valid in step 7 -- but the check needs a trading profile, and
    # a trading session without a cleared file is invalid there.
    data = dict(BASE_PROFILE)
    data["cleared_file"] = None
    data["session"] = {
        "start": "2026-12-09T12:00:00Z",
        "end": "2026-12-10T12:00:00Z",
        "mode": "monitoring-only",
    }
    profile = AccountProfile.from_dict(data, "test")
    assert profile.validate().ok is True
    result = _run(tmp_path, profile=profile)
    assert result.ok is False
    # Both fire: the session is monitoring-only, and a
    # monitoring-only profile carries no cleared file to check
    # against. A monitoring-only profile can never pass the check.
    assert result.codes() == (
        "session_monitoring_only", "cleared_file_missing")


# ---------------------------------------------------------------------------
# (c) the recommendation's shape
# ---------------------------------------------------------------------------

def test_missing_stop_loss_refuses_malformed(tmp_path):
    rec = _rec()
    del rec["stop_loss"]
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("recommendation_malformed",)
    assert "stop_loss" in result.reasons[0].message


def test_non_object_recommendation_refuses_malformed(tmp_path):
    result = _run(tmp_path, rec=["not", "a", "dict"])
    assert result.ok is False
    assert result.codes() == ("recommendation_malformed",)


def test_wrong_direction_refuses_malformed(tmp_path):
    result = _run(tmp_path, rec=_rec(direction="sideways"))
    assert result.ok is False
    assert result.codes() == ("recommendation_malformed",)
    assert "direction" in result.reasons[0].message


def test_strategy_asset_disagrees_with_symbol_refuses_malformed(tmp_path):
    rec = _rec(strategy_id="eurusd:ict_liquidity_sweep_reversal:v1")
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("recommendation_malformed",)


def test_missing_expires_at_refuses_malformed(tmp_path):
    rec = _rec()
    del rec["expires_at"]
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("recommendation_malformed",)


def test_non_positive_lots_refuses_malformed(tmp_path):
    result = _run(tmp_path, rec=_rec(lots=0))
    assert result.ok is False
    assert result.codes() == ("recommendation_malformed",)


# ---------------------------------------------------------------------------
# (d) expiry and the session window
# ---------------------------------------------------------------------------

def test_expired_recommendation_refuses(tmp_path):
    result = _run(
        tmp_path, rec=_rec(expires_at="2026-12-09T13:00:00Z"))
    assert result.ok is False
    assert result.codes() == ("recommendation_expired",)


def test_session_not_started_refuses(tmp_path):
    profile = _profile(tmp_path, session={
        "start": "2026-12-09T15:00:00Z",
        "end": "2026-12-10T12:00:00Z",
        "mode": "trading",
    })
    result = _run(tmp_path, profile=profile)
    assert result.ok is False
    assert result.codes() == ("session_not_started",)


def test_session_ended_refuses(tmp_path):
    profile = _profile(tmp_path, session={
        "start": "2026-12-09T12:00:00Z",
        "end": "2026-12-09T13:00:00Z",
        "mode": "trading",
    })
    result = _run(tmp_path, profile=profile)
    assert result.ok is False
    assert result.codes() == ("session_ended",)


def _bare_profile(**overrides):
    """A profile built by hand, without a cleared file -- for the
    session-shape codes, which the main flow never reaches because
    profile validation runs first."""
    data = dict(BASE_PROFILE)
    data["cleared_file"] = None
    data.update(overrides)
    return AccountProfile.from_dict(data, "test")


def test_session_shape_codes_reachable(tmp_path):
    assert [r.code for r in mpc._check_session(
        _bare_profile(session=None), NOW_EPOCH)] == ["session_missing"]
    assert [r.code for r in mpc._check_session(
        _bare_profile(session={"mode": "bogus"}),
        NOW_EPOCH)] == ["session_malformed"]
    assert [r.code for r in mpc._check_session(
        _bare_profile(session={
            "start": "2026-12-09T12:00:00Z",
            "end": "2026-12-09T12:00:00Z",
            "mode": "trading",
        }), NOW_EPOCH)] == ["session_window_invalid"]
    assert [r.code for r in mpc._check_session(
        _bare_profile(session={
            "start": "2026-12-09T12:00:00Z",
            "end": "2026-12-10T12:00:00Z",
            "mode": "bogus",
        }), NOW_EPOCH)] == ["session_mode_unknown"]


# ---------------------------------------------------------------------------
# (e) the cleared file
# ---------------------------------------------------------------------------

def _eurusd_rec(**overrides):
    rec = _rec(
        strategy_id="eurusd:ict_liquidity_sweep_reversal:v1",
        symbol="EURUSD",
        entry=1.08500,
        stop_loss=1.08485,
        take_profit_1=1.08530,
        take_profit_2=1.08560,
    )
    rec.update(overrides)
    return rec


def test_strategy_not_in_cleared_file_refuses(tmp_path):
    result = _run(tmp_path, rec=_eurusd_rec())
    assert result.ok is False
    assert result.codes() == ("strategy_not_cleared",)


def test_revoked_clearance_refuses(tmp_path):
    entry = dict(CLEARED_ENTRY)
    entry["status"] = "revoked"
    entry["revocation_reason"] = "evidence failed revalidation"
    entry["revoked_at"] = "2026-12-08T10:00:00Z"
    profile = _profile(tmp_path, cleared=_cleared_doc(entries=[entry]))
    result = _run(tmp_path, profile=profile)
    assert result.ok is False
    assert result.codes() == ("clearance_revoked",)
    assert "evidence failed revalidation" in result.reasons[0].message


def test_unknown_entry_status_refuses_as_malformed(tmp_path):
    entry = dict(CLEARED_ENTRY)
    entry["status"] = "bogus"
    profile = _profile(tmp_path, cleared=_cleared_doc(entries=[entry]))
    result = _run(tmp_path, profile=profile)
    assert result.ok is False
    assert result.codes() == ("cleared_file_malformed",)


def test_missing_cleared_file_is_profile_invalid_in_main_flow(tmp_path):
    # The profile layer is the first gate for file problems: a
    # missing file refuses as profile_invalid before the check
    # ever reads it.
    data = dict(BASE_PROFILE)
    data["cleared_file"] = str(tmp_path / "nope.json")
    profile = AccountProfile.from_dict(data, "test")
    result = _run(tmp_path, profile=profile)
    assert result.ok is False
    assert result.codes() == ("profile_invalid",)


def test_clearance_helper_maps_file_failures(tmp_path):
    # Defence-in-depth: the check re-reads the file, so a file that
    # changed between profile validation and the re-read still
    # refuses with the right code. Reached here through the helper
    # directly, because the main flow never gets past validation
    # with a bad file.
    data = dict(BASE_PROFILE)

    def _helper_with(cleared_file):
        profile = AccountProfile.from_dict(
            dict(data, cleared_file=cleared_file), "test")
        reasons, _entry = mpc._check_clearance(profile, _rec(), None)
        return [r.code for r in reasons]

    assert _helper_with(str(tmp_path / "nope.json")) == [
        "cleared_file_missing"]
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    assert _helper_with(str(bad_json)) == ["cleared_file_unreadable"]
    no_list = tmp_path / "no-list.json"
    no_list.write_text(json.dumps(
        {"venue": "mt5", "server": "FundedNext-Server3"}),
        encoding="utf-8")
    assert _helper_with(str(no_list)) == ["cleared_file_malformed"]
    wrong_venue = tmp_path / "wrong-venue.json"
    wrong_venue.write_text(json.dumps(
        _cleared_doc(venue="match-trader")), encoding="utf-8")
    assert _helper_with(str(wrong_venue)) == [
        "cleared_file_venue_mismatch"]
    wrong_server = tmp_path / "wrong-server.json"
    wrong_server.write_text(json.dumps(
        _cleared_doc(server="Other-Server")), encoding="utf-8")
    assert _helper_with(str(wrong_server)) == [
        "cleared_file_server_mismatch"]


def test_load_cleared_file_kinds(tmp_path):
    missing = tmp_path / "missing.json"
    with pytest.raises(ClearedFileError) as exc:
        load_cleared_file(missing)
    assert exc.value.kind == "missing"
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    with pytest.raises(ClearedFileError) as exc:
        load_cleared_file(bad)
    assert exc.value.kind == "unreadable"
    no_list = tmp_path / "no-list.json"
    no_list.write_text(json.dumps({"venue": "mt5"}), encoding="utf-8")
    with pytest.raises(ClearedFileError) as exc:
        load_cleared_file(no_list)
    assert exc.value.kind == "malformed"
    good = tmp_path / "good.json"
    good.write_text(json.dumps(_cleared_doc()), encoding="utf-8")
    assert load_cleared_file(good)["venue"] == "mt5"


def test_dec7_xauusd_case_would_have_refused(tmp_path):
    # The motivating case: a manual XAUUSD long with a stop, on a
    # venue whose cleared file holds only AUDUSD ICT v1. The check
    # refuses it -- the symbol was never cleared.
    rec = _rec(
        strategy_id="xauusd:ict_liquidity_sweep_reversal:v1",
        symbol="XAUUSD",
        entry=3769.58,
        stop_loss=3760.00,
        sl_distance=9.58,
        sl_distance_usd_per_lot=958.0,
        take_profit_1=3780.00,
        take_profit_2=3790.00,
        lots=1.04,
    )
    feed = _feed(spread=0.35, tick=0.01, per_lot_usd=100.0)
    result = _run(tmp_path, rec=rec, feed=feed)
    assert result.ok is False
    assert "strategy_not_cleared" in result.codes()


# ---------------------------------------------------------------------------
# (f) the stop, the targets, and the size
# ---------------------------------------------------------------------------

def test_sl_wrong_side_refuses(tmp_path):
    result = _run(tmp_path, rec=_rec(stop_loss=0.65665))
    assert result.ok is False
    assert result.codes() == ("sl_wrong_side",)


def test_short_sl_wrong_side_refuses(tmp_path):
    rec = _rec(
        direction="short", entry=0.65650, stop_loss=0.65635,
        sl_distance=0.00015, take_profit_1=0.65620,
        take_profit_2=0.65590)
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("sl_wrong_side",)


def test_sl_below_floor_refuses(tmp_path):
    # 0.00009 stop vs the 0.0001 floor (2x spread / 10x tick).
    # per_lot follows the distance so the size stays consistent.
    rec = _rec(
        stop_loss=0.65641, sl_distance=0.00009,
        sl_distance_usd_per_lot=9.0, lots=111.11)
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("sl_below_floor",)
    assert result.guard_values["sl_floor"] == pytest.approx(0.0001)


def test_sl_distance_mismatch_refuses(tmp_path):
    # Entry-to-stop is 0.00015 but the recommendation says 0.00012.
    rec = _rec(sl_distance=0.00012, sl_distance_usd_per_lot=12.0,
               lots=83.33)
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("sl_distance_mismatch",)


def test_missing_tp_refuses(tmp_path):
    rec = _rec()
    del rec["take_profit_2"]
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("tp_missing",)


def test_tp_wrong_side_refuses(tmp_path):
    result = _run(tmp_path, rec=_rec(take_profit_1=0.65620))
    assert result.ok is False
    assert result.codes() == ("tp_wrong_side",)


def test_tick_unknown_refuses(tmp_path):
    # No tick: the floor cannot be computed, so the stop is never
    # passed on an assumed floor.
    result = _run(tmp_path, feed=_feed(tick=None))
    assert result.ok is False
    assert result.codes() == ("tick_unknown",)


def test_size_above_risk_refuses(tmp_path):
    # 200 lots risk $3,000 on $100,000 equity: above the 1% target.
    # risk_usd is raised with it so the consistency check stays
    # quiet, and the day carries +$3,500 P&L so the daily line
    # stays quiet too -- only the 1% rule fires.
    rec = _rec(lots=200.0, risk_usd=3000.0)
    state = _state(equity=103500.0, equity_peak=103500.0)
    result = _run(tmp_path, rec=rec, state=state)
    assert result.ok is False
    assert result.codes() == ("size_above_risk",)


def test_size_below_risk_refuses(tmp_path):
    # 20 lots risk $300: below half the 1% target. risk_usd follows
    # the size so only the below-half rule fires.
    rec = _rec(lots=20.0, risk_usd=300.0)
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("size_below_risk",)


def test_risk_inconsistent_refuses(tmp_path):
    # lots x per_lot says $999.90 but the recommendation claims its
    # risk is $500: the size does not agree with its own figure.
    rec = _rec(risk_usd=500.0)
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("risk_inconsistent",)


def test_risk_shortfall_beyond_one_step_refuses(tmp_path):
    # risk_usd $700 vs $999.90 of actual size: the shortfall is far
    # beyond one volume step, so the size is not the floored size.
    rec = _rec(risk_usd=700.0)
    result = _run(tmp_path, rec=rec)
    assert result.ok is False
    assert result.codes() == ("risk_inconsistent",)


def test_contract_size_mismatch_refuses(tmp_path):
    # The venue says one lot of SL distance is worth $7.50, not
    # $15.00: the recommendation's contract size is wrong.
    result = _run(tmp_path, feed=_feed(per_lot_usd=50000.0))
    assert result.ok is False
    assert result.codes() == ("contract_size_mismatch",)


# ---------------------------------------------------------------------------
# (g) the feed
# ---------------------------------------------------------------------------

def test_stale_bars_refuse(tmp_path):
    result = _run(tmp_path, feed=_feed(last_bar_time=NOW_EPOCH - 300.0))
    assert result.ok is False
    assert result.codes() == ("bars_stale",)


def test_future_bar_refuses(tmp_path):
    result = _run(tmp_path, feed=_feed(last_bar_time=NOW_EPOCH + 600.0))
    assert result.ok is False
    assert result.codes() == ("bars_future",)


def test_missing_bar_refuses(tmp_path):
    result = _run(tmp_path, feed=_feed(last_bar_time=None))
    assert result.ok is False
    assert result.codes() == ("bars_unknown",)


def test_zero_spread_refuses(tmp_path):
    # The Dec 5 fault: a 0.0 spread read refuses, never passes.
    result = _run(tmp_path, feed=_feed(spread=0.0))
    assert result.ok is False
    assert result.codes() == ("spread_unreadable",)


def test_missing_spread_refuses(tmp_path):
    result = _run(tmp_path, feed=_feed(spread=None))
    assert result.ok is False
    assert result.codes() == ("spread_unreadable",)


# ---------------------------------------------------------------------------
# (h) the risk lines
# ---------------------------------------------------------------------------

def test_equity_unknown_refuses(tmp_path):
    result = _run(tmp_path, state=_state(equity=None))
    assert result.ok is False
    assert result.codes() == ("equity_unknown",)
    # The provider's fixed overall rule cannot be tested without a
    # start equity either -- recorded as unknown, not refused.
    assert "provider_overall_untestable: start equity unknown" in (
        result.unknowns)


def test_peak_unknown_refuses(tmp_path):
    result = _run(tmp_path, state=_state(equity_peak=None))
    assert result.ok is False
    assert result.codes() == ("peak_unknown",)


def test_day_start_unknown_refuses(tmp_path):
    result = _run(tmp_path, state=_state(day_start_equity=None))
    assert result.ok is False
    assert result.codes() == ("day_start_unknown",)


def test_daily_loss_breach_refuses(tmp_path):
    # -$3,500 on the day: past the 3% line (-$3,000). The size is
    # cut to $960 so the size rule stays quiet.
    state = _state(equity=96500.0, day_start_equity=100000.0)
    rec = _rec(lots=64.0, risk_usd=960.0)
    result = _run(tmp_path, rec=rec, state=state)
    assert result.ok is False
    assert result.codes() == ("daily_loss_breach",)


def test_daily_loss_would_breach_refuses(tmp_path):
    # -$2,500 on the day; this trade's $900 risk would take it past
    # the 3% line.
    state = _state(equity=97500.0, day_start_equity=100000.0)
    rec = _rec(lots=60.0, risk_usd=900.0)
    result = _run(tmp_path, rec=rec, state=state)
    assert result.ok is False
    assert result.codes() == ("daily_loss_would_breach",)


def test_trailing_dd_breach_refuses(tmp_path):
    # $89,000 is below 90% of the $100,120.69 peak. The provider's
    # overall line is loosened to 15% so only the owner trailing
    # line fires.
    profile = _profile(tmp_path, limits_provider={
        "daily_pct": 5.0, "overall_pct": 15.0})
    state = _state(
        equity=89000.0, equity_peak=100120.69,
        day_start_equity=89500.0)
    rec = _rec(lots=50.0, risk_usd=750.0)
    result = _run(tmp_path, rec=rec, state=state, profile=profile)
    assert result.ok is False
    # Step 9: at 11.11% trailing DD the ladder multiplier is 0.0,
    # so the size rule also fires -- the $750 risk exceeds the
    # ladder-adjusted target of $0.
    assert result.codes() == ("size_above_risk", "trailing_dd_breach")
    assert result.guard_values["risk_multiplier"] == 0.0
    assert result.guard_values["target_risk_usd"] == 0.0


def test_trailing_dd_would_breach_refuses(tmp_path):
    # $90,500 is above 90% of the peak -- but this trade's $900
    # risk would take it below.
    profile = _profile(tmp_path, limits_provider={
        "daily_pct": 5.0, "overall_pct": 15.0})
    state = _state(
        equity=90500.0, equity_peak=100120.69,
        day_start_equity=90800.0)
    rec = _rec(lots=60.0, risk_usd=900.0)
    result = _run(tmp_path, rec=rec, state=state, profile=profile)
    assert result.ok is False
    # Step 9: at 9.62% trailing DD the ladder multiplier is 0.25,
    # so the $900 risk exceeds the ladder-adjusted target of
    # $226.25 -- the size rule fires alongside the would-breach.
    assert result.codes() == (
        "size_above_risk", "trailing_dd_would_breach")
    assert result.guard_values["risk_multiplier"] == 0.25
    assert result.guard_values["target_risk_usd"] == pytest.approx(
        226.25)


def test_provider_daily_breach_refuses(tmp_path):
    # The provider's 2% daily line is stricter than the owner's 3%:
    # -$2,100 breaches the provider line and not the owner line.
    profile = _profile(tmp_path, limits_provider={
        "daily_pct": 2.0, "overall_pct": 10.0})
    state = _state(equity=97900.0, day_start_equity=100000.0)
    rec = _rec(lots=53.33, risk_usd=800.0)
    result = _run(tmp_path, rec=rec, state=state, profile=profile)
    assert result.ok is False
    assert result.codes() == ("provider_daily_breach",)


def test_provider_daily_would_breach_refuses(tmp_path):
    profile = _profile(tmp_path, limits_provider={
        "daily_pct": 2.0, "overall_pct": 10.0})
    state = _state(equity=98500.0, day_start_equity=100000.0)
    rec = _rec(lots=53.33, risk_usd=800.0)
    result = _run(tmp_path, rec=rec, state=state, profile=profile)
    assert result.ok is False
    assert result.codes() == ("provider_daily_would_breach",)


def test_provider_overall_breach_refuses(tmp_path):
    # $89,500 is below the provider's 10% overall floor ($90,000
    # of the $100,000 start) but above the owner trailing floor
    # (90% of the $95,000 peak).
    state = _state(
        equity=89500.0, equity_peak=95000.0,
        day_start_equity=89800.0)
    rec = _rec(lots=50.0, risk_usd=750.0)
    result = _run(tmp_path, rec=rec, state=state)
    assert result.ok is False
    # Step 9: at 5.79% trailing DD the ladder multiplier is 0.5,
    # so the $750 risk exceeds the ladder-adjusted target of
    # $447.50.
    assert result.codes() == (
        "size_above_risk", "provider_overall_breach")
    assert result.guard_values["risk_multiplier"] == 0.5
    assert result.guard_values["target_risk_usd"] == pytest.approx(
        447.5)


def test_provider_overall_would_breach_refuses(tmp_path):
    state = _state(
        equity=90500.0, equity_peak=95000.0,
        day_start_equity=90800.0)
    rec = _rec(lots=53.33, risk_usd=800.0)
    result = _run(tmp_path, rec=rec, state=state)
    assert result.ok is False
    assert result.codes() == ("provider_overall_would_breach",)


def test_provider_overall_untestable_is_unknown_not_refusal(tmp_path):
    # No start equity: the provider overall rule cannot be tested.
    # That is an honest unknown, not a refusal -- the check passes.
    state = _state(start_equity=None)
    result = _run(tmp_path, state=state)
    assert result.ok is True
    assert "provider_overall_untestable: start equity unknown" in (
        result.unknowns)


def test_check_collects_every_failing_reason(tmp_path):
    # A checklist reports all of it at once, not just the first.
    rec = _rec(expires_at="2026-12-09T13:00:00Z")
    feed = _feed(last_bar_time=NOW_EPOCH - 300.0, spread=0.0)
    result = _run(tmp_path, rec=rec, feed=feed)
    assert result.ok is False
    assert set(result.codes()) == {
        "recommendation_expired", "bars_stale", "spread_unreadable"}


def test_missing_state_and_feed_refuse_everything_they_own(tmp_path):
    result = check_recommendation(
        recommendation=_rec(), profile=_profile(tmp_path),
        state=None, feed=None, now=NOW_EPOCH)
    assert result.ok is False
    assert set(result.codes()) == {
        "tick_unknown", "bars_unknown", "spread_unreadable",
        "equity_unknown", "peak_unknown", "day_start_unknown"}


# ---------------------------------------------------------------------------
# (i) the record, persisted
# ---------------------------------------------------------------------------

def test_record_round_trip_through_repository(tmp_path):
    session = bind_test_session()
    repo = PretradeCheckRepository(session)
    result = _run(tmp_path)
    record = build_check_record(
        recommendation=_rec(), profile=_profile(tmp_path),
        result=result, checked_at=NOW_EPOCH)
    repo.save_check(record)
    back = repo.get_check(record["check_id"])
    assert back is not None
    assert back["verdict"] == "pass"
    assert back["reason_codes"] == []
    assert back["account_id"] == "35609990"
    assert back["guard_values"]["actual_risk_usd"] == pytest.approx(
        999.90)
    assert back["recommendation"]["entry"] == 0.65650
    rows = repo.list_for_account("35609990")
    assert len(rows) == 1
    assert rows[0]["check_id"] == record["check_id"]
    assert repo.get_check("no-such-id") is None
    assert repo.list_for_account("other-account") == []


def test_record_check_is_fail_closed_on_persistence_failure(tmp_path):
    class BadSession:
        def merge(self, *args, **kwargs):
            raise RuntimeError("boom")

        def commit(self):
            raise RuntimeError("boom")

    result = _run(tmp_path)
    record = build_check_record(
        recommendation=_rec(), profile=_profile(tmp_path),
        result=result, checked_at=NOW_EPOCH)
    assert record_check(record, session=BadSession()) is False


def test_save_check_requires_check_id(tmp_path):
    session = bind_test_session()
    with pytest.raises(ValueError):
        PretradeCheckRepository(session).save_check({"verdict": "pass"})


def test_reason_code_coerce_unknown_is_unspecified():
    assert PretradeReasonCode.coerce("nope") == (
        PretradeReasonCode.UNSPECIFIED)
    assert PretradeReasonCode.coerce("") == (
        PretradeReasonCode.UNSPECIFIED)
    assert PretradeReasonCode.coerce("sl_below_floor") == (
        PretradeReasonCode.SL_BELOW_FLOOR)


# ---------------------------------------------------------------------------
# (j) the CLI
# ---------------------------------------------------------------------------

def _cli_files(tmp_path, rec=None):
    """Registry + JSON inputs for the CLI; returns the argv list.

    Times are relative to the real clock: the CLI reads
    time.time(), so a session dated tomorrow has not started yet
    and a bar stamped tomorrow is in the future."""
    now = datetime.now(timezone.utc)

    def _iso(moment):
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    cleared_path = tmp_path / "cleared.json"
    cleared_path.write_text(
        json.dumps(_cleared_doc()), encoding="utf-8")
    data = dict(BASE_PROFILE)
    data["cleared_file"] = str(cleared_path)
    data["session"] = {
        "start": _iso(now - timedelta(hours=1)),
        "end": _iso(now + timedelta(hours=23)),
        "mode": "trading",
    }
    rec = dict(rec if rec is not None else _rec())
    rec["expires_at"] = _iso(now + timedelta(hours=2))
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({"version": 1, "profiles": {"test": data}}),
        encoding="utf-8")
    rec_path = tmp_path / "rec.json"
    rec_path.write_text(json.dumps(rec), encoding="utf-8")
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "equity": 100000.0,
        "equity_peak": 100120.69,
        "day_start_equity": 100000.0,
        "start_equity": 100000.0,
    }), encoding="utf-8")
    feed_path = tmp_path / "feed.json"
    feed_path.write_text(json.dumps({
        "last_bar_time": now.timestamp() - 30.0,
        "timeframe_minutes": 1.0,
        "spread": 0.00002,
        "tick": 0.00001,
        "per_lot_usd": 100000.0,
    }), encoding="utf-8")
    return [
        "--recommendation", str(rec_path),
        "--account-state", str(state_path),
        "--feed", str(feed_path),
        "--profile", "test",
        "--registry", str(registry),
    ]


def test_cli_pass_exits_0(tmp_path, capsys):
    assert mpc.main(_cli_files(tmp_path) + ["--no-record"]) == 0
    out = capsys.readouterr().out
    assert "verdict: PASS" in out
    assert "record persisted: no" in out


def test_cli_fail_exits_2(tmp_path, capsys):
    rec = _rec(
        stop_loss=0.65641, sl_distance=0.00009,
        sl_distance_usd_per_lot=9.0, lots=111.11)
    assert mpc.main(_cli_files(tmp_path, rec=rec)
                     + ["--no-record"]) == 2
    out = capsys.readouterr().out
    assert "verdict: FAIL" in out
    assert "sl_below_floor" in out


def test_cli_json_format(tmp_path, capsys):
    argv = _cli_files(tmp_path) + ["--no-record", "--format", "json"]
    assert mpc.main(argv) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["verdict"] == "pass"


def test_cli_records_by_default(tmp_path, monkeypatch):
    calls = []

    def fake_record(row, session=None):
        calls.append(row)
        return True

    monkeypatch.setattr(mpc, "record_check", fake_record)
    assert mpc.main(_cli_files(tmp_path)) == 0
    assert len(calls) == 1
    assert calls[0]["verdict"] == "pass"
    assert calls[0]["account_id"] == "35609990"


def test_cli_unknown_profile_exits_2(tmp_path, capsys):
    argv = _cli_files(tmp_path)
    argv[argv.index("--profile") + 1] = "nope"
    assert mpc.main(argv + ["--no-record"]) == 2
    assert "profile error" in capsys.readouterr().err


def test_cli_bad_json_exits_2(tmp_path, capsys):
    argv = _cli_files(tmp_path)
    rec_path = Path(argv[argv.index("--recommendation") + 1])
    rec_path.write_text("{bad json", encoding="utf-8")
    assert mpc.main(argv + ["--no-record"]) == 2
    assert "input error" in capsys.readouterr().err


def test_cli_missing_state_file_exits_2(tmp_path, capsys):
    argv = _cli_files(tmp_path)
    argv[argv.index("--account-state") + 1] = str(
        tmp_path / "nope.json")
    assert mpc.main(argv + ["--no-record"]) == 2
    assert "input error" in capsys.readouterr().err

# ---------------------------------------------------------------------------
# (k) step 9: the size rule validates against the LADDER-ADJUSTED
# target, not the flat 1% -- a recommendation the sizer would
# size at 0.5% must not be refused for being "below half the 1%"
# ---------------------------------------------------------------------------

def test_size_at_ladder_half_passes(tmp_path):
    # 6% trailing DD: the ladder halves the target to $470, and
    # this recommendation risks $469.95 -- a correctly
    # ladder-sized trade passes.
    state = _state(
        equity=94000.0, equity_peak=100000.0,
        day_start_equity=94000.0, start_equity=100000.0)
    rec = _rec(lots=31.33, risk_usd=470.0)
    result = _run(tmp_path, rec=rec, state=state)
    assert result.ok is True
    assert result.codes() == ()
    assert result.guard_values["risk_multiplier"] == 0.5
    assert result.guard_values["target_risk_usd"] == pytest.approx(
        470.0)
    assert result.guard_values["trailing_dd_pct"] == pytest.approx(
        6.0)


def test_size_at_full_risk_during_drawdown_refuses(tmp_path):
    # Same 6% drawdown, but the recommendation still risks the
    # full 1% ($940): above the ladder-adjusted $470 target.
    state = _state(
        equity=94000.0, equity_peak=100000.0,
        day_start_equity=94000.0, start_equity=100000.0)
    rec = _rec(lots=62.67, risk_usd=940.0)
    result = _run(tmp_path, rec=rec, state=state)
    assert result.ok is False
    assert result.codes() == ("size_above_risk",)
    assert result.guard_values["risk_multiplier"] == 0.5


def test_size_below_half_ladder_target_refuses(tmp_path):
    # 6% drawdown, recommendation risks $200 -- below half the
    # ladder-adjusted $470 target: stale or wrongly sized.
    state = _state(
        equity=94000.0, equity_peak=100000.0,
        day_start_equity=94000.0, start_equity=100000.0)
    rec = _rec(lots=13.33, risk_usd=200.0)
    result = _run(tmp_path, rec=rec, state=state)
    assert result.ok is False
    assert result.codes() == ("size_below_risk",)
