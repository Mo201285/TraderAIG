"""Unified challenge-management model (2026-12-01, user-approved).

Challenge management follows the PLAN: every user on the institutional plan
holds it; any other plan needs an effective $9.99 product record (or a
governed grant). There is no identity-based primary-owner override anymore,
and no per-user grant for n.abohindy -- the fix that motivated this model.
"""
import time
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from challenge.entitlement import challenge_gate  # noqa: E402
from governance.identity import (  # noqa: E402
    Entitlement,
    SubscriptionPlan,
    SubscriptionStatus,
    identity,
)
from governance.products import products  # noqa: E402


@pytest.fixture(autouse=True)
def _restore_process_state():
    """Leave the process-wide identity/product registries as found."""
    users = dict(identity._users)
    subs = dict(identity._subscriptions)
    audit = list(identity._audit)
    bought = dict(products._entitlements)
    try:
        yield
    finally:
        identity._users.clear()
        identity._users.update(users)
        identity._subscriptions.clear()
        identity._subscriptions.update(subs)
        identity._audit[:] = audit
        products._entitlements.clear()
        products._entitlements.update(bought)


def _user(plan=SubscriptionPlan.FREE, status=SubscriptionStatus.ACTIVE):
    """A real identity user on `plan`, activated, then moved to `status`."""
    user = identity.create_user(
        f"unified-{plan.value}-{time.time_ns()}@x.co", f"Unified {plan.value}")
    identity.activate_subscription(user.user_id, plan)
    if status is not SubscriptionStatus.ACTIVE:
        user.subscription_status = status
    return user


def test_institutional_non_owner_holds_it_with_no_product_record():
    user = _user(plan=SubscriptionPlan.INSTITUTIONAL)

    assert products.has(user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is True
    assert products.has(user.user_id, "challenge_management") is True

    status = products.status(user.user_id)
    assert status["owner_override"] is False
    assert status["challenge_management"] is True
    assert status["effective_entitlements"] == ["challenge_management"]
    assert status["entitlements"] == []


def test_free_pro_and_starter_users_hold_nothing_without_a_record():
    for plan in (SubscriptionPlan.FREE, SubscriptionPlan.PRO,
                 SubscriptionPlan.STARTER):
        user = _user(plan=plan)
        assert products.has(
            user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is False
        assert products.status(user.user_id)["challenge_management"] is False


def test_a_purchase_still_opens_it_for_a_non_institutional_user():
    user = _user(plan=SubscriptionPlan.FREE)

    assert products.has(user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is False
    products.grant(user.user_id, "challenge_basic",
                   charge_id="ch_unified", actor="test")
    assert products.has(user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is True


def test_an_expired_or_suspended_institutional_user_holds_nothing():
    for status in (SubscriptionStatus.EXPIRED, SubscriptionStatus.SUSPENDED):
        user = _user(plan=SubscriptionPlan.INSTITUTIONAL, status=status)
        assert products.has(
            user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is False
        assert products.status(user.user_id)["challenge_management"] is False


def test_the_primary_owner_holds_it_by_plan_not_by_override(monkeypatch):
    user = _user(plan=SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", user.email)

    assert identity.is_primary_owner(user.user_id) is True
    assert products.has(user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is True
    assert products.status(user.user_id)["owner_override"] is False


def test_an_expired_primary_owner_on_a_free_plan_holds_nothing(monkeypatch):
    user = _user(plan=SubscriptionPlan.FREE, status=SubscriptionStatus.EXPIRED)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", user.email)

    assert identity.is_primary_owner(user.user_id) is True
    assert products.has(user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is False
    assert products.status(user.user_id)["challenge_management"] is False


def test_the_gate_passes_an_institutional_non_owner_and_refuses_a_free_user():
    institutional = _user(plan=SubscriptionPlan.INSTITUTIONAL)
    free = _user(plan=SubscriptionPlan.FREE)

    gate = challenge_gate(institutional.user_id)
    assert gate["active"] is True
    assert gate["bootstrap"] is False

    gate = challenge_gate(free.user_id)
    assert gate["active"] is False
    assert gate["reason"] == "not_purchased"


def test_the_plan_grant_covers_a_user_whose_stored_set_predates_the_model():
    """The live lookup, not the stored set.

    A rehydrated institutional row carries no `challenge_management` in its
    stored `entitlements_json`, and the fix must work for it with no DB
    migration and no re-grant -- so the stored set is emptied of the value
    here and the plan must still answer True.
    """
    user = _user(plan=SubscriptionPlan.INSTITUTIONAL)
    user.entitlements.discard(Entitlement.CHALLENGE_MANAGEMENT)

    assert Entitlement.CHALLENGE_MANAGEMENT not in user.entitlements
    assert products.has(user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is True


def test_grant_plan_entitlements_now_includes_it_for_institutional():
    user = _user(plan=SubscriptionPlan.INSTITUTIONAL)
    assert Entitlement.CHALLENGE_MANAGEMENT in user.entitlements
    assert identity.can(user.user_id, Entitlement.CHALLENGE_MANAGEMENT) is True

    free = _user(plan=SubscriptionPlan.FREE)
    assert Entitlement.CHALLENGE_MANAGEMENT not in free.entitlements
    assert identity.can(free.user_id, Entitlement.CHALLENGE_MANAGEMENT) is False
