import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from risk.brightfunded_guard import (  # noqa: E402
    BrightFundedGuardSettings,
    BrightFundedGuardState,
    choose_daily_cap,
    evaluate_brightfunded_guard,
    trailing_floor,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def decide(state, equity, *, day="2026-12-21", risk=5.0, positions=0,
           action="open", observed_at=NOW, now=NOW):
    return evaluate_brightfunded_guard(
        state=state, equity=equity, now=now, trading_day=day,
        action=action, open_positions=positions, proposed_risk=risk,
        equity_observed_at=observed_at)


def test_floor_table_and_lock():
    assert trailing_floor(1000) == 940
    assert trailing_floor(1010) == 950
    assert trailing_floor(1040) == 980
    assert trailing_floor(1060) == 1000
    assert trailing_floor(1100) == 1000
    assert trailing_floor(1200) == 1000


def test_floating_profit_moves_floor_then_reversal_halts():
    state = BrightFundedGuardState()
    d = decide(state, 1040)
    assert not d.would_block
    assert d.details["trailing_floor"] == 980
    # Reversal to 975 breaches the raised floor although it is only
    # $25 below the original $1,000.
    d = decide(state, 975)
    assert d.allowed and d.live_effect == "none"  # shadow only
    assert d.would_block
    assert "brightfunded_trailing_floor_breached" in d.reasons
    assert "brightfunded_internal_total_drawdown_halt" in d.reasons


def test_internal_total_40_halts_long_before_provider_floor():
    state = BrightFundedGuardState()
    decide(state, 1030)  # floor 970
    # Next day isolates the total rule: $40 from peak, $20 above floor.
    d = decide(state, 990, day="2026-12-22", risk=1.0)
    assert d.would_block
    assert "brightfunded_internal_total_drawdown_halt" in d.reasons
    assert "brightfunded_internal_daily_loss_halt" not in d.reasons
    assert "brightfunded_near_trailing_floor" not in d.reasons


def test_internal_daily_cap_and_day_rollover_keeps_peak():
    state = BrightFundedGuardState()
    decide(state, 1040, day="2026-12-21")
    d = decide(state, 1030, day="2026-12-21")  # daily loss 10 from start
    assert "brightfunded_internal_daily_loss_halt" in d.reasons
    # Next day: daily basis resets, peak/floor do not.
    d = decide(state, 1035, day="2026-12-22", risk=4.0)
    assert d.details["peak_equity"] == 1040
    assert d.details["trailing_floor"] == 980
    assert "brightfunded_internal_daily_loss_halt" not in d.reasons


def test_daily_low_does_not_regain_room_on_recovery():
    state = BrightFundedGuardState()
    decide(state, 1000)
    decide(state, 990)  # day low spends the whole internal daily budget
    d = decide(state, 999, risk=1.0)
    assert "brightfunded_internal_daily_loss_halt" in d.reasons


def test_one_position_and_risk_preferred_max():
    state = BrightFundedGuardState()
    d = decide(state, 1000, positions=1)
    assert "brightfunded_one_position_limit" in d.reasons
    capped = BrightFundedGuardState()
    capped.lock_daily_cap(20.0, trading_day="2026-12-21")
    d = decide(capped, 1000, risk=7.0)
    assert not d.would_block
    assert d.warnings == ("brightfunded_risk_above_preferred",)
    d = decide(BrightFundedGuardState(), 1000, risk=20.5)
    assert "brightfunded_risk_above_max" in d.reasons
    d = decide(BrightFundedGuardState(), 1000, risk=None)
    assert "brightfunded_proposed_risk_unknown" in d.reasons


def test_proposed_risk_must_fit_remaining_budgets():
    state = BrightFundedGuardState()
    decide(state, 1020, day="2026-12-21")
    # Peak drawdown 36 at 984: a $5 stop would reach $41 > $40 budget.
    d = decide(state, 984, risk=5.0)
    assert "brightfunded_risk_exceeds_total_budget" in d.reasons
    # Daily: locked $10 cap, low 994 spends 6; $5 more crosses $10.
    state = BrightFundedGuardState()
    state.lock_daily_cap(10.0, trading_day="2026-12-21")
    decide(state, 1000)
    d = decide(state, 994, risk=5.0)
    assert "brightfunded_risk_exceeds_daily_budget" in d.reasons


def test_near_floor_halt_and_warning():
    # Restored state: peak 1060 (floor locked 1000), equity near floor.
    state = BrightFundedGuardState(peak_equity=1060, trading_day="2026-12-21",
                                  day_start_equity=1015,
                                  day_low_equity=1015)
    d = decide(state, 1015, risk=1.0)
    assert "brightfunded_near_trailing_floor" not in d.reasons
    assert "brightfunded_approaching_trailing_floor" in d.warnings
    state = BrightFundedGuardState(peak_equity=1060, trading_day="2026-12-21",
                                  day_start_equity=1008,
                                  day_low_equity=1008)
    d = decide(state, 1008, risk=1.0)
    assert "brightfunded_near_trailing_floor" in d.reasons


def test_blind_equity_fails_closed_by_name_and_safe_actions_pass():
    state = BrightFundedGuardState()
    d = decide(state, None)
    assert d.would_block
    assert d.reasons == ("brightfunded_equity_unavailable",)
    d = decide(state, 1000, observed_at=NOW - timedelta(minutes=5))
    assert d.reasons == ("brightfunded_equity_stale",)
    d = decide(state, 1000, day=None)
    assert d.reasons == ("brightfunded_trading_day_unknown",)
    for action in ("close", "reduce", "cancel", "modify_sl_tp"):
        d = decide(BrightFundedGuardState(), 900, action=action)
        assert not d.would_block


def test_state_roundtrip_and_settings_validation():
    state = BrightFundedGuardState()
    decide(state, 1040)
    restored = BrightFundedGuardState.from_dict(state.as_dict())
    assert restored.peak_equity == 1040
    assert restored.day_start_equity == 1040
    with pytest.raises(ValueError):
        BrightFundedGuardSettings(mode="live").validate()
    with pytest.raises(ValueError):
        BrightFundedGuardSettings(internal_total_drawdown=61).validate()
    with pytest.raises(ValueError):
        BrightFundedGuardSettings(internal_daily_loss=31).validate()


def test_choose_daily_cap_flexible_5_10_15_20():
    best = dict(signal_quality_high=True, spread_r=0.02,
                volatility_normal=True, total_drawdown=2.0,
                costs_fully_known=True)
    assert choose_daily_cap(**best) == 20.0
    assert choose_daily_cap(**{**best, "costs_fully_known": False}) == 15.0
    assert choose_daily_cap(**{**best, "spread_r": 0.05,
                               "costs_fully_known": False}) == 10.0
    assert choose_daily_cap(**{**best, "spread_r": None,
                               "costs_fully_known": False}) == 10.0
    assert choose_daily_cap() == 5.0
    # Existing daily loss or total drawdown >= $20 forces base;
    # total drawdown $10-$20 caps the day at $10.
    assert choose_daily_cap(**best, daily_loss=1.0) == 5.0
    assert choose_daily_cap(**{**best, "total_drawdown": 20.0}) == 5.0
    assert choose_daily_cap(**{**best, "total_drawdown": 10.0}) == 10.0


def test_daily_cap_locked_for_day_and_base_by_default():
    state = BrightFundedGuardState()
    # No chosen cap: base $5, so $7 risk exceeds the daily budget.
    d = decide(state, 1000, risk=7.0)
    assert d.details["chosen_daily_cap"] == 5.0
    assert "brightfunded_risk_exceeds_daily_budget" in d.reasons
    state = BrightFundedGuardState()
    assert state.lock_daily_cap(15.0, trading_day="2026-12-21") == 15.0
    # Never raised later the same day.
    assert state.lock_daily_cap(20.0, trading_day="2026-12-21") == 15.0
    d = decide(state, 1000, risk=7.0)
    assert d.details["chosen_daily_cap"] == 15.0
    assert "brightfunded_risk_exceeds_daily_budget" not in d.reasons
    restored = BrightFundedGuardState.from_dict(state.as_dict())
    assert restored.chosen_daily_cap == 15.0
    with pytest.raises(ValueError):
        BrightFundedGuardState().lock_daily_cap(
            21.0, trading_day="2026-12-21")
