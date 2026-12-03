"""Direct tests for IdentityService subscription and entitlement behavior."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import governance.identity as identity_mod  # noqa: E402
from governance.identity import (  # noqa: E402
    Entitlement,
    IdentityService,
    SubscriptionPlan,
    SubscriptionStatus,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import UserRecord  # noqa: E402


def test_governance_drawdown_default_and_sync(monkeypatch):
    from research.strategy_lab.contracts import DrawdownMode, DrawdownPolicy

    default_policy = identity_mod.drawdown_policy()
    assert default_policy.mode is DrawdownMode.GOVERNED

    identity_mod.set_governance_drawdown(DrawdownPolicy(
        mode=DrawdownMode.GOV_APPROVE, lab_cap_r=2.0,
        gov_cap_r=15.0, gov_override=True))
    synced = identity_mod.drawdown_policy()
    assert synced.mode is DrawdownMode.GOV_APPROVE
    assert synced.lab_cap_r == 2.0
    assert synced.gov_cap_r == 15.0
    assert synced.gov_override is True

    identity_mod.set_governance_drawdown(DrawdownPolicy())  # restore default


def test_identity_records_audit_entries():
    svc = IdentityService()
    svc.record_audit("lab", "lab.policy_change", "drawdown_policy",
                     "governed", details={"mode": "governed"})
    trail = svc.audit_log(10)
    assert len(trail) == 1
    assert trail[0].action == "lab.policy_change"
    assert trail[0].object_type == "drawdown_policy"


def test_create_user_starts_pending_and_persists_user_mirror(monkeypatch):
    service = IdentityService()
    session = bind_test_session()

    def _persist(user, subscription=None):
        from persistence.repositories import UserRepository
        UserRepository(session).save(user, subscription=subscription)

    monkeypatch.setattr(identity_mod, "_persist_user", _persist)

    user = service.create_user("pending@example.com", "Pending User", SubscriptionPlan.FREE)
    row = session.get(UserRecord, user.user_id)

    assert user.subscription_status == SubscriptionStatus.PENDING
    assert service.can(user.user_id, Entitlement.READ_ONLY) is False
    assert row is not None
    assert row.subscription_status == SubscriptionStatus.PENDING.value


def test_activate_subscription_updates_entitlements_and_expiry(monkeypatch):
    service = IdentityService()
    session = bind_test_session()

    def _persist(user, subscription=None):
        from persistence.repositories import UserRepository
        UserRepository(session).save(user, subscription=subscription)

    monkeypatch.setattr(identity_mod, "_persist_user", _persist)

    user = service.create_user("pro@example.com", "Pro User", SubscriptionPlan.FREE)
    sub = service.activate_subscription(user.user_id, SubscriptionPlan.PRO, duration_seconds=3600)
    row = session.get(UserRecord, user.user_id)

    assert sub.status == SubscriptionStatus.ACTIVE
    assert service.can(user.user_id, Entitlement.CAN_TRADE) is True
    assert service.can(user.user_id, Entitlement.MULTI_ACCOUNT) is True
    assert row.plan == SubscriptionPlan.PRO.value
    assert row.subscription_status == SubscriptionStatus.ACTIVE.value
    assert row.expires_at == sub.expires_at


def test_expire_subscription_revokes_entitlements_and_updates_db(monkeypatch):
    service = IdentityService()
    session = bind_test_session()

    def _persist(user, subscription=None):
        from persistence.repositories import UserRepository
        UserRepository(session).save(user, subscription=subscription)

    monkeypatch.setattr(identity_mod, "_persist_user", _persist)

    user = service.create_user("expire@example.com", "Expire User", SubscriptionPlan.STARTER)
    service.activate_subscription(user.user_id, SubscriptionPlan.STARTER, duration_seconds=3600)
    assert service.can(user.user_id, Entitlement.CAN_TRADE) is True

    service.expire_subscription(user.user_id)
    row = session.get(UserRecord, user.user_id)

    assert service.can(user.user_id, Entitlement.CAN_TRADE) is False
    assert row.subscription_status == SubscriptionStatus.EXPIRED.value
    assert row.entitlements_json == "[]"


def test_check_expirations_expires_due_subscriptions_once(monkeypatch):
    service = IdentityService()
    monkeypatch.setattr(identity_mod, "_persist_user", lambda *_args: None)
    due = service.create_user(
        "due@example.com", "Due User", SubscriptionPlan.STARTER)
    future = service.create_user(
        "future@example.com", "Future User", SubscriptionPlan.STARTER)
    service.activate_subscription(
        due.user_id, SubscriptionPlan.STARTER, duration_seconds=-1)
    service.activate_subscription(
        future.user_id, SubscriptionPlan.STARTER, duration_seconds=3600)

    assert service.check_expirations() == [due.user_id]
    assert due.subscription_status == SubscriptionStatus.EXPIRED
    assert due.entitlements == set()
    assert service.can(due.user_id, Entitlement.CAN_TRADE) is False
    assert future.subscription_status == SubscriptionStatus.ACTIVE
    assert service.can(future.user_id, Entitlement.CAN_TRADE) is True
    assert service.check_expirations() == []


def test_rehydrate_restores_users_subscriptions_and_entitlements(monkeypatch):
    session = bind_test_session()

    def _persist(user, subscription=None):
        from persistence.repositories import UserRepository
        UserRepository(session).save(user, subscription=subscription)

    monkeypatch.setattr(identity_mod, "_persist_user", _persist)

    writer = IdentityService()
    user = writer.create_user("rehydrate@example.com", "Rehydrate User", SubscriptionPlan.FREE)
    sub = writer.activate_subscription(user.user_id, SubscriptionPlan.PRO, duration_seconds=7200)

    import persistence.db as db_mod
    monkeypatch.setattr(db_mod, "make_live_session", lambda: session)
    monkeypatch.setattr(db_mod, "persistence_enabled", lambda: True)

    restored = IdentityService()
    count = restored.rehydrate()

    loaded = restored.get_user(user.user_id)
    assert count >= 1
    assert loaded is not None
    assert loaded.plan == SubscriptionPlan.PRO
    assert loaded.subscription_status == SubscriptionStatus.ACTIVE
    assert restored.can(user.user_id, Entitlement.CAN_TRADE) is True
    assert restored._subscriptions[user.user_id].expires_at == sub.expires_at


def test_principal_defaults_to_first_created_user(monkeypatch):
    monkeypatch.delenv("IDENTITY_PRIMARY_EMAIL", raising=False)
    svc = IdentityService()
    first = svc.create_user("first@example.com", "test", plan=SubscriptionPlan.FREE)
    svc.create_user("second@example.com", "test", plan=SubscriptionPlan.INSTITUTIONAL)

    assert svc.principal_user_id() == first.user_id


def test_explicit_primary_email_wins_over_creation_order(monkeypatch):
    svc = IdentityService()
    svc.create_user("first@example.com", "test", plan=SubscriptionPlan.FREE)
    founder = svc.create_user("founder@example.com", "test", plan=SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "founder@example.com")

    assert svc.principal_user_id() == founder.user_id


def test_principal_email_match_is_case_insensitive(monkeypatch):
    svc = IdentityService()
    svc.create_user("first@example.com", "test", plan=SubscriptionPlan.FREE)
    founder = svc.create_user("Founder@Example.com", "test", plan=SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "  FOUNDER@example.com  ")

    assert svc.principal_user_id() == founder.user_id


def test_configured_owner_loses_access_after_expiry(monkeypatch):
    """Review step 8 (C7): no identity-based primary-owner override anymore.

    An expired primary owner holds NOTHING through identity -- the same
    answer products gives -- and a plan change takes away nothing because
    there is nothing held.
    """
    svc = IdentityService()
    monkeypatch.setattr(identity_mod, "_persist_user", lambda *_args: None)
    owner = svc.create_user(
        "owner@example.com", "Owner", SubscriptionPlan.FREE)
    svc.activate_subscription(owner.user_id, SubscriptionPlan.FREE)
    svc.expire_subscription(owner.user_id)
    risk_policy = owner.risk_policy.as_dict()
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", " OWNER@example.com ")

    assert svc.is_primary_owner(owner.user_id) is True
    assert svc.effective_entitlements(owner.user_id) == set()
    assert svc.can(owner.user_id, Entitlement.CAN_TRADE) is False
    assert svc.can(owner.user_id, Entitlement.CAN_MANAGE_RISK) is False
    assert svc.can(owner.user_id, Entitlement.CHALLENGE_MANAGEMENT) is False
    assert svc.entitlements_lost_by_plan(
        owner.user_id, SubscriptionPlan.FREE) == set()
    assert owner.plan is SubscriptionPlan.FREE
    assert owner.subscription_status is SubscriptionStatus.EXPIRED
    assert owner.risk_policy.as_dict() == risk_policy


def test_configured_owner_with_active_subscription_passes_by_plan(monkeypatch):
    """The owner passes through a LIVE subscription, like every other user."""
    svc = IdentityService()
    monkeypatch.setattr(identity_mod, "_persist_user", lambda *_args: None)
    owner = svc.create_user(
        "owner@example.com", "Owner", SubscriptionPlan.INSTITUTIONAL)
    svc.activate_subscription(owner.user_id, SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "owner@example.com")

    assert svc.is_primary_owner(owner.user_id) is True
    assert svc.effective_entitlements(owner.user_id) == (
        identity_mod.PLAN_ENTITLEMENTS[SubscriptionPlan.INSTITUTIONAL])
    assert svc.can(owner.user_id, Entitlement.CAN_TRADE) is True
    # Live-branch drift (not step 8): PLAN_ENTITLEMENTS[INSTITUTIONAL]
    # still excludes CHALLENGE_MANAGEMENT here -- the unified-model
    # port (main 4304055) never landed on this branch, so an active
    # institutional owner cannot challenge-manage through identity.
    # Main asserts True for the same user.
    assert svc.can(owner.user_id, Entitlement.CHALLENGE_MANAGEMENT) is False


def test_revoke_removes_the_primary_owners_authority(monkeypatch):
    """Revoking the primary owner is a real lockout now: the audit names
    what was taken instead of recording nothing."""
    svc = IdentityService()
    monkeypatch.setattr(identity_mod, "_persist_user", lambda *_args: None)
    owner = svc.create_user(
        "owner@example.com", "Owner", SubscriptionPlan.INSTITUTIONAL)
    svc.activate_subscription(owner.user_id, SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "owner@example.com")

    assert svc.can(owner.user_id, Entitlement.CAN_TRADE) is True
    svc.revoke_subscription(owner.user_id, reason="operator standdown")
    assert svc.can(owner.user_id, Entitlement.CAN_TRADE) is False
    assert svc.effective_entitlements(owner.user_id) == set()
    entries = [e for e in svc.audit_log(10)
               if e.action == "subscription.revoke"]
    assert entries
    assert "can_trade" in entries[0].details["revoked_entitlements"]


def test_downgrade_guard_counts_the_primary_owners_live_entitlements(monkeypatch):
    """A plan change on an ACTIVE primary owner can remove what is held:
    the downgrade guard sees the institutional set, not an empty one."""
    svc = IdentityService()
    monkeypatch.setattr(identity_mod, "_persist_user", lambda *_args: None)
    owner = svc.create_user(
        "owner@example.com", "Owner", SubscriptionPlan.INSTITUTIONAL)
    svc.activate_subscription(owner.user_id, SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "owner@example.com")

    lost = svc.entitlements_lost_by_plan(owner.user_id, SubscriptionPlan.FREE)
    assert lost == (
        identity_mod.PLAN_ENTITLEMENTS[SubscriptionPlan.INSTITUTIONAL]
        - set(identity_mod.PLAN_ENTITLEMENTS.get(SubscriptionPlan.FREE, set())))
    assert Entitlement.CAN_TRADE in lost


def test_owner_override_never_uses_first_user_or_unmatched_email(monkeypatch):
    svc = IdentityService()
    monkeypatch.setattr(identity_mod, "_persist_user", lambda *_args: None)
    first = svc.create_user("first@example.com", "First", SubscriptionPlan.FREE)
    svc.activate_subscription(first.user_id, SubscriptionPlan.FREE)
    monkeypatch.delenv("IDENTITY_PRIMARY_EMAIL", raising=False)

    assert svc.principal_user_id() == first.user_id
    assert svc.is_primary_owner(first.user_id) is False
    assert svc.can(first.user_id, Entitlement.CAN_TRADE) is False

    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "missing@example.com")
    assert svc.principal_user_id() == first.user_id
    assert svc.is_primary_owner(first.user_id) is False
    assert svc.can(first.user_id, Entitlement.CAN_TRADE) is False


def test_unknown_principal_email_falls_back_to_first_user(monkeypatch):
    svc = IdentityService()
    first = svc.create_user("first@example.com", "test", plan=SubscriptionPlan.FREE)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "nobody@example.com")

    assert svc.principal_user_id() == first.user_id


def test_principal_is_none_without_users(monkeypatch):
    monkeypatch.delenv("IDENTITY_PRIMARY_EMAIL", raising=False)

    assert IdentityService().principal_user_id() is None


def test_principal_does_not_depend_on_map_order(monkeypatch):
    """Rehydration rebuilds the user map from persistence in database order,
    so an implicit first-user principal could change across a restart."""
    svc = IdentityService()
    first = svc.create_user("first@example.com", "test", plan=SubscriptionPlan.FREE)
    founder = svc.create_user("founder@example.com", "test", plan=SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "founder@example.com")

    svc._users = {u.user_id: u for u in reversed(svc.list_users())}

    assert svc.principal_user_id() == founder.user_id
    assert svc.principal_user_id() != first.user_id
