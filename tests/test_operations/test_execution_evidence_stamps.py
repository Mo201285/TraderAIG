import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.execution_evidence_stamps import (  # noqa: E402
    ack_stamp, decision_stamp, stamp_bundle, submit_stamp)
from operations.execution_telemetry_wiring import (  # noqa: E402
    TelemetryError, attempt_from_truth_chain, measure_attempt)

ID = dict(account_id="a1", venue="mt5", order_id="o1",
          candidate_id="c1", symbol="EURUSD", side="buy")


def _stamps():
    d = decision_stamp(**ID, bid=1.1000, ask=1.1002,
                       quote_time="2026-12-18T10:00:00Z",
                       decision_time="2026-12-18T10:00:01Z",
                       risk_distance=0.01, enabled=True)
    s = submit_stamp(**ID, submit_time="2026-12-18T10:00:02Z",
                     enabled=True)
    a = ack_stamp(**ID, ack_time="2026-12-18T10:00:02.500Z",
                  venue_order_ref="v1", enabled=True)
    return d, s, a


def test_flag_off_refuses(monkeypatch):
    monkeypatch.delenv("TRADERAIG_EXECUTION_TELEMETRY", raising=False)
    with pytest.raises(TelemetryError) as exc:
        submit_stamp(**ID, submit_time="2026-12-18T10:00:02Z")
    assert exc.value.code == "execution_telemetry_disabled"


def test_bundle_measures_spread_slippage_latency():
    bundle = stamp_bundle(*_stamps(), enabled=True)
    # Durable intent predates the stamped venue submit; linkage is
    # by order_id, and submit-relative metrics use the stamp.
    order = {**ID, "requested_qty": 1.0, "status": "filled",
             "venue_order_ref": "v1",
             "submitted_at": "2026-12-18T10:00:00Z"}
    deal = {"account_id": "a1", "venue": "mt5",
            "venue_order_ref": "v1", "deal_kind": "entry",
            "price": 1.1004, "qty": 1.0, "fee": 0.0,
            "currency": "USD",
            "executed_at": "2026-12-18T10:00:03Z"}
    attempt = attempt_from_truth_chain(
        order, [deal], stamps=bundle, enabled=True)
    m = measure_attempt(attempt)["metrics"]
    assert m["spread_bps"] == pytest.approx(1.818, abs=0.01)
    assert m["latency_decision_submit_ms"] == 1000.0
    assert m["latency_submit_ack_ms"] == 500.0
    assert m["slippage_r"] == pytest.approx(0.03)


def test_quote_after_decision_refused():
    with pytest.raises(TelemetryError) as exc:
        decision_stamp(**ID, bid=1.1, ask=1.1002,
                       quote_time="2026-12-18T10:00:02Z",
                       decision_time="2026-12-18T10:00:01Z",
                       enabled=True)
    assert exc.value.code == "stamp_quote_after_decision"


def test_identity_and_chronology_mismatch_refused():
    d, s, a = _stamps()
    other = submit_stamp(**{**ID, "account_id": "a2"},
                         submit_time="2026-12-18T10:00:02Z",
                         enabled=True)
    with pytest.raises(TelemetryError) as exc:
        stamp_bundle(d, other, a, enabled=True)
    assert exc.value.code == "stamp_identity_mismatch:account_id"
    early_ack = ack_stamp(**ID, ack_time="2026-12-18T10:00:01Z",
                          enabled=True)
    with pytest.raises(TelemetryError) as exc:
        stamp_bundle(d, s, early_ack, enabled=True)
    assert exc.value.code == "stamp_ack_before_submit"


def test_stamp_disagreeing_with_order_refused():
    bundle = stamp_bundle(*_stamps(), enabled=True)
    order = {**ID, "requested_qty": 1.0, "venue_order_ref": "v9",
             "submitted_at": "2026-12-18T10:00:02Z"}
    with pytest.raises(TelemetryError) as exc:
        attempt_from_truth_chain(order, [], stamps=bundle,
                                 enabled=True)
    assert exc.value.code == "telemetry_stamp_order_mismatch"


def test_bundle_carries_truth_chain_identity():
    bundle = stamp_bundle(*_stamps(), enabled=True)
    assert bundle["order_id"] == "o1"
    assert bundle["candidate_id"] == "c1"
    assert bundle["account_id"] == "a1"


def test_bundle_for_another_order_refused():
    bundle = stamp_bundle(*_stamps(), enabled=True)
    order = {**ID, "order_id": "o2", "requested_qty": 1.0,
             "venue_order_ref": "v1",
             "submitted_at": "2026-12-18T10:00:00Z"}
    with pytest.raises(TelemetryError) as exc:
        attempt_from_truth_chain(order, [], stamps=bundle,
                                 enabled=True)
    assert exc.value.code == \
        "telemetry_stamp_identity_mismatch:order_id"


def test_unlinked_bundle_refused():
    bundle = stamp_bundle(*_stamps(), enabled=True)
    bundle.pop("order_id")
    order = {**ID, "requested_qty": 1.0, "venue_order_ref": "v1",
             "submitted_at": "2026-12-18T10:00:00Z"}
    with pytest.raises(TelemetryError) as exc:
        attempt_from_truth_chain(order, [], stamps=bundle,
                                 enabled=True)
    assert exc.value.code == "telemetry_stamp_order_id_required"


def test_decision_stamp_carries_tick_time_and_clock_sources():
    d = decision_stamp(**ID, bid=1.1000, ask=1.1002,
                       quote_time="2026-12-18T10:00:00Z",
                       decision_time="2026-12-18T10:00:01Z",
                       tick_time=1796003600, tick_time_msc=1796003600123,
                       risk_distance=0.01, enabled=True)
    assert d["decision_clock_source"] == "host_utc"
    assert d["quote"]["tick_time_raw"] == 1796003600.0
    assert d["quote"]["tick_time_msc_raw"] == 1796003600123.0
    assert d["quote"]["clock_source"] == "venue_server_raw"
    bundle = stamp_bundle(d, enabled=True)
    assert bundle["decision_clock_source"] == "host_utc"
    assert bundle["decision_quote"]["tick_time_raw"] == 1796003600.0
    # Missing tick time stays None (named downstream), never host-filled.
    d2 = decision_stamp(**ID, bid=1.1000, ask=1.1002,
                        quote_time="2026-12-18T10:00:00Z",
                        decision_time="2026-12-18T10:00:01Z",
                        enabled=True)
    assert d2["quote"]["tick_time_raw"] is None
