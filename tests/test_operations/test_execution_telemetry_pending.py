"""Durable pending telemetry bundles survive restart (2026-12-19).

Bounded per account, idempotent, conflict never overwrites,
unknown/credential fields refused, account-scoped load, deferred
attempts counted durably and dropped at the bound, flag off
touches nothing.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.execution_evidence_stamps import (  # noqa: E402
    ack_stamp, decision_stamp, stamp_bundle, submit_stamp)
from operations.execution_telemetry_pending import (  # noqa: E402
    MAX_DEFERRED_ATTEMPTS, MAX_PENDING_PER_ACCOUNT,
    enqueue_pending_bundle, enqueue_pending_bundle_best_effort,
    load_pending_bundles, mark_pending_attempt,
    note_pending_terminal_reason, remove_pending_bundle)
from operations.execution_telemetry_wiring import (  # noqa: E402
    TelemetryError)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import ExecutionTelemetryPendingDB  # noqa: E402

BASE = 1767225600.0


def _iso(offset):
    return datetime.fromtimestamp(
        BASE + offset, tz=timezone.utc).isoformat()


@pytest.fixture()
def session():
    s = bind_test_session()
    s.query(ExecutionTelemetryPendingDB).delete()
    s.commit()
    yield s
    s.query(ExecutionTelemetryPendingDB).delete()
    s.commit()
    s.close()


def _bundle(order_id="order-1", account_id="acct-1", ref="777"):
    identity = dict(
        account_id=account_id, venue="mt5", order_id=order_id,
        candidate_id="cand-1", symbol="XAUUSD", side="buy")
    return stamp_bundle(
        decision_stamp(
            **identity, bid=1999.9, ask=2000.1,
            quote_time=_iso(0), decision_time=_iso(0),
            tick_time=BASE + 3600, tick_time_msc=(BASE + 3600) * 1000,
            strategy_id="xauusd:test:v1", risk_distance=10.0,
            enabled=True),
        submit_stamp(**identity, submit_time=_iso(1), enabled=True),
        ack_stamp(**identity, ack_time=_iso(1.25),
                  venue_order_ref=ref, enabled=True),
        enabled=True)


def test_pending_bundle_survives_restart(session):
    bundle = _bundle()
    out = enqueue_pending_bundle(session, bundle, enabled=True)
    assert out["created"] is True
    # A restarted worker is a fresh load from the durable queue.
    loaded = load_pending_bundles(
        session, account_id="acct-1", enabled=True)
    assert list(loaded) == ["order-1"]
    assert loaded["order-1"]["stamps"] == bundle
    quote = loaded["order-1"]["stamps"]["decision_quote"]
    assert quote["tick_time_raw"] == BASE + 3600
    assert quote["clock_source"] == "venue_server_raw"
    assert loaded["order-1"]["stamps"]["decision_clock_source"] == \
        "host_utc"
    assert loaded["order-1"]["attempts"] == 0
    assert loaded["order-1"]["terminal_reason"] == ""


def test_enqueue_idempotent_and_conflict_never_overwrites(session):
    bundle = _bundle()
    enqueue_pending_bundle(session, bundle, enabled=True)
    again = enqueue_pending_bundle(session, dict(bundle), enabled=True)
    assert again["created"] is False
    assert session.query(ExecutionTelemetryPendingDB).count() == 1
    with pytest.raises(TelemetryError) as exc:
        enqueue_pending_bundle(
            session, _bundle(ref="888"), enabled=True)
    assert exc.value.code == \
        "telemetry_pending_conflict_never_overwritten"
    loaded = load_pending_bundles(
        session, account_id="acct-1", enabled=True)
    assert loaded["order-1"]["stamps"]["venue_order_ref"] == "777"


def test_unknown_and_credential_fields_refused(session):
    for field in ("login", "server", "password", "token"):
        bundle = _bundle()
        bundle[field] = "secret-ish"
        with pytest.raises(TelemetryError) as exc:
            enqueue_pending_bundle(session, bundle, enabled=True)
        assert exc.value.code == \
            "telemetry_pending_unknown_field:%s" % field
    assert session.query(ExecutionTelemetryPendingDB).count() == 0


def test_load_scoped_by_account(session):
    enqueue_pending_bundle(session, _bundle(), enabled=True)
    enqueue_pending_bundle(
        session, _bundle(order_id="order-2", account_id="acct-2"),
        enabled=True)
    mine = load_pending_bundles(
        session, account_id="acct-1", enabled=True)
    assert list(mine) == ["order-1"]
    assert load_pending_bundles(
        session, account_id="", enabled=True) == {}


def test_terminal_reason_and_attempts_are_durable(session):
    enqueue_pending_bundle(session, _bundle(), enabled=True)
    note_pending_terminal_reason(
        session, account_id="acct-1", order_id="order-1",
        reason="rejected:off_quotes", enabled=True)
    marked = mark_pending_attempt(
        session, account_id="acct-1", order_id="order-1",
        code="telemetry_deals_not_ingested", enabled=True)
    assert marked == {"attempts": 1, "dropped": False,
                      "live_effect": "none"}
    loaded = load_pending_bundles(
        session, account_id="acct-1", enabled=True)
    assert loaded["order-1"]["terminal_reason"] == \
        "rejected:off_quotes"
    assert loaded["order-1"]["attempts"] == 1
    assert loaded["order-1"]["last_code"] == \
        "telemetry_deals_not_ingested"


def test_attempt_bound_drops_by_name(session):
    enqueue_pending_bundle(session, _bundle(), enabled=True)
    row = session.query(ExecutionTelemetryPendingDB).one()
    row.attempts = MAX_DEFERRED_ATTEMPTS - 1
    session.commit()
    marked = mark_pending_attempt(
        session, account_id="acct-1", order_id="order-1",
        enabled=True)
    assert marked["dropped"] is True
    assert marked["code"] == "telemetry_pending_attempts_exhausted"
    assert session.query(ExecutionTelemetryPendingDB).count() == 0


def test_pending_bound_evicts_oldest_per_account(session):
    for i in range(MAX_PENDING_PER_ACCOUNT):
        enqueue_pending_bundle(
            session, _bundle(order_id="order-%d" % i),
            now=BASE + i, enabled=True)
    out = enqueue_pending_bundle(
        session, _bundle(order_id="order-new"),
        now=BASE + MAX_PENDING_PER_ACCOUNT, enabled=True)
    assert out["created"] is True and out["evicted"] == 1
    assert session.query(ExecutionTelemetryPendingDB).count() == \
        MAX_PENDING_PER_ACCOUNT
    loaded = load_pending_bundles(
        session, account_id="acct-1", enabled=True)
    assert "order-0" not in loaded
    assert "order-new" in loaded


def test_remove_is_idempotent(session):
    enqueue_pending_bundle(session, _bundle(), enabled=True)
    assert remove_pending_bundle(
        session, account_id="acct-1", order_id="order-1",
        enabled=True)["removed"] is True
    assert remove_pending_bundle(
        session, account_id="acct-1", order_id="order-1",
        enabled=True)["removed"] is False


def test_flag_off_touches_nothing(session):
    with pytest.raises(TelemetryError) as exc:
        enqueue_pending_bundle(session, _bundle(), enabled=False)
    assert exc.value.code == "execution_telemetry_disabled"
    assert session.query(ExecutionTelemetryPendingDB).count() == 0
    # Best-effort flag off never calls the session factory.
    out = enqueue_pending_bundle_best_effort(
        _bundle(), enabled=False,
        session_factory=lambda: (_ for _ in ()).throw(
            AssertionError("called")))
    assert out["created"] is False
