"""Unit tests for step-9 fractional slots + compounding sizing.

Integration-design §2/§3.2/§4/§5/§6, step 9: a position's risk is
split across fractional slots (a halved position counts 0.5
slots), and the size compounds on current equity with an
automatic reduction above 5% trailing drawdown. The 6% nominal
cap is computed and recorded on every decision but not enforced
as a clamp (the build note: the notional reading would clamp the
adopted 66.66-lot AUDUSD recommendation to 0.09 lots) -- the
tests pin the flag, not a clamp.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection
from core.state import AccountState, CanonicalState, MarketState, PositionState
from decision.candidate import TradeCandidate
from operations import position_sizing as ps
from operations.position_sizing import (
    SizingReasonCode,
    build_sizing_record,
    compute_size,
    ladder_multiplier,
    record_sizing,
    risk_multiplier,
    slot_breakdown,
    slot_weight,
    total_slots,
)
from persistence.db import bind_test_session
from persistence.repositories import SizingDecisionRepository
from risk.governor import RiskDecisionKind, RiskGovernor

# The FundedNext evaluator's AUDUSD numbers (the step-8 pass
# case): 66.66 lots risk $999.90 of the $1,000 1% target on
# $100,000 equity, SL 0.00015 = $15.00 per lot, price 0.65650,
# contract 100,000.
BASE = dict(
    account_id="35609990", symbol="AUDUSD",
    strategy_id="audusd:ict_liquidity_sweep_reversal:v1",
    equity=100000.0, peak=100120.69,
    sl_distance_usd_per_lot=15.0, price=0.65650,
    contract_size=100000.0)


def _pos(position_id, volume, initial_volume):
    return PositionState(
        position_id=position_id, symbol="XAUUSD",
        direction=TradeDirection.LONG, volume=volume,
        entry_price=2000.0, current_price=2000.0,
        initial_volume=initial_volume)


def _governor_with_slots(weights):
    """A governor whose open positions carry the given slot
    weights: weight 1.0 is a full position, 0.5 a halved one."""
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    s.upsert_market(MarketState(
        symbol="XAUUSD", bid=2000.0, ask=2000.5, spread=0.5,
        last_price=2000.25, last_tick_time=1.0, tick_size=0.01,
        tick_value=1.0, volume_min=0.01, volume_step=0.01,
        volume_max=100.0))
    for i, weight in enumerate(weights):
        volume = 0.1 * weight
        s.add_position(_pos(f"p{i}", volume, 0.1))
    return RiskGovernor(state_ref=s), s


def _candidate():
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol="XAUUSD",
        direction=TradeDirection.LONG, entry=2000.0, stop_loss=1990.0,
        take_profit=2020.0, size=0.1, risk_reward=2.0, confidence=0.8)


# ---------------------------------------------------------------------------
# (a) the drawdown ladder
# ---------------------------------------------------------------------------

def test_ladder_full_below_5pct():
    assert risk_multiplier(0.0) == 1.0
    assert risk_multiplier(0.0499) == 1.0


def test_ladder_half_at_5pct():
    assert risk_multiplier(0.05) == 0.5
    assert risk_multiplier(0.0699) == 0.5


def test_ladder_quarter_at_7pct():
    assert risk_multiplier(0.07) == 0.25
    assert risk_multiplier(0.0999) == 0.25


def test_ladder_zero_at_10pct():
    assert risk_multiplier(0.10) == 0.0
    assert risk_multiplier(0.15) == 0.0


def test_ladder_unknown_is_none_and_above_peak_is_full():
    assert risk_multiplier(None) is None
    # Equity above the peak is a negative drawdown: full risk.
    assert risk_multiplier(-0.01) == 1.0


def test_ladder_from_equity_and_peak():
    assert ladder_multiplier(100000.0, 100120.69) == 1.0
    assert ladder_multiplier(95000.0, 100000.0) == 0.5
    assert ladder_multiplier(93000.0, 100000.0) == 0.25
    assert ladder_multiplier(90000.0, 100000.0) == 0.0
    assert ladder_multiplier(None, 100000.0) is None
    assert ladder_multiplier(100000.0, None) is None
    assert ladder_multiplier(100000.0, 0.0) is None
    assert ladder_multiplier(0.0, 100000.0) is None


# ---------------------------------------------------------------------------
# (b) fractional slots
# ---------------------------------------------------------------------------

def test_full_position_counts_one_slot():
    assert slot_weight(_pos("p", 0.1, 0.1)) == 1.0


def test_halved_position_counts_half_slot():
    assert slot_weight(_pos("p", 0.05, 0.1)) == 0.5


def test_quartered_position_counts_quarter_slot():
    assert slot_weight(_pos("p", 0.025, 0.1)) == 0.25


def test_unknown_initial_volume_counts_full_slot():
    # initial_volume 0.0: a pre-step-9 position, or a first sight
    # after a partial -- fail-closed, a full slot.
    assert slot_weight(_pos("p", 0.05, 0.0)) == 1.0


def test_scaled_in_position_counts_one_slot():
    # Volume above the entry volume never counts more than one
    # slot: the cap bounds positions to manage, not dollars.
    assert slot_weight(_pos("p", 0.2, 0.1)) == 1.0


def test_zero_volume_counts_no_slots():
    assert slot_weight(_pos("p", 0.0, 0.1)) == 0.0


def test_total_slots_sums_positions():
    positions = [
        _pos("a", 0.1, 0.1), _pos("b", 0.1, 0.1),
        _pos("c", 0.05, 0.1), _pos("d", 0.05, 0.1),
    ]
    assert total_slots(positions) == 3.0
    assert total_slots([]) == 0.0


def test_slot_breakdown_carries_weights():
    breakdown = slot_breakdown([
        _pos("a", 0.05, 0.1), _pos("b", 0.1, 0.1)])
    assert breakdown == [
        {"position_id": "a", "symbol": "XAUUSD", "volume": 0.05,
         "initial_volume": 0.1, "weight": 0.5},
        {"position_id": "b", "symbol": "XAUUSD", "volume": 0.1,
         "initial_volume": 0.1, "weight": 1.0},
    ]


# ---------------------------------------------------------------------------
# (c) compounding sizing
# ---------------------------------------------------------------------------

def test_size_at_full_risk_matches_evaluator():
    # The step-8 pass case, sized by the step-9 sizer: 66.66
    # lots risk $999.90 of the $1,000 target. The size is floored
    # to the step, never rounded up to 66.67.
    decision = compute_size(**BASE)
    assert decision.ok is True
    assert decision.lots == 66.66
    assert decision.risk_usd == pytest.approx(999.90)
    assert decision.risk_multiplier == 1.0
    assert decision.trailing_dd_pct == pytest.approx(0.1205, abs=1e-4)
    assert decision.target_risk_usd == pytest.approx(1000.0)
    assert decision.mode == "measure"
    assert decision.codes() == ()


def test_equity_growth_sizes_larger():
    # Compounding: $150,000 of equity sizes 100.0 lots at the
    # same SL -- the profit reinvests.
    decision = compute_size(**{**BASE, "equity": 150000.0,
                               "peak": 150000.0})
    assert decision.ok is True
    assert decision.lots == 100.0
    assert decision.risk_usd == pytest.approx(1500.0)


def test_equity_fall_sizes_smaller():
    # $90,000 of equity (peak $90,000, no drawdown) sizes 60.0
    # lots -- the size shrinks with the equity.
    decision = compute_size(**{**BASE, "equity": 90000.0,
                               "peak": 90000.0})
    assert decision.ok is True
    assert decision.lots == 60.0
    assert decision.risk_usd == pytest.approx(900.0)


def test_ladder_halves_the_size_at_6pct_dd():
    decision = compute_size(**{**BASE, "equity": 94000.0,
                               "peak": 100000.0})
    assert decision.ok is True
    assert decision.risk_multiplier == 0.5
    assert decision.lots == 31.33
    assert decision.risk_usd == pytest.approx(469.95)
    assert decision.target_risk_usd == pytest.approx(470.0)


def test_ladder_quarters_the_size_at_8pct_dd():
    decision = compute_size(**{**BASE, "equity": 92000.0,
                               "peak": 100000.0})
    assert decision.ok is True
    assert decision.risk_multiplier == 0.25
    assert decision.lots == 15.33
    assert decision.risk_usd == pytest.approx(229.95)


def test_size_at_10pct_dd_refuses_with_dd_stop():
    decision = compute_size(**{**BASE, "equity": 90000.0,
                               "peak": 100000.0})
    assert decision.ok is False
    assert decision.lots == 0.0
    assert decision.risk_usd == 0.0
    assert decision.codes() == ("dd_stop",)


def test_risk_never_exceeds_1pct_cap():
    # A caller asking for 2% risk is refused, not sized: the
    # owner cap is a hard refusal, not a dial.
    decision = compute_size(**{**BASE, "risk_pct": 2.0})
    assert decision.ok is False
    assert decision.codes() == ("risk_pct_above_cap",)
    # Half a percent is allowed: a smaller risk is always safe.
    decision = compute_size(**{**BASE, "risk_pct": 0.5})
    assert decision.ok is True
    assert decision.lots == 33.33
    assert decision.risk_usd == pytest.approx(499.95)


def test_nominal_cap_is_recorded_not_enforced():
    # The 66.66-lot recommendation exceeds the 6% nominal cap
    # read notionally (0.0914 lots) -- and still sizes at 66.66:
    # the cap is flagged for the governance decision, not clamped
    # (the build note: a notional clamp would size $1.37 of risk).
    decision = compute_size(**BASE)
    assert decision.ok is True
    assert decision.lots == 66.66
    assert decision.nominal_cap_lots == pytest.approx(0.0914)
    assert decision.nominal_cap_exceeded is True
    assert decision.guard_values["nominal_cap_lots"] == pytest.approx(
        0.0914)
    # A caller asking for a nominal cap ABOVE the profile's 6%
    # is refused: the cap stands, nobody raises it through the
    # sizer.
    decision = compute_size(**{**BASE, "nominal_cap_pct": 10.0})
    assert decision.ok is False
    assert decision.codes() == ("nominal_cap_above_profile",)


def test_volume_max_binds_the_size():
    decision = compute_size(**{**BASE, "equity": 150000.0,
                               "peak": 150000.0, "volume_max": 50.0})
    assert decision.ok is True
    assert decision.lots == 50.0
    assert decision.risk_usd == pytest.approx(750.0)


def test_size_below_min_lot_refuses_instead_of_pushing_up():
    # A risk-sized size below volume_min is no trade at this
    # risk -- deliberately NOT pushed up to volume_min the way
    # RiskGovernor._normalize_volume pushes up, which would
    # exceed the risk budget.
    decision = compute_size(**{**BASE,
                               "sl_distance_usd_per_lot": 150000.0})
    assert decision.ok is False
    assert decision.codes() == ("below_min_lot",)
    assert decision.lots == 0.0


def test_unknown_inputs_refuse_with_named_codes():
    cases = [
        ({"equity": None}, "equity_unknown"),
        ({"peak": None}, "peak_unknown"),
        ({"sl_distance_usd_per_lot": None}, "risk_per_lot_unknown"),
        ({"price": None}, "price_unknown"),
        ({"contract_size": None}, "contract_size_unknown"),
        ({"sl_distance_usd_per_lot": 0.0}, "risk_per_lot_unknown"),
        ({"price": 0.0}, "price_unknown"),
    ]
    for overrides, code in cases:
        decision = compute_size(**{**BASE, **overrides})
        assert decision.ok is False, overrides
        assert code in decision.codes(), (overrides, decision.codes())
        assert decision.lots == 0.0
    # Everything unknown at once: every code is reported, not
    # just the first.
    decision = compute_size(
        account_id="x", symbol="AUDUSD", equity=None, peak=None,
        sl_distance_usd_per_lot=None, price=None, contract_size=None)
    assert set(decision.codes()) == {
        "equity_unknown", "peak_unknown", "risk_per_lot_unknown",
        "price_unknown", "contract_size_unknown"}


def test_unknown_mode_raises():
    with pytest.raises(ValueError):
        compute_size(**{**BASE, "mode": "bogus"})


def test_live_mode_is_recorded_not_applied_by_the_module():
    decision = compute_size(**{**BASE, "mode": "live"})
    assert decision.ok is True
    assert decision.mode == "live"
    assert decision.lots == 66.66


# ---------------------------------------------------------------------------
# (d) the governor counts slots, not positions
# ---------------------------------------------------------------------------

def test_governor_vetoes_five_full_positions():
    g, _ = _governor_with_slots([1.0] * 5)
    decision = g.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.VETOED
    assert "too many open positions" in decision.reason


def test_governor_approves_five_halved_positions():
    # Five halved positions use 2.5 of the 5 slots: capacity is
    # freed while the operational cap still bounds the total.
    g, _ = _governor_with_slots([0.5] * 5)
    decision = g.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.APPROVED


def test_governor_vetoes_ten_halved_positions():
    # Ten halved positions use exactly 5.0 slots: the cap binds.
    g, _ = _governor_with_slots([0.5] * 10)
    decision = g.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.VETOED
    assert "too many open positions" in decision.reason


def test_governor_approves_nine_halved_positions():
    g, _ = _governor_with_slots([0.5] * 9)
    decision = g.veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.APPROVED


def test_governor_detail_carries_slots():
    g, _ = _governor_with_slots([1.0, 0.5, 0.5])
    check = g._check_open_positions({"max_open_positions": 5}, [])
    assert check["passed"] is True
    assert check["detail"]["open"] == 3
    assert check["detail"]["slots_used"] == 2.0
    assert check["detail"]["max"] == 5
    assert [row["weight"] for row in
            check["detail"]["slot_weights"]] == [1.0, 0.5, 0.5]
    reasons: list = []
    check = g._check_open_positions({"max_open_positions": 2}, reasons)
    assert check["passed"] is False
    assert "too many open positions (3 positions, 2 slots used; " \
        "max 2 slots)" in reasons


def test_governor_counts_unknown_initial_volume_as_full_slot():
    # Positions whose entry volume is unknown count full slots:
    # five of them veto, exactly like five full positions.
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    s.upsert_market(MarketState(
        symbol="XAUUSD", bid=2000.0, ask=2000.5, spread=0.5,
        last_price=2000.25, last_tick_time=1.0, tick_size=0.01,
        tick_value=1.0, volume_min=0.01, volume_step=0.01,
        volume_max=100.0))
    for i in range(5):
        # initial_volume defaults to 0.0: unknown.
        s.add_position(PositionState(
            position_id=f"p{i}", symbol="XAUUSD",
            direction=TradeDirection.LONG, volume=0.05,
            entry_price=2000.0, current_price=2000.0))
    decision = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert decision.kind == RiskDecisionKind.VETOED
    assert "too many open positions" in decision.reason


# ---------------------------------------------------------------------------
# (e) the record, persisted
# ---------------------------------------------------------------------------

def test_record_is_complete_by_construction():
    decision = compute_size(**BASE, decided_at=1796100000.0,
                            sizing_id="sizing-1")
    record = build_sizing_record(decision)
    assert record["sizing_id"] == "sizing-1"
    assert record["account_id"] == "35609990"
    assert record["day"] == "2026-12-01"
    assert record["symbol"] == "AUDUSD"
    assert record["mode"] == "measure"
    assert record["verdict"] == "sized"
    assert record["lots"] == 66.66
    assert record["risk_usd"] == pytest.approx(999.90)
    assert record["risk_multiplier"] == 1.0
    assert record["nominal_cap_lots"] == pytest.approx(0.0914)
    assert record["nominal_cap_exceeded"] is True
    assert record["equity"] == 100000.0
    assert record["equity_peak"] == 100120.69
    assert record["reason_codes"] == []
    assert record["guard_values"]["target_risk_usd"] == pytest.approx(
        1000.0)
    assert record["source"] == "position_sizing"


def test_refused_record_carries_reasons_and_guards():
    decision = compute_size(**{**BASE, "equity": 90000.0,
                               "peak": 100000.0})
    record = build_sizing_record(decision)
    assert record["verdict"] == "refused"
    assert record["reason_codes"] == ["dd_stop"]
    assert record["lots"] == 0.0
    assert record["risk_multiplier"] == 0.0
    assert record["guard_values"]["trailing_dd_pct"] == pytest.approx(
        10.0)


def test_record_round_trip_through_repository():
    session = bind_test_session()
    repo = SizingDecisionRepository(session)
    decision = compute_size(**BASE, decided_at=1796100000.0)
    record = build_sizing_record(decision)
    repo.save_sizing(record)
    back = repo.get_sizing(record["sizing_id"])
    assert back is not None
    assert back["verdict"] == "sized"
    assert back["lots"] == 66.66
    assert back["account_id"] == "35609990"
    assert back["nominal_cap_exceeded"] is True
    assert back["guard_values"]["target_risk_usd"] == pytest.approx(
        1000.0)
    rows = repo.list_for_account("35609990")
    assert len(rows) == 1
    assert rows[0]["sizing_id"] == record["sizing_id"]
    assert repo.get_sizing("no-such-id") is None
    assert repo.list_for_account("other-account") == []


def test_record_sizing_is_fail_closed_on_persistence_failure():
    class BadSession:
        def merge(self, *args, **kwargs):
            raise RuntimeError("boom")

        def commit(self):
            raise RuntimeError("boom")

    record = build_sizing_record(compute_size(**BASE))
    assert record_sizing(record, session=BadSession()) is False


def test_save_sizing_requires_sizing_id():
    session = bind_test_session()
    with pytest.raises(ValueError):
        SizingDecisionRepository(session).save_sizing(
            {"verdict": "sized"})


def test_reason_code_coerce_unknown_is_unspecified():
    assert SizingReasonCode.coerce("nope") == (
        SizingReasonCode.UNSPECIFIED)
    assert SizingReasonCode.coerce("") == (
        SizingReasonCode.UNSPECIFIED)
    assert SizingReasonCode.coerce("dd_stop") == (
        SizingReasonCode.DD_STOP)


# ---------------------------------------------------------------------------
# (f) the CLI
# ---------------------------------------------------------------------------

def _cli_argv(**overrides):
    argv = [
        "--account-id", "35609990", "--symbol", "AUDUSD",
        "--strategy-id",
        "audusd:ict_liquidity_sweep_reversal:v1",
        "--equity", "100000", "--peak", "100120.69",
        "--sl-distance-usd-per-lot", "15.0",
        "--price", "0.65650", "--contract-size", "100000",
        "--no-record",
    ]
    for key, value in overrides.items():
        argv += [f"--{key}", str(value)]
    return argv


def test_cli_sized_exits_0(capsys):
    assert ps.main(_cli_argv()) == 0
    out = capsys.readouterr().out
    assert "SIZED 66.66 lots" in out
    assert "risk $999.90" in out
    assert "multiplier 1.0" in out
    assert "nominal cap" in out


def test_cli_refused_exits_2(capsys):
    argv = _cli_argv(**{"equity": 90000, "peak": 100000})
    assert ps.main(argv) == 2
    assert "REFUSED: dd_stop" in capsys.readouterr().out


def test_cli_json_format(capsys):
    argv = _cli_argv(**{"format": "json"})
    assert ps.main(argv) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "sized"
    assert payload["lots"] == 66.66
    assert payload["recorded"] is None


def test_cli_records_by_default(monkeypatch):
    calls = []

    def fake_record(row, session=None):
        calls.append(row)
        return True

    monkeypatch.setattr(ps, "record_sizing", fake_record)
    argv = [a for a in _cli_argv() if a != "--no-record"]
    assert ps.main(argv) == 0
    assert len(calls) == 1
    assert calls[0]["verdict"] == "sized"
    assert calls[0]["account_id"] == "35609990"
    assert calls[0]["lots"] == 66.66


def test_cli_from_ledger_missing_row_exits_2(capsys, monkeypatch):
    def no_row(account_id, day):
        return None, None

    monkeypatch.setattr(ps, "_ledger_equity_peak", no_row)
    argv = [
        "--account-id", "35609990", "--symbol", "AUDUSD",
        "--from-ledger",
        "--sl-distance-usd-per-lot", "15.0",
        "--price", "0.65650", "--contract-size", "100000",
        "--no-record",
    ]
    assert ps.main(argv) == 2
    assert "no growth-ledger row" in capsys.readouterr().err
