"""Sanitized execution-telemetry cloud mirror (2026-12-18).

Device push + cloud store behind TRADERAIG_EXECUTION_TELEMETRY
(default off both sides): alias + opaque hashes only, immutable
and idempotent on the cloud, conflicts refused by name with the
whole batch storing nothing, and the device route exempt from
the session gate because the handler authenticates the bridge
token itself.
"""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.execution_telemetry_mirror import (  # noqa: E402
    build_execution_telemetry_mirror,
    receive_execution_telemetry_mirror,
    validate_execution_telemetry_mirror)
from operations.execution_telemetry_store import (  # noqa: E402
    execution_telemetry_snapshot, record_execution_telemetry)
from operations.execution_telemetry_wiring import (  # noqa: E402
    TelemetryError)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import ExecutionTelemetryRecordDB  # noqa: E402

NOW = 1767225600.0


@pytest.fixture()
def session():
    s = bind_test_session()
    s.query(ExecutionTelemetryRecordDB).delete()
    s.commit()
    yield s
    s.query(ExecutionTelemetryRecordDB).delete()
    s.commit()
    s.close()


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _export(alias="حساب-أ", attempt="ord-1", **over):
    export = {
        "schema": 1,
        "kind": "execution-telemetry",
        "account_key": _hash("mt5|login-a|server-a"),
        "account_alias": alias,
        "venue": "mt5",
        "symbol": "EURUSD",
        "side": "buy",
        "strategy_id": "eurusd:test:v1",
        "metrics": {"spread_bps": 2.0, "fill_ratio": 1.0},
        "unmeasurable": [],
        "attempt_ref": _hash(attempt),
        "live_effect": "none",
    }
    export.update(over)
    return export


def _payload(records):
    return {
        "schema": 1,
        "kind": "execution-telemetry-mirror",
        "collected_at": NOW,
        "records": records,
        "live_effect": "none",
    }


def test_flag_off_build_and_receive_refuse_by_name(session,
                                                   monkeypatch):
    monkeypatch.delenv("TRADERAIG_EXECUTION_TELEMETRY",
                       raising=False)
    record_execution_telemetry(
        session, _export(), recorded_at=NOW, enabled=True)
    with pytest.raises(TelemetryError) as exc:
        build_execution_telemetry_mirror(session)
    assert exc.value.code == "execution_telemetry_disabled"
    with pytest.raises(TelemetryError) as exc:
        receive_execution_telemetry_mirror(
            session,
            _payload([{"export": _export(attempt="ord-2"),
                       "recorded_at": NOW}]))
    assert exc.value.code == "execution_telemetry_disabled"
    assert session.query(ExecutionTelemetryRecordDB).count() == 1


def test_device_build_to_cloud_store_round_trip(session):
    record_execution_telemetry(
        session, _export(), recorded_at=NOW, enabled=True)
    record_execution_telemetry(
        session, _export(alias="حساب-ب", attempt="ord-2",
                         account_key=_hash("mt5|login-b|server-b")),
        recorded_at=NOW + 60, enabled=True)
    payload = build_execution_telemetry_mirror(
        session, enabled=True, collected_at=NOW + 120)
    assert validate_execution_telemetry_mirror(payload) is None
    wire = json.dumps(payload)
    for forbidden in ("login-a", "server-a", "account_id",
                      "order_id", "credential"):
        assert forbidden not in wire

    # Cloud side: same store shape, fresh rows.
    session.query(ExecutionTelemetryRecordDB).delete()
    session.commit()
    result = receive_execution_telemetry_mirror(
        session, payload, enabled=True)
    assert result["created"] == 2
    assert result["existing"] == 0
    again = receive_execution_telemetry_mirror(
        session, payload, enabled=True)
    assert again["created"] == 0
    assert again["existing"] == 2
    snap = execution_telemetry_snapshot(session, enabled=True)
    assert snap["state"] == "active"
    assert [a["account_alias"] for a in snap["accounts"]] == [
        "حساب-أ", "حساب-ب"]
    assert snap["live_effect"] == "none"


def test_conflicting_batch_stores_nothing(session):
    record_execution_telemetry(
        session, _export(), recorded_at=NOW, enabled=True)
    conflict = _payload([
        {"export": _export(attempt="ord-new"),
         "recorded_at": NOW + 60},
        {"export": _export(metrics={"spread_bps": 9.0,
                                    "fill_ratio": 1.0}),
         "recorded_at": NOW + 120},
    ])
    with pytest.raises(TelemetryError) as exc:
        receive_execution_telemetry_mirror(
            session, conflict, enabled=True)
    assert exc.value.code == (
        "telemetry_record_conflict_never_overwritten")
    rows = session.query(ExecutionTelemetryRecordDB).all()
    assert len(rows) == 1
    assert json.loads(rows[0].metrics_json)["spread_bps"] == 2.0


def test_unsanitized_payload_refused_by_name(session):
    cases = (
        ({"login": "1556265"},
         "telemetry_mirror_unknown_field:login"),
        ({"live_effect": "trade"},
         "telemetry_mirror_live_effect_required"),
        ({"records": [{"export": _export(login="1556265"),
                       "recorded_at": NOW}]},
         "telemetry_export_unknown_field:login"),
        ({"records": [{"export": _export(),
                       "recorded_at": NOW,
                       "order_id": "ord-1"}]},
         "telemetry_mirror_record_unknown_field:order_id"),
        ({"records": [{"export": _export(),
                       "recorded_at": -1}]},
         "telemetry_mirror_recorded_at_invalid"),
    )
    for over, code in cases:
        payload = _payload([{"export": _export(),
                             "recorded_at": NOW}])
        payload.update(over)
        assert validate_execution_telemetry_mirror(payload) == code
    assert session.query(ExecutionTelemetryRecordDB).count() == 0


def test_device_route_is_session_exempt_but_token_gated():
    from governance.auth import (
        LIVE_STATE_DEVICE_ROUTES, auth as auth_svc)

    assert ("POST", "/mirror/execution-telemetry") \
        in LIVE_STATE_DEVICE_ROUTES
    assert auth_svc.requires_session(
        "POST", "/mirror/execution-telemetry") is False
    # The read surface stays session-gated.
    assert auth_svc.requires_session(
        "GET", "/ops/execution-telemetry") is True
