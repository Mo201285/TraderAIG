"""Execution telemetry writer (2026-12-18).

Stamps + durable Truth Chain order/deals -> sanitized store only.
Flag off touches nothing, incomplete fills defer instead of storing
a false zero, identity mismatch refuses, and every failure returns
a named state instead of raising into an execution path.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.execution_evidence_stamps import (  # noqa: E402
    ack_stamp, decision_stamp, stamp_bundle, submit_stamp)
from operations.execution_telemetry_writer import (  # noqa: E402
    write_execution_telemetry,
    write_execution_telemetry_best_effort,
    write_execution_telemetry_from_truth_chain)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import ExecutionTelemetryRecordDB  # noqa: E402
from persistence.models_trades import (  # noqa: E402
    TradeDealRecord, TradeOrderRecord)

BASE = 1767225600.0


def _iso(offset):
    return datetime.fromtimestamp(
        BASE + offset, tz=timezone.utc).isoformat()


@pytest.fixture()
def session():
    s = bind_test_session()
    for model in (ExecutionTelemetryRecordDB, TradeDealRecord,
                  TradeOrderRecord):
        s.query(model).delete()
    s.commit()
    yield s
    for model in (ExecutionTelemetryRecordDB, TradeDealRecord,
                  TradeOrderRecord):
        s.query(model).delete()
    s.commit()
    s.close()


def _stamps(order_id="order-1", account_id="acct-1"):
    identity = dict(
        account_id=account_id, venue="mt5", order_id=order_id,
        candidate_id="cand-1", symbol="XAUUSD", side="buy")
    return stamp_bundle(
        decision_stamp(
            **identity, bid=1999.9, ask=2000.1,
            quote_time=_iso(0), decision_time=_iso(0),
            strategy_id="xauusd:test:v1", risk_distance=10.0,
            enabled=True),
        submit_stamp(**identity, submit_time=_iso(1), enabled=True),
        ack_stamp(**identity, ack_time=_iso(1.25),
                  venue_order_ref="777", enabled=True),
        enabled=True)


def _order(**over):
    order = {
        "order_id": "order-1",
        "account_id": "acct-1",
        "venue": "mt5",
        "venue_order_ref": "777",
        "symbol": "XAUUSD",
        "side": "buy",
        "status": "filled",
        "requested_qty": 0.1,
        "candidate_id": "cand-1",
        "strategy_id": "xauusd:test:v1",
        "submitted_at": BASE,
        "created_at": BASE,
        "updated_at": BASE + 2,
    }
    order.update(over)
    return order


def _deal(**over):
    deal = {
        "deal_id": "deal-1",
        "account_id": "acct-1",
        "venue": "mt5",
        "venue_deal_ref": "9001",
        "venue_order_ref": "888",
        "venue_position_ref": "777",
        "symbol": "XAUUSD",
        "side": "buy",
        "deal_kind": "entry",
        "qty": 0.1,
        "price": 2000.3,
        "fee": -0.5,
        "currency": "USD",
        "executed_at": BASE + 2,
    }
    deal.update(over)
    return deal


def _write(session, order=None, deals=None, stamps=None, **over):
    kwargs = dict(
        venue="mt5", login="login-a", server="server-a",
        account_alias="حساب-أ", recorded_at=BASE + 10,
        enabled=True)
    kwargs.update(over)
    return write_execution_telemetry(
        session, order or _order(),
        [_deal()] if deals is None else deals,
        _stamps() if stamps is None else stamps, **kwargs)


class _ExplodingSession:
    def query(self, *args, **kwargs):  # pragma: no cover
        raise AssertionError("session touched while flag off")

    def rollback(self):  # pragma: no cover
        raise AssertionError("session touched while flag off")


def test_flag_off_touches_no_session_or_factory(monkeypatch):
    monkeypatch.delenv("TRADERAIG_EXECUTION_TELEMETRY",
                       raising=False)
    result = write_execution_telemetry(
        _ExplodingSession(), _order(), [_deal()], _stamps(),
        venue="mt5", login="login-a", server="server-a",
        account_alias="حساب-أ")
    assert result["state"] == "disabled"
    assert result["written"] is False
    assert result["live_effect"] == "none"

    def factory():  # pragma: no cover
        raise AssertionError("session factory called while flag off")

    result = write_execution_telemetry_best_effort(
        account_id="acct-1", order_id="order-1", stamps=_stamps(),
        session_factory=factory)
    assert result["state"] == "disabled"


def test_filled_attempt_writes_sanitized_measurement(session):
    result = _write(session)
    assert result["state"] == "written"
    assert result["created"] is True
    assert result["account_alias"] == "حساب-أ"
    assert result["metrics"]["spread_bps"] == pytest.approx(1.0)
    assert result["metrics"]["slippage_vs_touch_bps"] == \
        pytest.approx(1.0)
    assert result["metrics"]["implementation_shortfall_bps"] == \
        pytest.approx(1.5)
    assert result["metrics"]["slippage_r"] == pytest.approx(0.03)
    assert result["metrics"]["fill_ratio"] == pytest.approx(1.0)
    assert result["metrics"]["latency_decision_submit_ms"] == 1000.0
    assert result["metrics"]["latency_submit_ack_ms"] == 250.0

    again = _write(session, recorded_at=BASE + 20)
    assert again["state"] == "written"
    assert again["created"] is False
    assert session.query(ExecutionTelemetryRecordDB).count() == 1

    row = session.query(ExecutionTelemetryRecordDB).one()
    blob = json.dumps({
        "payload": row.payload_json,
        "metrics": row.metrics_json,
        "alias": row.account_alias,
    }, ensure_ascii=False)
    for forbidden in ("login-a", "server-a", "acct-1", "order-1",
                      "777", "888", "9001"):
        assert forbidden not in blob


def test_filled_without_deals_defers_then_writes(session):
    deferred = _write(session, deals=[])
    assert deferred["state"] == "deferred"
    assert deferred["code"] == "telemetry_deals_not_ingested"
    assert session.query(ExecutionTelemetryRecordDB).count() == 0

    partial = _write(session, deals=[_deal(qty=0.05)])
    assert partial["state"] == "deferred"
    assert partial["code"] == "telemetry_fill_incomplete_deferred"
    assert session.query(ExecutionTelemetryRecordDB).count() == 0

    written = _write(session)
    assert written["state"] == "written"
    assert session.query(ExecutionTelemetryRecordDB).count() == 1


def test_non_terminal_and_unstamped_attempts_never_write(session):
    result = _write(session, order=_order(status="submitted"))
    assert result["state"] == "deferred"
    assert result["code"] == "telemetry_attempt_not_terminal"

    result = _write(session, stamps={})
    assert result["state"] == "refused"
    assert result["code"] == "telemetry_stamps_required"
    assert session.query(ExecutionTelemetryRecordDB).count() == 0


def test_rejected_attempt_writes_named_reason(session):
    result = _write(
        session, order=_order(status="rejected"), deals=[],
        terminal_reason="invalid stops")
    assert result["state"] == "written"
    assert result["metrics"]["fill_ratio"] == 0.0
    assert result["metrics"]["rejected"] == 1.0
    assert result["metrics"]["partial"] == 0.0


def test_linked_identity_mismatch_refused_never_merged(session):
    result = _write(
        session, deals=[_deal(account_id="acct-2")])
    assert result["state"] == "refused"
    assert result["code"] == "telemetry_deal_account_mismatch"

    result = _write(session, stamps=_stamps(order_id="order-2"))
    assert result["state"] == "refused"
    assert result["code"] == (
        "telemetry_stamp_identity_mismatch:order_id")
    assert session.query(ExecutionTelemetryRecordDB).count() == 0


def test_store_failure_returns_named_state_never_raises(
        session, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(
        "operations.execution_telemetry_store."
        "record_execution_telemetry", boom)
    result = _write(session)
    assert result["state"] == "failed"
    assert result["code"] == "telemetry_writer_failed:RuntimeError"
    assert result["written"] is False
    assert session.query(ExecutionTelemetryRecordDB).count() == 0


def test_from_truth_chain_reads_scoped_order_and_linked_deals(session):
    session.add(TradeOrderRecord(
        order_id="order-1", account_id="acct-1", venue="mt5",
        venue_order_ref="777", symbol="XAUUSD", side="buy",
        order_type="market", status="filled", requested_qty=0.1,
        candidate_id="cand-1", strategy_id="xauusd:test:v1",
        submitted_at=BASE, filled_at=BASE + 2,
        created_at=BASE, updated_at=BASE + 2))
    session.add(TradeDealRecord(
        deal_id="deal-1", account_id="acct-1", venue="mt5",
        venue_deal_ref="9001", venue_order_ref="888",
        venue_position_ref="777", symbol="XAUUSD", side="buy",
        deal_kind="entry", qty=0.1, price=2000.3, fee=-0.5,
        currency="USD", executed_at=BASE + 2, source="mt5_history"))
    # Another account's deal with the same venue refs must not join.
    session.add(TradeDealRecord(
        deal_id="deal-2", account_id="acct-2", venue="mt5",
        venue_deal_ref="9002", venue_order_ref="888",
        venue_position_ref="777", symbol="XAUUSD", side="buy",
        deal_kind="entry", qty=0.1, price=1900.0, fee=0.0,
        currency="USD", executed_at=BASE + 2, source="mt5_history"))
    session.commit()

    identity = {
        "venue": "mt5", "login": "login-a", "server": "server-a",
        "account_alias": "حساب-أ",
    }
    result = write_execution_telemetry_from_truth_chain(
        session, account_id="acct-1", order_id="order-1",
        stamps=_stamps(), identity=identity,
        recorded_at=BASE + 10, enabled=True)
    assert result["state"] == "written"
    assert result["metrics"]["fill_vwap"] == pytest.approx(2000.3)

    missing = write_execution_telemetry_from_truth_chain(
        session, account_id="acct-2", order_id="order-1",
        stamps=_stamps(account_id="acct-2"), identity=identity,
        enabled=True)
    assert missing["state"] == "deferred"
    assert missing["code"] == "telemetry_order_not_persisted"
    assert session.query(ExecutionTelemetryRecordDB).count() == 1
