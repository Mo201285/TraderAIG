"""Execution telemetry store + operator snapshot (2026-12-18).

Sanitized exports only, alias per account, immutable/idempotent
records, totals never combined, flag off named and unread.
"""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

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
        "metrics": {
            "spread_bps": 2.0,
            "slippage_vs_touch_bps": 4.0,
            "fill_ratio": 1.0,
            "latency_submit_ack_ms": 250.0,
        },
        "unmeasurable": [],
        "attempt_ref": _hash(attempt),
        "live_effect": "none",
    }
    export.update(over)
    return export


def test_flag_off_refuses_write_and_snapshot_is_named(session,
                                                       monkeypatch):
    monkeypatch.delenv("TRADERAIG_EXECUTION_TELEMETRY",
                       raising=False)
    with pytest.raises(TelemetryError) as exc:
        record_execution_telemetry(session, _export(),
                                   recorded_at=NOW)
    assert exc.value.code == "execution_telemetry_disabled"
    assert session.query(ExecutionTelemetryRecordDB).count() == 0
    snap = execution_telemetry_snapshot(session)
    assert snap["enabled"] is False
    assert snap["state"] == "execution_telemetry_disabled"
    assert snap["accounts"] == []
    assert snap["live_effect"] == "none"


def test_record_is_idempotent_and_conflict_never_overwrites(session):
    first = record_execution_telemetry(
        session, _export(), recorded_at=NOW, enabled=True)
    again = record_execution_telemetry(
        session, _export(), recorded_at=NOW + 60, enabled=True)
    assert first["created"] is True
    assert again["created"] is False
    assert again["recorded_at"] == NOW
    assert session.query(ExecutionTelemetryRecordDB).count() == 1

    conflict = _export(metrics={"spread_bps": 9.0,
                                 "fill_ratio": 1.0})
    with pytest.raises(TelemetryError) as exc:
        record_execution_telemetry(
            session, conflict, recorded_at=NOW + 120,
            enabled=True)
    assert exc.value.code == (
        "telemetry_record_conflict_never_overwritten")
    row = session.query(ExecutionTelemetryRecordDB).one()
    assert json.loads(row.metrics_json)["spread_bps"] == 2.0


def test_unsanitized_or_unknown_export_refused_by_name(session):
    cases = (
        ({"account_id": "acct-1"},
         "telemetry_export_unknown_field:account_id"),
        ({"login": "1556265"},
         "telemetry_export_unknown_field:login"),
        ({"account_alias": ""},
         "telemetry_export_account_alias_required"),
        ({"account_alias": "1556265"},
         "telemetry_export_alias_looks_like_login"),
        ({"account_key": "acct-1"},
         "telemetry_export_account_key_invalid"),
        ({"metrics": {"login": 1556265}},
         "telemetry_export_unknown_metric:login"),
        ({"metrics": {"fill_ratio": 1.5}},
         "telemetry_export_metric_invalid:fill_ratio"),
        ({"live_effect": "trade"},
         "telemetry_export_live_effect_required"),
    )
    for over, code in cases:
        with pytest.raises(TelemetryError) as exc:
            record_execution_telemetry(
                session, _export(**over), recorded_at=NOW,
                enabled=True)
        assert exc.value.code == code
    assert session.query(ExecutionTelemetryRecordDB).count() == 0


def test_snapshot_per_account_alias_only_never_combined(session):
    record_execution_telemetry(
        session, _export(), recorded_at=NOW, enabled=True)
    record_execution_telemetry(
        session,
        _export(attempt="ord-2",
                metrics={"spread_bps": 4.0, "fill_ratio": 0.5},
                unmeasurable=[
                    "ack_missing_latency_unmeasurable"]),
        recorded_at=NOW + 60, enabled=True)
    record_execution_telemetry(
        session,
        _export(alias="حساب-ب", attempt="ord-3",
                account_key=_hash("mt5|login-b|server-b"),
                symbol="GBPUSD", side="sell",
                metrics={"spread_bps": 10.0, "fill_ratio": 1.0}),
        recorded_at=NOW + 120, enabled=True)

    snap = execution_telemetry_snapshot(session, enabled=True)
    assert snap["enabled"] is True
    assert snap["state"] == "active"
    assert snap["authority"] == "measurement_only"
    assert "total" not in snap
    assert [a["account_alias"] for a in snap["accounts"]] == [
        "حساب-أ", "حساب-ب"]
    first, second = snap["accounts"]
    assert first["window_attempts"] == 2
    assert second["window_attempts"] == 1
    assert first["metrics"]["spread_bps"] == {
        "mean": 3.0, "sample_count": 2}
    assert second["metrics"]["spread_bps"] == {
        "mean": 10.0, "sample_count": 1}
    assert first["unmeasurable_counts"] == {
        "ack_missing_latency_unmeasurable": 1}
    assert first["recent_attempts"][0]["account_alias"] == "حساب-أ"

    blob = json.dumps(snap, ensure_ascii=False)
    for forbidden in (
            "login-a", "login-b", "server-a", "server-b",
            "acct-1", "ord-1", "ord-2", "ord-3",
            _hash("mt5|login-a|server-a"), _hash("ord-1")):
        assert forbidden not in blob


def test_enabled_empty_store_is_named_not_zero_measurement(session):
    snap = execution_telemetry_snapshot(session, enabled=True)
    assert snap["enabled"] is True
    assert snap["state"] == "store_empty"
    assert snap["accounts"] == []
    assert snap["source"] == "execution_telemetry_records"
