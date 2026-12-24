"""P2 three-price close measurement + rejection capture (2026-12-24).

Sign convention adverse-positive for long/short x SL/TP, gap vs
slippage separation, missing market price named unmeasurable with
total still computable, manager class separate, manual excluded
named, unknown retcode preserved, venue/governor/validation/
transport rejection classes distinct, original-vs-final trigger
through a modification, the activation gate (no retroactive
record for a position never observed under P2), and
measurement-write failure never
propagating into the execution path. Measurement only:
live_effect none everywhere, no counterfactual computed.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.close_measurement import (  # noqa: E402
    build_close_measurement, build_rejection_record,
    classify_close_class, decompose_close, first_observed_crossing,
    load_trigger_state, record_close_measurement,
    record_close_measurement_best_effort, record_order_rejection,
    retcode_name, upsert_trigger_state)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_trades import (  # noqa: E402
    CloseMeasurementRecord, OrderRejectionRecord,
    PositionTriggerStateRecord)

BASE = 1767225600.0


@pytest.fixture()
def session():
    s = bind_test_session()
    for model in (CloseMeasurementRecord, OrderRejectionRecord,
                  PositionTriggerStateRecord):
        s.query(model).delete()
    s.commit()
    yield s
    for model in (CloseMeasurementRecord, OrderRejectionRecord,
                  PositionTriggerStateRecord):
        s.query(model).delete()
    s.commit()
    s.close()


def _crossing(kind, market, trigger):
    return {
        "trigger_kind": kind, "trigger_price": trigger,
        "market_price": market,
        "market_side": "bid", "bid": market, "ask": market + 0.1,
        "tick_time_raw": BASE + 3600,
        "tick_clock_source": "venue_server_raw",
        "observed_at": BASE, "observed_at_clock_source": "host_utc",
        "observation_source": "sync_market_poll",
    }


# ------------------------------------------------------------------
# Sign convention: long/short x SL/TP, adverse-positive
# ------------------------------------------------------------------

def test_long_sl_gap_and_slippage_adverse_positive():
    # Long SL at 100, first observed bid 99.5, fill 99.4.
    out = decompose_close(position_side="long", trigger_final=100.0,
                          market_price=99.5, fill_price=99.4,
                          risk_distance=2.0)
    assert out["gap"]["price"] == pytest.approx(0.5)
    assert out["slippage"]["price"] == pytest.approx(0.1)
    assert out["total"]["price"] == pytest.approx(0.6)
    assert out["gap"]["price"] + out["slippage"]["price"] == \
        pytest.approx(out["total"]["price"])
    assert out["total"]["bps"] == pytest.approx(60.0)
    assert out["total"]["r"] == pytest.approx(0.3)


def test_long_tp_fill_beyond_target_is_favourable_negative():
    out = decompose_close(position_side="long", trigger_final=110.0,
                          market_price=110.2, fill_price=110.3,
                          risk_distance=2.0)
    assert out["gap"]["price"] == pytest.approx(-0.2)
    assert out["slippage"]["price"] == pytest.approx(-0.1)
    assert out["total"]["price"] == pytest.approx(-0.3)


def test_short_sl_gap_and_slippage_adverse_positive():
    # Short SL at 100 (above entry), first observed ask 100.5,
    # fill 100.6: both components adverse.
    out = decompose_close(position_side="short", trigger_final=100.0,
                          market_price=100.5, fill_price=100.6,
                          risk_distance=2.0)
    assert out["gap"]["price"] == pytest.approx(0.5)
    assert out["slippage"]["price"] == pytest.approx(0.1)
    assert out["total"]["price"] == pytest.approx(0.6)


def test_short_tp_fill_beyond_target_is_favourable_negative():
    out = decompose_close(position_side="short", trigger_final=90.0,
                          market_price=89.8, fill_price=89.7,
                          risk_distance=2.0)
    assert out["gap"]["price"] == pytest.approx(-0.2)
    assert out["slippage"]["price"] == pytest.approx(-0.1)
    assert out["total"]["price"] == pytest.approx(-0.3)


def test_measured_zero_is_named_not_assumed():
    out = decompose_close(position_side="long", trigger_final=100.0,
                          market_price=100.0, fill_price=100.0,
                          risk_distance=2.0)
    assert out["gap"]["status"] == "measured_zero"
    assert out["total"]["price"] == 0.0


def test_missing_market_price_named_total_still_computable():
    out = decompose_close(position_side="long", trigger_final=100.0,
                          market_price=None, fill_price=99.4,
                          risk_distance=2.0)
    assert out["gap"]["status"] == \
        "unmeasurable:first_observed_crossing"
    assert out["slippage"]["status"] == \
        "unmeasurable:first_observed_crossing"
    assert out["gap"]["price"] is None
    assert out["total"]["price"] == pytest.approx(0.6)
    assert out["total"]["status"] == "measured"


def test_missing_risk_distance_r_unmeasurable_bps_measured():
    out = decompose_close(position_side="long", trigger_final=100.0,
                          market_price=99.5, fill_price=99.4,
                          risk_distance=None)
    assert out["total"]["r"] is None
    assert out["total"]["r_status"] == "unmeasurable:risk_distance"
    assert out["total"]["bps"] == pytest.approx(60.0)


# ------------------------------------------------------------------
# First observed crossing: correct side of the book
# ------------------------------------------------------------------

def test_crossing_long_uses_bid_short_uses_ask():
    # Long SL 100: bid through it crosses even if ask has not.
    hit = first_observed_crossing(position_side="long", sl=100.0,
                                  tp=110.0, bid=99.9, ask=100.1)
    assert hit["trigger_kind"] == "sl"
    assert hit["market_price"] == 99.9
    assert hit["market_side"] == "bid"
    # Short SL 100: bid through it does NOT cross; ask must.
    assert first_observed_crossing(position_side="short", sl=100.0,
                                   tp=90.0, bid=99.9,
                                   ask=100.1)["trigger_kind"] == "sl"
    assert first_observed_crossing(position_side="short", sl=101.0,
                                   tp=90.0, bid=100.5,
                                   ask=100.7) is None
    # Long TP on bid, short TP on ask.
    assert first_observed_crossing(
        position_side="long", sl=90.0, tp=110.0, bid=110.0,
        ask=110.2)["trigger_kind"] == "tp"
    assert first_observed_crossing(
        position_side="short", sl=110.0, tp=90.0, bid=89.8,
        ask=90.0)["trigger_kind"] == "tp"


# ------------------------------------------------------------------
# Close classes and full records
# ------------------------------------------------------------------

def test_close_class_from_raw_code_authoritative():
    assert classify_close_class(4) == "server_sl"
    assert classify_close_class(5) == "server_tp"
    assert classify_close_class(3) == "manager_expert"
    assert classify_close_class(0) == "manual_client"
    assert classify_close_class(1) == "manual_mobile"
    assert classify_close_class(2) == "manual_web"
    assert classify_close_class(6) == "venue_so"
    assert classify_close_class(7) == "venue_rollover"
    assert classify_close_class(99) == "unknown_reason"
    assert classify_close_class(None, None) == "unknown_reason"
    # Raw wins over a (possibly legacy inverted) label.
    assert classify_close_class(4, "so") == "server_sl"


def test_server_sl_record_three_prices_and_clocks():
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d1",
        venue_position_ref="p1", position_side="long",
        close_reason_raw=4, trigger_original=98.0,
        trigger_final=100.0, trigger_original_at=BASE - 3600,
        trigger_original_clock_source="host_utc",
        modifications=[{"field": "sl", "before": 98.0, "after": 100.0,
                        "observed_at": BASE - 60,
                        "observed_at_clock_source": "host_utc",
                        "source": "manager_modify_position"}],
        crossing=_crossing("sl", 99.5, 100.0),
        fill_price=99.4, fill_at=BASE,
        fill_clock_source="venue_server_converted_utc",
        venue_time_raw=BASE + 3600, qty=0.1, fee=0.0, swap=-0.5,
        risk_distance=2.0)
    assert rec["close_class"] == "server_sl"
    assert rec["close_reason_raw"] == 4
    assert rec["close_reason"] == "sl"
    assert rec["live_effect"] == "none"
    assert rec["prices"]["trigger_original"] == 98.0
    assert rec["prices"]["trigger_final"] == 100.0
    market = rec["prices"]["market_at_trigger"]
    assert market["basis"] == "first_observed_crossing"
    assert "unobservable" in market["note"]
    assert market["tick_clock_source"] == "venue_server_raw"
    assert rec["components"]["total"]["price"] == pytest.approx(0.6)
    assert rec["unmeasurable"] == []
    assert rec["modifications"][0]["source"] == \
        "manager_modify_position"


def test_server_tp_without_crossing_b_unmeasurable_named():
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d2",
        position_side="short", close_reason_raw=5,
        trigger_original=90.0, trigger_final=90.0, crossing=None,
        fill_price=89.7, risk_distance=2.0)
    assert rec["close_class"] == "server_tp"
    assert "first_observed_crossing_unmeasurable" in rec["unmeasurable"]
    assert rec["components"]["gap"]["price"] is None
    # Total vs final trigger still measured (favourable negative).
    assert rec["components"]["total"]["price"] == pytest.approx(-0.3)


def test_crossing_kind_mismatch_not_used_as_market_price():
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d3",
        position_side="long", close_reason_raw=4,
        trigger_original=100.0, trigger_final=100.0,
        crossing=_crossing("tp", 110.0, 110.0),
        fill_price=99.4, risk_distance=2.0)
    assert "first_observed_crossing_trigger_kind_mismatch" in \
        rec["unmeasurable"]
    assert rec["components"]["gap"]["price"] is None


def test_manager_close_reverse_entry_measurement():
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d4",
        position_side="long", close_reason_raw=3,
        manager_decision={
            "condition_price": 105.0, "arrival_price": 104.8,
            "arrival_side": "bid", "bid": 104.8, "ask": 104.9,
            "tick_time_raw": BASE + 3600, "decision_at": BASE,
            "requested_qty": 0.05},
        fill_price=104.7, risk_distance=2.0)
    assert rec["close_class"] == "manager_expert"
    # gap = decision delay (arrival vs condition), adverse +0.2;
    # slippage = fill vs arrival +0.1; total +0.3.
    assert rec["components"]["gap"]["price"] == pytest.approx(0.2)
    assert rec["components"]["slippage"]["price"] == pytest.approx(0.1)
    assert rec["components"]["total"]["price"] == pytest.approx(0.3)
    assert rec["prices"]["market_at_trigger"]["basis"] == \
        "manager_decision_arrival"


def test_manager_without_condition_price_gap_unmeasurable():
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d5",
        position_side="long", close_reason_raw=3,
        manager_decision={"arrival_price": 104.8,
                          "arrival_side": "bid"},
        fill_price=104.7, risk_distance=2.0)
    assert "manager_condition_price_unmeasurable" in rec["unmeasurable"]
    assert rec["components"]["gap"]["price"] is None
    assert rec["components"]["slippage"]["price"] == pytest.approx(0.1)


def test_manual_close_excluded_counted_never_decomposed():
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d6",
        position_side="long", close_reason_raw=0,
        trigger_original=100.0, trigger_final=100.0,
        fill_price=101.0, risk_distance=2.0)
    assert rec["close_class"] == "manual_client"
    assert rec["excluded_from_engine_measurement"] is True
    assert rec["components"] is None
    assert rec["prices"] is None
    assert rec["unmeasurable"] == [
        "manual_excluded_from_engine_measurement"]


def test_unknown_and_venue_classes_stay_in_denominator():
    unknown = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d7",
        position_side="long", close_reason_raw=99,
        fill_price=99.0)
    assert unknown["close_class"] == "unknown_reason"
    assert unknown["close_reason"] == "unknown_99"
    assert unknown["components"] is None
    assert "unknown_close_reason" in unknown["unmeasurable"]
    so = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d8",
        position_side="long", close_reason_raw=6, fill_price=95.0)
    assert so["close_class"] == "venue_so"
    assert so["exceptional"] is True
    assert "venue_close_no_sealed_trigger" in so["unmeasurable"]


# ------------------------------------------------------------------
# Rejection capture
# ------------------------------------------------------------------

def test_retcode_names_and_unknown_preserved():
    assert retcode_name(10016) == "invalid_stops"
    assert retcode_name(10018) == "market_closed"
    assert retcode_name(10999) == "unknown_10999"
    assert retcode_name(None) is None


def test_rejection_classes_distinct_and_snapshot_sealed():
    venue = build_rejection_record(
        account_id="acct-1", rejection_class="venue_rejection",
        symbol="BTCUSD", side="buy", volume=0.1,
        requested_price=100.0, deviation=20, filling_mode=1,
        sealed_stop=98.0, sealed_target=104.0, retcode=10016,
        broker_comment="Invalid stops", arrival_bid=99.9,
        arrival_ask=100.1, arrival_tick_time_raw=BASE + 3600,
        candidate_id="cand-1")
    assert venue["retcode_raw"] == 10016
    assert venue["retcode_name"] == "invalid_stops"
    assert venue["broker_comment"] == "Invalid stops"
    assert venue["request_snapshot"]["sealed_stop"] == 98.0
    assert venue["counterfactual_status"].startswith("not_computed")
    assert venue["live_effect"] == "none"

    governor = build_rejection_record(
        account_id="acct-1", rejection_class="governor_veto",
        symbol="BTCUSD", reason_code="local_hard_gate")
    assert governor["rejection_class"] == "governor_veto"
    assert governor["retcode_raw"] is None
    assert governor["retcode_status"] == \
        "unmeasurable:no_venue_answer"

    validation = build_rejection_record(
        account_id="acct-1", rejection_class="pre_send_validation",
        symbol="NOPE", reason_code="unknown_symbol")
    transport = build_rejection_record(
        account_id="acct-1", rejection_class="transport_unreachable",
        symbol="BTCUSD", reason_code="not_connected")
    classes = {venue["rejection_class"], governor["rejection_class"],
               validation["rejection_class"],
               transport["rejection_class"]}
    assert len(classes) == 4


# ------------------------------------------------------------------
# Storage: idempotent, per-account, trigger chain
# ------------------------------------------------------------------

def _seed_trigger_state(session, account_id, ref,
                        basis="sealed_at_entry"):
    return upsert_trigger_state(
        session, account_id=account_id, venue_position_ref=ref,
        update={"symbol": "BTCUSD", "position_side": "long",
                "original_sl": 98.0, "original_tp": 104.0,
                "original_basis": basis, "sealed_at": BASE,
                "entry_reference_price": 100.0,
                "risk_distance_original": 2.0,
                "final_sl": 98.0, "final_tp": 104.0})


def test_close_measurement_store_idempotent_per_account(session):
    _seed_trigger_state(session, "acct-1", "p1")
    _seed_trigger_state(session, "acct-2", "p1")
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d1",
        venue_position_ref="p1",
        position_side="long", close_reason_raw=4,
        trigger_original=100.0, trigger_final=100.0,
        crossing=_crossing("sl", 99.5, 100.0), fill_price=99.4,
        risk_distance=2.0)
    assert record_close_measurement(session, rec)["created"] is True
    # Same deal again: first stands, never overwritten.
    assert record_close_measurement(session, rec)["created"] is False
    # Same venue deal ref on another account is a different record:
    # accounts are never combined.
    other = dict(rec, account_id="acct-2")
    assert record_close_measurement(session, other)["created"] is True
    assert session.query(CloseMeasurementRecord).count() == 2


# ------------------------------------------------------------------
# Activation gate: no retroactive record for a position never
# observed under P2 (2026-12-24 deviation: 662 rows backfilled by
# worker-startup deal sync before this gate existed)
# ------------------------------------------------------------------

_GATE_CODE = ("close_measurement_skipped_no_trigger_state_"
              "observed_under_p2")


def test_historical_first_sync_close_without_trigger_state_skipped(session):
    # Exit deal first synced long after its fill; the position was
    # never sealed, first-observed or manager-stamped under P2.
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d-hist",
        venue_position_ref="p-hist",
        position_side="long", close_reason_raw=4,
        fill_price=99.4, fill_at=BASE - 8 * 86400,
        fill_clock_source="venue_server_converted_utc")
    out = record_close_measurement(session, rec)
    assert out["created"] is False
    assert out["code"] == _GATE_CODE
    assert out["live_effect"] == "none"
    assert session.query(CloseMeasurementRecord).count() == 0
    # Re-sync of the same historical deal skips by the same name:
    # the skip is idempotent, never a delayed backfill.
    assert record_close_measurement(session, rec)["code"] == _GATE_CODE
    assert session.query(CloseMeasurementRecord).count() == 0
    # A deal with no position ref at all is unjoinable: same gate.
    orphan = dict(rec, venue_deal_ref="d-orphan",
                  venue_position_ref="")
    assert record_close_measurement(session, orphan)["code"] == \
        _GATE_CODE
    assert session.query(CloseMeasurementRecord).count() == 0


def test_sealed_and_first_observed_trigger_state_closes_recorded(session):
    for ref, basis in (("p-sealed", "sealed_at_entry"),
                       ("p-observed", "first_observed_not_sealed")):
        _seed_trigger_state(session, "acct-1", ref, basis=basis)
        rec = build_close_measurement(
            account_id="acct-1", symbol="BTCUSD",
            venue_deal_ref=f"d-{ref}", venue_position_ref=ref,
            position_side="long", close_reason_raw=4,
            trigger_original=98.0, trigger_final=98.0,
            fill_price=97.9, fill_at=BASE + 3600,
            fill_clock_source="venue_server_converted_utc",
            risk_distance=2.0)
        out = record_close_measurement(session, rec)
        assert out["created"] is True, (ref, out)
    assert session.query(CloseMeasurementRecord).count() == 2


def test_downtime_close_with_persisted_trigger_state_recorded(session):
    # Position observed open before shutdown: its trigger state is
    # persisted, so a close that fills during downtime and is
    # first synced at restart still records. The gate keys on
    # observation under P2, not on fill recency.
    _seed_trigger_state(session, "acct-1", "p-down",
                        basis="first_observed_not_sealed")
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d-down",
        venue_position_ref="p-down",
        position_side="long", close_reason_raw=4,
        trigger_original=98.0, trigger_final=98.0,
        fill_price=97.9, fill_at=BASE - 3 * 86400,
        fill_clock_source="venue_server_converted_utc",
        risk_distance=2.0)
    assert record_close_measurement(session, rec)["created"] is True
    # The same old fill WITHOUT a persisted state (opened and
    # closed entirely while the worker was down, never observed)
    # is skipped by name: unmeasurable by construction.
    unseen = dict(rec, venue_deal_ref="d-unseen",
                  venue_position_ref="p-unseen")
    out = record_close_measurement(session, unseen)
    assert out["created"] is False
    assert out["code"] == _GATE_CODE
    assert session.query(CloseMeasurementRecord).count() == 1


def test_manual_close_gate_observed_counted_historical_skipped(session):
    # Historical manual first-sync: skipped by the gate like any
    # other backfill, never decomposed or reattributed.
    hist = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d-mhist",
        venue_position_ref="p-mhist",
        position_side="long", close_reason_raw=0, fill_price=99.4)
    out = record_close_measurement(session, hist)
    assert out["created"] is False
    assert out["code"] == _GATE_CODE
    # Manual close of a position observed open under P2: stored as
    # the named exclusion record, exactly as before the gate.
    _seed_trigger_state(session, "acct-1", "p-manual",
                        basis="first_observed_not_sealed")
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d-manual",
        venue_position_ref="p-manual",
        position_side="long", close_reason_raw=0, fill_price=99.4)
    assert rec["excluded_from_engine_measurement"] is True
    assert record_close_measurement(session, rec)["created"] is True
    assert session.query(CloseMeasurementRecord).count() == 1


def test_rejection_store_idempotent(session):
    rec = build_rejection_record(
        account_id="acct-1", rejection_class="venue_rejection",
        symbol="BTCUSD", retcode=10999, attempt_id="att-1")
    assert rec["retcode_name"] == "unknown_10999"
    assert record_order_rejection(session, rec)["created"] is True
    assert record_order_rejection(session, rec)["created"] is False
    row = session.query(OrderRejectionRecord).one()
    assert row.retcode_raw == 10999
    assert row.rejection_class == "venue_rejection"


def test_trigger_state_original_write_once_modification_chain(session):
    state = upsert_trigger_state(
        session, account_id="acct-1", venue_position_ref="p1",
        update={"symbol": "BTCUSD", "position_side": "long",
                "original_sl": 98.0, "original_tp": 104.0,
                "original_basis": "sealed_at_entry",
                "sealed_at": BASE, "entry_reference_price": 100.0,
                "risk_distance_original": 2.0,
                "final_sl": 98.0, "final_tp": 104.0})
    assert state["original_sl"] == 98.0
    # Breakeven move: final changes, original stands, event appended.
    state = upsert_trigger_state(
        session, account_id="acct-1", venue_position_ref="p1",
        update={"final_sl": 100.0, "final_tp": 104.0,
                "modifications": [{
                    "field": "sl", "before": 98.0, "after": 100.0,
                    "observed_at": BASE + 60,
                    "observed_at_clock_source": "host_utc",
                    "source": "manager_modify_position"}]})
    assert state["original_sl"] == 98.0
    assert state["final_sl"] == 100.0
    assert len(state["modifications"]) == 1
    # A later first-observed write cannot rewrite the sealed original.
    state = upsert_trigger_state(
        session, account_id="acct-1", venue_position_ref="p1",
        update={"original_sl": 100.0,
                "original_basis": "first_observed_not_sealed",
                "final_sl": 100.0})
    assert state["original_sl"] == 98.0
    assert state["original_basis"] == "sealed_at_entry"
    loaded = load_trigger_state(
        session, account_id="acct-1", venue_position_ref="p1")
    assert loaded["risk_distance_original"] == 2.0
    # Another account's same position ref is separate.
    assert load_trigger_state(
        session, account_id="acct-2", venue_position_ref="p1") is None


def test_trigger_state_first_observed_basis_named(session):
    state = upsert_trigger_state(
        session, account_id="acct-1", venue_position_ref="p9",
        update={"symbol": "BTCUSD", "position_side": "short",
                "original_sl": 102.0, "original_tp": 96.0,
                "original_basis": "first_observed_not_sealed",
                "final_sl": 102.0, "final_tp": 96.0})
    assert state["original_basis"] == "first_observed_not_sealed"
    assert state["risk_distance_original"] is None


# ------------------------------------------------------------------
# Failure isolation: measurement never reaches the execution path
# ------------------------------------------------------------------

def test_best_effort_write_failure_is_named_and_swallowed(monkeypatch):
    import persistence.db as db_mod

    def _boom():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(db_mod, "make_live_session", _boom)
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d1",
        position_side="long", close_reason_raw=4,
        trigger_original=100.0, trigger_final=100.0,
        fill_price=99.4, risk_distance=2.0)
    out = record_close_measurement_best_effort(rec, enabled=True)
    assert out["created"] is False
    assert out["code"].startswith("measurement_write_failed:")
    assert out["live_effect"] == "none"
    # Flag off touches nothing at all.
    out = record_close_measurement_best_effort(rec, enabled=False)
    assert out["code"] == "measurement_disabled"


def test_adapter_rejection_hook_failure_does_not_raise(monkeypatch):
    """The adapter hook swallows measurement failure by name."""
    import execution.mt5_adapter as adapter_mod
    from operations import close_measurement as cm

    adapter = adapter_mod.MT5Adapter.__new__(adapter_mod.MT5Adapter)
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    monkeypatch.setattr(adapter, "_scoped_account_id",
                        lambda: "acct-1", raising=False)

    def _boom(*args, **kwargs):
        raise RuntimeError("store exploded")

    monkeypatch.setattr(cm, "record_order_rejection_best_effort", _boom)
    # Must return None, not raise into the refusal path.
    assert adapter._p2_record_rejection(
        "venue_rejection", action="entry", symbol="BTCUSD",
        retcode=10016) is None
    # Crossing observation with no open positions is a no-op.
    tick = type("T", (), {"bid": 99.0, "ask": 99.1, "time": BASE})()
    assert adapter._p2_observe_crossings("BTCUSD", tick) is None


def test_crossing_of_moved_trigger_is_stale_not_market_price():
    crossing = _crossing("sl", 99.5, 100.0)
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d9",
        position_side="long", close_reason_raw=4,
        trigger_original=100.0, trigger_final=98.0,
        crossing=crossing, fill_price=97.9, risk_distance=2.0)
    assert "first_observed_crossing_stale_trigger_moved" in \
        rec["unmeasurable"]
    assert rec["components"]["gap"]["price"] is None
    assert rec["components"]["total"]["price"] == pytest.approx(0.1)


# ------------------------------------------------------------------
# Manager tp2 condition price (2026-12-24): sealed at decision,
# gap measurable; absent stays named-unmeasurable; per-decision
# records append, identical re-seal dedupes.
# ------------------------------------------------------------------

def test_manager_tp2_sealed_gap_measurable_short_sign_and_r():
    # Short ladder tp2 at 95, decision arrival ask 94.8 (price ran
    # 0.2 past the level before dispatch: favourable, negative
    # adverse), fill 94.9 (0.1 adverse vs arrival).
    rec = build_close_measurement(
        account_id="acct-1", symbol="BTCUSD", venue_deal_ref="d10",
        position_side="short", close_reason_raw=3,
        manager_decision={
            "condition_price": 95.0,
            "condition_source": "ladder_tp2:swing_low",
            "tp2_price": 95.0, "tp2_source": "ladder_tp2:swing_low",
            "arrival_price": 94.8, "arrival_side": "ask",
            "bid": 94.7, "ask": 94.8,
            "tick_time_raw": BASE + 3600, "decision_at": BASE,
            "decision_clock_source": "host_utc",
            "requested_qty": 0.05},
        fill_price=94.9, risk_distance=2.0)
    assert rec["close_class"] == "manager_expert"
    assert rec["components"]["gap"]["price"] == pytest.approx(-0.2)
    assert rec["components"]["gap"]["r"] == pytest.approx(-0.1)
    assert rec["components"]["slippage"]["price"] == pytest.approx(0.1)
    assert rec["components"]["total"]["price"] == pytest.approx(-0.1)
    assert "manager_condition_price_unmeasurable" not in \
        rec["unmeasurable"]
    block = rec["prices"]["market_at_trigger"]
    assert block["condition_price"] == 95.0
    assert block["tp2_price"] == 95.0
    assert block["tp2_source"] == "ladder_tp2:swing_low"
    assert block["condition_source"] == "ladder_tp2:swing_low"


def test_manager_decisions_per_decision_append_identical_dedupes(session):
    stamp1 = {"action": "partial_close", "condition_price": 105.0,
              "condition_source": "ladder_tp2:swing_high",
              "tp2_price": 105.0, "tp2_source": "ladder_tp2:swing_high",
              "arrival_price": 104.8, "decision_at": BASE,
              "decision_clock_source": "host_utc",
              "requested_qty": 0.05}
    state = upsert_trigger_state(
        session, account_id="acct-1", venue_position_ref="p2",
        update={"symbol": "BTCUSD", "position_side": "long",
                "manager_decisions": [stamp1]})
    assert len(state["manager_decisions"]) == 1
    # Identical re-seal (retry/duplicate hook) does not duplicate.
    state = upsert_trigger_state(
        session, account_id="acct-1", venue_position_ref="p2",
        update={"manager_decisions": [dict(stamp1)]})
    assert len(state["manager_decisions"]) == 1
    # A second partial is its own per-decision record; the deal
    # build reads the latest stamp.
    stamp2 = dict(stamp1, arrival_price=106.1, decision_at=BASE + 600,
                  requested_qty=0.03)
    state = upsert_trigger_state(
        session, account_id="acct-1", venue_position_ref="p2",
        update={"manager_decisions": [stamp2]})
    assert len(state["manager_decisions"]) == 2
    assert state["manager_decisions"][-1]["arrival_price"] == 106.1
    loaded = load_trigger_state(
        session, account_id="acct-1", venue_position_ref="p2")
    assert [d["condition_price"]
            for d in loaded["manager_decisions"]] == [105.0, 105.0]


# ------------------------------------------------------------------
# Modify-rejection capture (2026-12-24): arrival + volume +
# pre-modify protection sealed at decision; absent tick null
# named; entry record shape unchanged; hook never blocks modify.
# ------------------------------------------------------------------

def test_modify_rejection_record_carries_arrival_volume_pre_values():
    rec = build_rejection_record(
        account_id="acct-1", rejection_class="venue_rejection",
        action="modify", symbol="BTCUSD", side="long", volume=0.1,
        sealed_stop=99.0, sealed_target=104.0,
        pre_modify_sl=98.0, pre_modify_tp=103.0,
        pre_modify_source="position_state_pre_modify",
        retcode=10016, broker_comment="Invalid stops",
        arrival_bid=99.9, arrival_ask=100.1,
        arrival_tick_time_raw=BASE + 3600,
        venue_position_ref="p1", decision_at=BASE)
    snap = rec["request_snapshot"]
    assert snap["volume"] == 0.1
    assert snap["sealed_stop"] == 99.0
    assert snap["pre_modify_sl"] == 98.0
    assert snap["pre_modify_tp"] == 103.0
    assert snap["pre_modify_source"] == "position_state_pre_modify"
    assert rec["arrival"]["bid"] == 99.9
    assert rec["arrival"]["ask"] == 100.1
    assert rec["arrival"]["capture_status"] == "reported"
    assert rec["decision_at"] == BASE


def test_modify_rejection_absent_tick_null_named_not_fabricated():
    rec = build_rejection_record(
        account_id="acct-1", rejection_class="venue_rejection",
        action="modify", symbol="BTCUSD", side="short", volume=0.05,
        sealed_stop=101.0, sealed_target=None,
        pre_modify_sl=None, pre_modify_tp=96.0,
        pre_modify_source="position_state_pre_modify",
        retcode=10016, venue_position_ref="p2")
    assert rec["arrival"]["bid"] is None
    assert rec["arrival"]["ask"] is None
    assert rec["arrival"]["tick_time_raw"] is None
    assert rec["arrival"]["capture_status"] == \
        "unmeasurable:no_arrival_tick"
    assert rec["request_snapshot"]["pre_modify_sl"] is None
    assert rec["request_snapshot"]["pre_modify_tp"] == 96.0


def test_entry_rejection_record_shape_unchanged_by_modify_keys():
    rec = build_rejection_record(
        account_id="acct-1", rejection_class="venue_rejection",
        action="entry", symbol="BTCUSD", side="buy", volume=0.1,
        requested_price=100.0, sealed_stop=98.0,
        sealed_target=104.0, retcode=10016,
        arrival_bid=99.9, arrival_ask=100.1,
        arrival_tick_time_raw=BASE + 3600, candidate_id="cand-1")
    assert "pre_modify_sl" not in rec["request_snapshot"]
    assert "pre_modify_tp" not in rec["request_snapshot"]
    assert "pre_modify_source" not in rec["request_snapshot"]
    assert "capture_status" not in rec["arrival"]
    assert rec["request_snapshot"]["volume"] == 0.1
    assert rec["arrival"]["bid"] == 99.9


def _modify_adapter(monkeypatch, *, tick, retcode=10016):
    from types import SimpleNamespace

    import execution.mt5_adapter as adapter_mod

    calls = {"tick": 0, "dispatch": [], "rejection": []}

    class _FakeMT5:
        TRADE_ACTION_SLTP = 6
        TRADE_RETCODE_DONE = 10009

        def terminal_info(self):
            return object()

        def symbol_info_tick(self, symbol):
            calls["tick"] += 1
            if isinstance(tick, Exception):
                raise tick
            return tick

    fake_mt5 = _FakeMT5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake_mt5)
    pos = SimpleNamespace(
        symbol="BTCUSD", direction=adapter_mod.TradeDirection.LONG,
        volume=0.1, sl=98.0, tp=103.0, last_update=0.0)
    monkeypatch.setattr(adapter_mod.state, "get_position",
                        lambda pid: pos)
    monkeypatch.setattr(adapter_mod.state, "update_position",
                        lambda p: None)
    adapter = adapter_mod.MT5Adapter.__new__(adapter_mod.MT5Adapter)
    adapter._initialized = True
    adapter._last_rejection = None

    def _dispatch(req):
        calls["dispatch"].append(dict(req))
        return SimpleNamespace(retcode=retcode,
                               comment="Invalid stops")

    adapter._dispatch = _dispatch
    adapter._p2_dispatch_rejection = (
        lambda action, result, snapshot:
        calls["rejection"].append((action, snapshot)))
    adapter._scoped_account_id = lambda: ""
    return adapter, pos, calls


def test_adapter_modify_rejection_snapshot_complete(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    tick = SimpleNamespace(bid=99.9, ask=100.1, time=BASE + 3600)
    adapter, pos, calls = _modify_adapter(monkeypatch, tick=tick)
    assert adapter.modify_position("123", new_sl=99.0) is False
    assert calls["tick"] == 1
    # Execution request unchanged by measurement capture.
    assert calls["dispatch"][0]["sl"] == 99.0
    assert calls["dispatch"][0]["tp"] == 103.0
    action, snap = calls["rejection"][0]
    assert action == "modify"
    assert snap["volume"] == 0.1
    assert snap["arrival_bid"] == 99.9
    assert snap["arrival_ask"] == 100.1
    assert snap["arrival_tick_time_raw"] == BASE + 3600
    assert snap["pre_modify_sl"] == 98.0
    assert snap["pre_modify_tp"] == 103.0
    assert snap["pre_modify_source"] == "position_state_pre_modify"
    assert snap["sealed_stop"] == 99.0
    assert snap["decision_at"] > 0
    # Refused modify leaves protection untouched.
    assert pos.sl == 98.0 and pos.tp == 103.0


def test_adapter_modify_tick_failure_never_blocks_modify(monkeypatch):
    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    adapter, pos, calls = _modify_adapter(
        monkeypatch, tick=RuntimeError("tick exploded"))
    assert adapter.modify_position("123", new_sl=99.0) is False
    assert len(calls["dispatch"]) == 1
    _action, snap = calls["rejection"][0]
    assert snap["arrival_bid"] is None
    assert snap["arrival_ask"] is None
    assert snap["pre_modify_sl"] == 98.0


def test_adapter_modify_flag_off_fetches_no_tick(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "0")
    tick = SimpleNamespace(bid=99.9, ask=100.1, time=BASE)
    adapter, pos, calls = _modify_adapter(monkeypatch, tick=tick)
    assert adapter.modify_position("123", new_sl=99.0) is False
    assert calls["tick"] == 0
    _action, snap = calls["rejection"][0]
    assert snap["arrival_bid"] is None
    # Pre-values/volume ride the snapshot dict regardless; the
    # record hook itself returns before storing when flag is off.
    assert snap["volume"] == 0.1
    assert snap["pre_modify_sl"] == 98.0


def test_adapter_modify_success_unchanged_no_rejection(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("TRADERAIG_EXECUTION_TELEMETRY", "1")
    tick = SimpleNamespace(bid=99.9, ask=100.1, time=BASE)
    adapter, pos, calls = _modify_adapter(
        monkeypatch, tick=tick, retcode=10009)
    assert adapter.modify_position("123", new_sl=99.0) is True
    assert pos.sl == 99.0 and pos.tp == 103.0
    assert calls["rejection"] == []
