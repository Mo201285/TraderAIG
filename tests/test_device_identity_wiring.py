"""Device identity wiring (cloud enqueue -> device pull -> guard).

Flag default off: routes/poll/guard inactive, linking unchanged.
Flag on: principal-only enqueue, device pull applies through the
register, can_link guards new links only, existing-owner marking
is explicit and audited. No credential/consent/clearance/invite.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.device_identity_provisioning import (  # noqa: E402
    DeviceIdentityError)
from accounts.device_identity_wiring import (  # noqa: E402
    cloud_enqueue_identity_request, device_poll_identity_requests,
    link_guard_verdict, mark_existing_owner_provisioned,
    pending_identity_requests, resolve_identity_request)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import (  # noqa: E402
    DeviceIdentityAuditDB, DeviceIdentitySyncRequestDB,
    DeviceOwnerDB)

NOW = 1767225600.0
PAYLOAD = dict(kind="provision", alias="حساب-ج", plan="pro",
               plan_status="active", account_cap=5,
               consent_given=True, consent_ref="consent-1",
               identity_confirmed=True, invite_ref="invite-1",
               request_ref="req-1")


@pytest.fixture()
def session():
    s = bind_test_session()
    for model in (DeviceIdentityAuditDB,
                  DeviceIdentitySyncRequestDB, DeviceOwnerDB):
        s.query(model).delete()
    s.commit()
    yield s
    for model in (DeviceIdentityAuditDB,
                  DeviceIdentitySyncRequestDB, DeviceOwnerDB):
        s.query(model).delete()
    s.commit()
    s.close()


class _Client:
    def __init__(self, rows):
        self.rows = rows
        self.resolved = []

    def fetch_pending_identity_requests(self):
        return self.rows

    def resolve_identity_request(self, ref, status, *,
                                 outcome_code=""):
        self.resolved.append((ref, status, outcome_code))
        return {"ok": True}


def test_flag_off_everything_inactive(session, monkeypatch):
    monkeypatch.delenv(
        "TRADERAIG_DEVICE_IDENTITY_PROVISIONING", raising=False)
    with pytest.raises(DeviceIdentityError) as exc:
        cloud_enqueue_identity_request(
            session, principal="sub-1", payload=dict(PAYLOAD),
            now=NOW)
    assert exc.value.code == \
        "device_identity_provisioning_disabled"
    client = _Client([])
    with pytest.raises(DeviceIdentityError):
        device_poll_identity_requests(
            client, session=session, now=NOW)
    verdict = link_guard_verdict(
        "sub-1", current_account_count=0, session=session)
    assert verdict["guard_active"] is False
    assert verdict["allowed"] is None
    assert session.query(DeviceOwnerDB).count() == 0
    assert session.query(DeviceIdentitySyncRequestDB).count() == 0


def test_enqueue_principal_only_and_forbidden(session):
    with pytest.raises(DeviceIdentityError) as exc:
        cloud_enqueue_identity_request(
            session, principal="sub-1", enabled=True, now=NOW,
            payload={**PAYLOAD, "cloud_identity_id": "sub-2"})
    assert exc.value.code == "provisioning_identity_mismatch"
    with pytest.raises(DeviceIdentityError) as exc:
        cloud_enqueue_identity_request(
            session, principal="sub-1", enabled=True, now=NOW,
            payload={**PAYLOAD, "password": "x"})
    assert exc.value.code == "provisioning_forbidden_field"
    out = cloud_enqueue_identity_request(
        session, principal="sub-1", payload=dict(PAYLOAD),
        enabled=True, now=NOW)
    assert out["status"] == "pending"
    assert out["live_effect"] == "none"
    rows = pending_identity_requests(session, enabled=True)
    assert [r["request_id"] for r in rows] == ["req-1"]
    assert "password" not in rows[0]


def test_device_poll_applies_and_resolves(session):
    cloud_enqueue_identity_request(
        session, principal="sub-1", payload=dict(PAYLOAD),
        enabled=True, now=NOW)
    rows = pending_identity_requests(session, enabled=True)
    # Same tables stand in for cloud+device here; the device poll
    # re-enqueues idempotently under the same reference.
    client = _Client(rows)
    outcomes = device_poll_identity_requests(
        client, session=session, enabled=True,
        free_memory_mb=500.0, now=NOW + 1)
    assert outcomes[0]["status"] == "applied"
    assert outcomes[0]["reason"] == "provisioned"
    assert client.resolved == [("req-1", "applied", "provisioned")]
    verdict = link_guard_verdict(
        "sub-1", current_account_count=0, session=session,
        enabled=True)
    assert verdict["guard_active"] is True
    assert verdict["allowed"] is True
    capped = link_guard_verdict(
        "sub-1", current_account_count=5, session=session,
        enabled=True)
    assert capped["allowed"] is False
    assert capped["code"] == "account_cap_reached"
    unknown = link_guard_verdict(
        "sub-9", current_account_count=0, session=session,
        enabled=True)
    assert unknown["code"] == "owner_not_on_device"


def test_resolve_deferred_stays_pending(session):
    cloud_enqueue_identity_request(
        session, principal="sub-1", payload=dict(PAYLOAD),
        enabled=True, now=NOW)
    out = resolve_identity_request(
        session, request_id="req-1", status="deferred",
        outcome_code="device_capacity_deferred", enabled=True,
        now=NOW + 1)
    assert out["status"] == "pending"
    assert out["attempts"] == 1
    out = resolve_identity_request(
        session, request_id="req-1", status="applied",
        outcome_code="provisioned", enabled=True, now=NOW + 2)
    assert out["status"] == "applied"
    again = resolve_identity_request(
        session, request_id="req-1", status="refused",
        enabled=True, now=NOW + 3)
    assert again["already_resolved"] is True
    assert again["status"] == "applied"


def test_mark_existing_owner_audited_idempotent(session):
    with pytest.raises(DeviceIdentityError):
        mark_existing_owner_provisioned(
            session, cloud_identity_id="sub-op", alias="المشغل",
            plan="institutional", account_cap=5, operator_ref="",
            enabled=True, now=NOW)
    out = mark_existing_owner_provisioned(
        session, cloud_identity_id="sub-op", alias="المشغل",
        plan="institutional", account_cap=5,
        operator_ref="mohamed-tap", enabled=True, now=NOW)
    assert out["outcome_code"] == "provisioned"
    again = mark_existing_owner_provisioned(
        session, cloud_identity_id="sub-op", alias="المشغل",
        plan="institutional", account_cap=5,
        operator_ref="mohamed-tap", enabled=True, now=NOW + 1)
    assert again["outcome_code"] in (
        "already_provisioned", "provisioned")
    assert session.query(DeviceOwnerDB).count() == 1
    audits = session.query(DeviceIdentityAuditDB).all()
    assert audits
    assert all("password" not in (a.detail_json or "")
               for a in audits)
