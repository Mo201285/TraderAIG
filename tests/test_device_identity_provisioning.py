"""Device identity provisioning (design adopted 2026-12-16).

Explicit measured step before linking, behind
TRADERAIG_DEVICE_IDENTITY_PROVISIONING (default off): owner
definition only -- no credential, no live consent, no clearance
-- with plan sync, suspend/revoke, audit, and December untouched.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.device_identity_provisioning import (  # noqa: E402
    DeviceIdentityError, DeviceIdentityProvisioning,
    device_identity_provisioning_enabled_by_env)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import (  # noqa: E402
    DeviceIdentityAuditDB, DeviceIdentitySyncRequestDB,
    DeviceOwnerDB)

NOW = 1767225600.0
FREE = 500.0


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


def _prov(session):
    return DeviceIdentityProvisioning(session, enabled=True)


def _enqueue_provision(prov, ref="req-1", **over):
    kw = dict(kind="provision", cloud_identity_id="sub-1",
              alias="حساب-ج", plan="pro", plan_status="active",
              account_cap=5, consent_given=True,
              consent_ref="consent-1", identity_confirmed=True,
              invite_ref="invite-1", request_ref=ref, now=NOW)
    kw.update(over)
    return prov.enqueue(**kw)


def _provisioned(session):
    prov = _prov(session)
    _enqueue_provision(prov)
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 1)
    assert out[0]["outcome_code"] == "provisioned"
    return prov


def test_flag_defaults_off_and_everything_refuses(
        session, monkeypatch):
    monkeypatch.delenv(
        "TRADERAIG_DEVICE_IDENTITY_PROVISIONING", raising=False)
    assert device_identity_provisioning_enabled_by_env() is False
    prov = DeviceIdentityProvisioning(session)
    with pytest.raises(DeviceIdentityError) as exc:
        _enqueue_provision(prov)
    assert exc.value.code == \
        "device_identity_provisioning_disabled"
    with pytest.raises(DeviceIdentityError):
        prov.process_pending(free_memory_mb=FREE, now=NOW)
    with pytest.raises(DeviceIdentityError):
        prov.can_link("sub-1", current_account_count=0)
    assert session.query(DeviceOwnerDB).count() == 0
    assert session.query(DeviceIdentitySyncRequestDB).count() == 0
    assert session.query(DeviceIdentityAuditDB).count() == 0


def test_provision_creates_monitoring_only_owner(session):
    prov = _provisioned(session)
    owner = prov.owner_for("sub-1")
    assert owner["state"] == "provisioned"
    assert owner["plan"] == "pro"
    assert owner["account_cap"] == 5
    assert owner["risk_template"] == {
        "per_trade_pct": 1.0, "daily_pct": 3.0,
        "trailing_dd_pct": 10.0}
    assert owner["monitoring_only"] is True
    assert owner["live_effect"] == "none"
    # No credential/consent/clearance field exists on the row.
    row = session.query(DeviceOwnerDB).one()
    for forbidden in ("password", "credential", "live_consent",
                      "clearance", "email"):
        assert not hasattr(row, forbidden)
    verdict = prov.can_link("sub-1", current_account_count=0)
    assert verdict["allowed"] is True


def test_enqueue_idempotent_by_request_ref(session):
    prov = _prov(session)
    first = _enqueue_provision(prov)
    again = _enqueue_provision(prov)
    assert first["already_queued"] is False
    assert again["already_queued"] is True
    assert session.query(DeviceIdentitySyncRequestDB).count() == 1
    with pytest.raises(DeviceIdentityError) as exc:
        _enqueue_provision(prov, cloud_identity_id="sub-2")
    assert exc.value.code == "duplicate_identity_conflict"


def test_forbidden_payload_refused_before_storage(session):
    prov = _prov(session)
    for key in ("password", "live_consent", "clearance",
                "email"):
        with pytest.raises(DeviceIdentityError) as exc:
            _enqueue_provision(
                prov, ref="req-%s" % key,
                payload={key: "x"})
        assert exc.value.code == "provisioning_forbidden_field"
    assert session.query(DeviceIdentitySyncRequestDB).count() == 0


@pytest.mark.parametrize("over,code", [
    ({"consent_given": False},
     "provisioning_consent_required"),
    ({"identity_confirmed": False}, "identity_unconfirmed"),
    ({"plan": "gold"}, "plan_unknown"),
    ({"plan_status": "pending"}, "plan_inactive"),
    ({"alias": ""}, "alias_required"),
])
def test_provision_refusals_named(session, over, code):
    prov = _prov(session)
    _enqueue_provision(prov, **over)
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 1)
    assert out[0]["status"] == "refused"
    assert out[0]["outcome_code"] == code
    assert session.query(DeviceOwnerDB).count() == 0


def test_duplicate_alias_conflict(session):
    prov = _provisioned(session)
    _enqueue_provision(prov, ref="req-2",
                       cloud_identity_id="sub-2")
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 2)
    assert out[0]["outcome_code"] == "duplicate_alias_conflict"


def test_resource_choke_defers_provision_named(session):
    prov = _prov(session)
    _enqueue_provision(prov)
    out = prov.process_pending(free_memory_mb=80.0, now=NOW + 1)
    assert out[0]["status"] == "pending"
    assert out[0]["outcome_code"] == "device_capacity_deferred"
    assert session.query(DeviceOwnerDB).count() == 0
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 2)
    assert out[0]["outcome_code"] == "provisioned"
    assert out[0]["attempts"] == 2


def test_reprovision_same_owner_idempotent(session):
    prov = _provisioned(session)
    _enqueue_provision(prov, ref="req-2")
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 2)
    assert out[0]["outcome_code"] == "already_provisioned"
    assert session.query(DeviceOwnerDB).count() == 1


def test_plan_update_suspend_resume(session):
    prov = _provisioned(session)
    prov.enqueue(kind="plan_update", cloud_identity_id="sub-1",
                 plan="institutional", plan_status="active",
                 account_cap=10, request_ref="req-up",
                 now=NOW + 2)
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 3)
    assert out[0]["outcome_code"] == "plan_updated"
    assert out[0]["existing_accounts_unchanged"] is True
    assert prov.owner_for("sub-1")["account_cap"] == 10
    prov.enqueue(kind="plan_update", cloud_identity_id="sub-1",
                 plan_status="expired", request_ref="req-exp",
                 now=NOW + 4)
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 5)
    assert out[0]["outcome_code"] == "plan_inactive_suspended"
    assert prov.can_link(
        "sub-1", current_account_count=0)["code"] == \
        "owner_suspended"
    prov.enqueue(kind="plan_update", cloud_identity_id="sub-1",
                 plan_status="active", request_ref="req-res",
                 now=NOW + 6)
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 7)
    assert out[0]["outcome_code"] == "plan_active_resumed"
    assert prov.owner_for("sub-1")["state"] == "provisioned"


def test_suspend_bypasses_resource_guard(session):
    prov = _provisioned(session)
    prov.enqueue(kind="suspend", cloud_identity_id="sub-1",
                 reason="suspected_compromise",
                 request_ref="req-sus", now=NOW + 2)
    out = prov.process_pending(free_memory_mb=10.0, now=NOW + 3)
    assert out[0]["outcome_code"] == "suspended"
    assert out[0]["new_linking_blocked"] is True


def test_revoke_requires_detached_and_reprovision_new_invite(
        session):
    prov = _provisioned(session)
    prov.enqueue(kind="revoke", cloud_identity_id="sub-1",
                 request_ref="req-rev", now=NOW + 2)
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 3)
    assert out[0]["outcome_code"] == "revoke_accounts_attached"
    prov.enqueue(kind="revoke", cloud_identity_id="sub-1",
                 accounts_detached=True,
                 request_ref="req-rev2", now=NOW + 4)
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 5)
    assert out[0]["outcome_code"] == "revoked"
    assert "not_performed_here" in \
        out[0]["credential_erasure"]
    assert prov.can_link(
        "sub-1", current_account_count=0)["code"] == \
        "owner_revoked"
    # Same invite cannot revive; a new invite + consent can, as
    # a new audited generation.
    _enqueue_provision(prov, ref="req-re1")
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 6)
    assert out[0]["outcome_code"] == \
        "reprovision_requires_new_invite"
    _enqueue_provision(prov, ref="req-re2",
                       invite_ref="invite-2",
                       consent_ref="consent-2")
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 7)
    assert out[0]["outcome_code"] == "reprovisioned"
    assert prov.owner_for("sub-1")["generation"] == 2


def test_can_link_named_verdicts(session):
    prov = _prov(session)
    assert prov.can_link(
        "nobody", current_account_count=0)["code"] == \
        "owner_not_on_device"
    _enqueue_provision(prov, account_cap=None)
    prov.process_pending(free_memory_mb=FREE, now=NOW + 1)
    assert prov.can_link(
        "sub-1", current_account_count=0)["code"] == \
        "account_cap_unmeasured"
    prov.enqueue(kind="plan_update", cloud_identity_id="sub-1",
                 plan_status="active", account_cap=2,
                 request_ref="req-cap", now=NOW + 2)
    prov.process_pending(free_memory_mb=FREE, now=NOW + 3)
    assert prov.can_link(
        "sub-1", current_account_count=2)["code"] == \
        "account_cap_reached"
    assert prov.can_link(
        "sub-1", current_account_count=1)["allowed"] is True


def test_unknown_owner_transitions_refused(session):
    prov = _prov(session)
    for i, kind in enumerate(
            ("plan_update", "suspend", "revoke")):
        prov.enqueue(kind=kind, cloud_identity_id="ghost",
                     plan_status="active",
                     accounts_detached=True,
                     request_ref="req-g%d" % i, now=NOW + i)
    out = prov.process_pending(free_memory_mb=FREE, now=NOW + 9)
    assert [o["outcome_code"] for o in out] == \
        ["owner_not_on_device"] * 3


def test_audit_trail_per_identity_no_email(session):
    prov = _provisioned(session)
    trail = prov.audit_for("sub-1")
    events = [t["event"] for t in trail]
    assert "provisioning_requested" in events
    assert "provisioning_applied" in events
    for entry in trail:
        assert "email" not in str(entry["detail"]).lower()
    assert prov.audit_for("someone-else") == []
