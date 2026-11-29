"""Phase 4 rewire tests: the `subscriptions` table is the source of truth.

Proves (a) rehydrate loads the table row (real id, no fabrication) for a
user with a row; (b) a fresh activation persists a real uuid to the table and
survives a rehydrate -- the bug the rewire fixes (old code lost the id and
re-fabricated `rehydrated:{user_id}` on every boot); (c) a legacy user with
no table row keeps the fallback on rehydrate, then gets a REAL uuid minted
on the next save (a fabricated id is never stored); (d) the users-row mirror
stays consistent after activation/revoke; (e) deleting a user removes the
subscription row too.

Runs under pytest only (conftest forces a temp DB); never the live DB.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import governance.identity as identity_mod  # noqa: E402
import persistence.db as db_mod  # noqa: E402
from governance.identity import (  # noqa: E402
    IdentityService,
    SubscriptionPlan,
    SubscriptionStatus,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import SubscriptionRecord, UserRecord  # noqa: E402
from persistence.repositories import UserRepository  # noqa: E402


def _bind_persist(monkeypatch, session):
    """Route the module-level _persist_user hook at the test session."""

    def _persist(user, subscription=None):
        UserRepository(session).save(user, subscription=subscription)

    monkeypatch.setattr(identity_mod, "_persist_user", _persist)


def _bind_rehydrate(monkeypatch, session):
    """Make rehydrate() read from the test session."""
    monkeypatch.setattr(db_mod, "make_live_session", lambda: session)
    monkeypatch.setattr(db_mod, "persistence_enabled", lambda: True)


def test_rehydrate_loads_table_row_not_fabricated_id(monkeypatch):
    service = IdentityService()
    session = bind_test_session()
    _bind_persist(monkeypatch, session)

    user = service.create_user("table@example.com", "Table User",
                               SubscriptionPlan.FREE)
    created_id = service.get_subscription(user.user_id).subscription_id
    assert not created_id.startswith("rehydrated:")

    sub = service.activate_subscription(user.user_id, SubscriptionPlan.PRO,
                                        duration_seconds=7200)
    assert sub.subscription_id == created_id  # activation keeps the id

    row = session.query(SubscriptionRecord).filter_by(
        user_id=user.user_id).one()
    assert row.subscription_id == created_id
    assert row.plan == "pro"
    assert row.status == "active"
    assert row.expires_at == sub.expires_at

    _bind_rehydrate(monkeypatch, session)
    restored = IdentityService()
    restored.rehydrate()

    loaded = restored.get_subscription(user.user_id)
    assert loaded.subscription_id == created_id
    assert loaded.plan == SubscriptionPlan.PRO
    assert loaded.status == SubscriptionStatus.ACTIVE
    assert loaded.expires_at == sub.expires_at
    assert loaded.started_at == sub.started_at
    assert loaded.auto_renew is False


def test_activation_survives_rehydrate_with_real_uuid(monkeypatch):
    """The rewire bug, pinned: on old code the id was lost at every boot."""
    service = IdentityService()
    session = bind_test_session()
    _bind_persist(monkeypatch, session)

    user = service.create_user("durable@example.com", "Durable User",
                               SubscriptionPlan.FREE)
    original_id = service.get_subscription(user.user_id).subscription_id
    service.activate_subscription(user.user_id, SubscriptionPlan.PRO,
                                  duration_seconds=3600)

    _bind_rehydrate(monkeypatch, session)
    restored = IdentityService()
    restored.rehydrate()
    assert restored.get_subscription(user.user_id).subscription_id == original_id

    # A second restart keeps the same id -- no re-fabrication, ever.
    restored2 = IdentityService()
    restored2.rehydrate()
    assert restored2.get_subscription(user.user_id).subscription_id == original_id


def test_legacy_user_without_table_row_gets_real_uuid_on_activation(monkeypatch):
    service = IdentityService()
    session = bind_test_session()
    # Persist the users row ONLY (no subscription row): the pre-rewire
    # legacy shape.
    monkeypatch.setattr(
        identity_mod, "_persist_user",
        lambda user, subscription=None: UserRepository(session).save(user))
    user = service.create_user("legacy@example.com", "Legacy User",
                               SubscriptionPlan.FREE)
    assert session.query(SubscriptionRecord).filter_by(
        user_id=user.user_id).count() == 0

    _bind_rehydrate(monkeypatch, session)
    restored = IdentityService()
    restored.rehydrate()
    assert restored.get_subscription(user.user_id).subscription_id == (
        f"rehydrated:{user.user_id}")

    # The next save mints a real uuid instead of storing the fabricated id.
    _bind_persist(monkeypatch, session)
    sub = restored.activate_subscription(user.user_id, SubscriptionPlan.PRO,
                                         duration_seconds=3600)
    assert not sub.subscription_id.startswith("rehydrated:")
    row = session.query(SubscriptionRecord).filter_by(
        user_id=user.user_id).one()
    assert row.subscription_id == sub.subscription_id
    assert row.plan == "pro"

    restored2 = IdentityService()
    restored2.rehydrate()
    assert restored2.get_subscription(user.user_id).subscription_id == (
        sub.subscription_id)


def test_users_row_mirror_stays_consistent_after_activation_and_revoke(
        monkeypatch):
    service = IdentityService()
    session = bind_test_session()
    _bind_persist(monkeypatch, session)

    user = service.create_user("mirror@example.com", "Mirror User",
                               SubscriptionPlan.FREE)
    sub = service.activate_subscription(user.user_id, SubscriptionPlan.PRO,
                                        duration_seconds=3600)

    user_row = session.get(UserRecord, user.user_id)
    assert user_row.plan == "pro"
    assert user_row.subscription_status == "active"
    assert user_row.expires_at == sub.expires_at
    table_row = session.query(SubscriptionRecord).filter_by(
        user_id=user.user_id).one()
    assert table_row.expires_at == sub.expires_at

    service.revoke_subscription(user.user_id, reason="test revoke")
    user_row = session.get(UserRecord, user.user_id)
    table_row = session.query(SubscriptionRecord).filter_by(
        user_id=user.user_id).one()
    assert user_row.plan == "free"
    assert user_row.subscription_status == "cancelled"
    assert table_row.plan == "free"
    assert table_row.status == "cancelled"
    assert table_row.subscription_id == sub.subscription_id


def test_delete_user_removes_subscription_row(monkeypatch):
    service = IdentityService()
    session = bind_test_session()
    _bind_persist(monkeypatch, session)
    monkeypatch.setattr(
        identity_mod, "_persist_user_delete",
        lambda user_id: UserRepository(session).delete(user_id))

    user = service.create_user("gone@example.com", "Gone User",
                               SubscriptionPlan.FREE)
    service.activate_subscription(user.user_id, SubscriptionPlan.PRO,
                                  duration_seconds=3600)
    assert session.query(SubscriptionRecord).filter_by(
        user_id=user.user_id).count() == 1

    service.delete_user(user.user_id)
    assert session.get(UserRecord, user.user_id) is None
    assert session.query(SubscriptionRecord).filter_by(
        user_id=user.user_id).count() == 0
