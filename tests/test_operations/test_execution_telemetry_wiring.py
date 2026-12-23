"""Execution telemetry Truth Chain wiring (design 2026-12-18).

Measurement only, behind TRADERAIG_EXECUTION_TELEMETRY (default
off): identity verified before measuring, unmeasurable named never
zero, sanitized export carries alias + opaque hash only.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.execution_telemetry_wiring import (  # noqa: E402
    TelemetryError, attempt_from_truth_chain, measure_attempt,
    sanitized_export, telemetry_enabled_by_env)

NOW = 1767225600.0


def _order(**over):
    order = {
        "order_id": "ord-1", "account_id": "acct-1", "venue": "mt5",
        "venue_order_ref": "ticket-9", "symbol": "EURUSD",
        "side": "buy", "requested_qty": 1.0, "status": "filled",
        "strategy_id": "eurusd:test:v1",
        "submitted_at": NOW, "filled_at": NOW + 2, "updated_at": NOW + 2,
    }
    order.update(over)
    return order


def _deal(**over):
    deal = {
        "deal_id": "deal-1", "account_id": "acct-1", "venue": "mt5",
        "venue_order_ref": "ticket-9", "symbol": "EURUSD",
        "side": "buy", "deal_kind": "entry", "qty": 1.0,
        "price": 1.1012, "fee": 0.5, "currency": "USD",
        "executed_at": NOW + 2,
    }
    deal.update(over)
    return deal


def test_flag_off_refuses_by_name(monkeypatch):
    monkeypatch.delenv("TRADERAIG_EXECUTION_TELEMETRY", raising=False)
    assert telemetry_enabled_by_env() is False
    with pytest.raises(TelemetryError) as exc:
        attempt_from_truth_chain(_order(), [_deal()])
    assert exc.value.code == "execution_telemetry_disabled"


def test_full_attempt_measures_spread_slippage_fill():
    attempt = attempt_from_truth_chain(
        _order(), [_deal()], enabled=True,
        decision_quote={"bid": 1.1000, "ask": 1.1002,
                        "quote_time": NOW - 1},
        decision_time=NOW - 0.5, ack_time=NOW + 0.25,
        risk_distance=0.01)
    result = measure_attempt(attempt)
    metrics = result["metrics"]
    assert metrics["fill_ratio"] == 1.0
    assert metrics["spread_bps"] == pytest.approx(
        0.0002 / 1.1001 * 10000)
    # buy VWAP 1.1012 vs ask 1.1002: adverse 0.0010
    assert metrics["slippage_vs_touch_bps"] == pytest.approx(
        0.0010 / 1.1001 * 10000)
    assert metrics["slippage_r"] == pytest.approx(0.11)
    assert metrics["latency_decision_submit_ms"] == 500.0
    assert metrics["latency_submit_ack_ms"] == 250.0
    assert metrics["fees_total"] == 0.5
    assert result["live_effect"] == "none"
    assert result["proposals"] == [] and result["auto_changes"] == []


def test_missing_quote_and_ack_are_named_not_zero():
    attempt = attempt_from_truth_chain(_order(), [_deal()],
                                       enabled=True)
    result = measure_attempt(attempt)
    assert "spread_bps" not in result["metrics"]
    assert "slippage_vs_touch_bps" not in result["metrics"]
    assert "quote_missing_spread_unmeasurable" in \
        result["unmeasurable"]
    assert "ack_missing_latency_unmeasurable" in \
        result["unmeasurable"]
    assert result["metrics"]["fill_ratio"] == 1.0


def test_deal_identity_mismatch_refused_never_merged():
    for over, code in (
            ({"account_id": "acct-2"},
             "telemetry_deal_account_mismatch"),
            ({"venue": "okx"}, "telemetry_deal_venue_mismatch"),
            ({"venue_order_ref": "ticket-10"},
             "telemetry_deal_order_mismatch")):
        with pytest.raises(TelemetryError) as exc:
            attempt_from_truth_chain(_order(), [_deal(**over)],
                                     enabled=True)
        assert exc.value.code == code


def test_two_accounts_measure_separately_never_combined():
    first = measure_attempt(attempt_from_truth_chain(
        _order(), [_deal()], enabled=True))
    second = measure_attempt(attempt_from_truth_chain(
        _order(order_id="ord-2", account_id="acct-2",
               venue_order_ref="ticket-9"),
        [_deal(account_id="acct-2")], enabled=True))
    assert first["account_id"] == "acct-1"
    assert second["account_id"] == "acct-2"
    assert first["attempt_id"] != second["attempt_id"]


def test_reject_without_reason_and_overfill_refused():
    with pytest.raises(TelemetryError) as exc:
        attempt_from_truth_chain(
            _order(status="rejected"), [], enabled=True)
    assert exc.value.code == "telemetry_reject_reason_required"
    with pytest.raises(TelemetryError) as exc:
        attempt_from_truth_chain(
            _order(), [_deal(qty=2.0)], enabled=True)
    assert exc.value.code == "telemetry_overfill_refused"


def test_exit_and_balance_deals_are_not_fills():
    attempt = attempt_from_truth_chain(
        _order(), [_deal(),
                   _deal(deal_id="deal-2", deal_kind="exit",
                         qty=1.0, executed_at=NOW + 60),
                   _deal(deal_id="deal-3", deal_kind="balance",
                         qty=0.0, price=0.0)],
        enabled=True)
    assert len(attempt["fills"]) == 1


def test_sanitized_export_alias_and_hash_only():
    measurement = measure_attempt(attempt_from_truth_chain(
        _order(), [_deal()], enabled=True))
    export = sanitized_export(
        measurement, venue="mt5", login="1556265",
        server="FTTrading-Server", account_alias="حساب-أ")
    assert export["account_alias"] == "حساب-أ"
    assert len(export["account_key"]) == 64
    blob = repr(export)
    for forbidden in ("1556265", "FTTrading", "acct-1", "ticket-9",
                      "ord-1"):
        assert forbidden not in blob
    assert export["live_effect"] == "none"


def test_missing_tick_time_and_unmeasurable_fill_offset_named():
    attempt = attempt_from_truth_chain(
        _order(), [_deal()], enabled=True,
        decision_quote={"bid": 1.1000, "ask": 1.1002,
                        "quote_time": NOW - 1},
        decision_time=NOW - 0.5, risk_distance=0.01)
    result = measure_attempt(attempt)
    assert "tick_time_missing_quote_age_unmeasurable" in \
        result["unmeasurable"]
    # Fill stamped raw-server (offset unmeasurable): latency withheld
    # and named, fill price/ratio still measured.
    attempt2 = attempt_from_truth_chain(
        _order(), [_deal(executed_at=NOW + 3602,
                         venue_time_raw=NOW + 3602,
                         executed_at_clock_source=
                         "venue_server_raw_offset_unmeasurable",
                         server_utc_offset_seconds=None,
                         offset_source="offset_unmeasurable")],
        enabled=True,
        decision_quote={"bid": 1.1000, "ask": 1.1002,
                        "quote_time": NOW - 1,
                        "tick_time_raw": NOW + 3599,
                        "clock_source": "venue_server_raw"},
        decision_time=NOW - 0.5, risk_distance=0.01)
    assert attempt2["fills"][0]["offset_source"] == \
        "offset_unmeasurable"
    assert attempt2["quote"]["tick_time_raw"] == NOW + 3599
    result2 = measure_attempt(attempt2)
    assert "fill_offset_unmeasurable_latency_unmeasurable" in \
        result2["unmeasurable"]
    assert "latency_submit_first_fill_ms" not in result2["metrics"]
    assert result2["metrics"]["fill_ratio"] == 1.0
