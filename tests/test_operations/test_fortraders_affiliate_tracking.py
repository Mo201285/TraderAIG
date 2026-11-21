"""ForTraders tracking records redirect requests only, never conversions."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402


@pytest.fixture()
def client():
    return TestClient(app, follow_redirects=False)


@pytest.fixture()
def store(monkeypatch):
    import persistence.repositories_accounts as accounts_repo
    import persistence.repositories_attribution as attribution_repo
    from persistence.db import bind_test_session
    from persistence.models_accounts import ExternalProviderRecord
    from persistence.models_attribution import (
        ForTradersAffiliateClickDailyRecord,
    )
    from persistence.repositories_accounts import ExternalProviderRepository

    session = bind_test_session()
    session.execute(delete(ForTradersAffiliateClickDailyRecord))
    session.execute(delete(ExternalProviderRecord))
    session.commit()
    monkeypatch.setattr(
        accounts_repo, "make_live_session", lambda: session)
    monkeypatch.setattr(
        attribution_repo, "make_live_session", lambda: session)
    ExternalProviderRepository(session).register(
        provider_id="fortraders",
        name="ForTraders",
        provider_type="funded-prop",
        referral_program="referral",
        tracking_method="referral_code",
        verification_method="operator-review",
        affiliate_code="GL0TZ8VSBI",
        tracking_url=(
            "https://app.fortraders.com/trading/new-challenge"
            "?affiliateCode={affiliate_code}"
        ),
    )
    yield session
    session.execute(delete(ForTradersAffiliateClickDailyRecord))
    session.execute(delete(ExternalProviderRecord))
    session.commit()
    session.close()


@pytest.fixture()
def operator(monkeypatch):
    import governance.identity as gov
    from governance.identity import (
        SubscriptionPlan,
        SubscriptionStatus,
        User,
    )

    identity = gov.identity
    saved = (identity._users, identity._subscriptions, identity._audit)
    identity._users = {}
    identity._subscriptions = {}
    identity._audit = []
    user = User(
        user_id="affiliate-operator",
        email="affiliate-operator@example.test",
        display_name="Operator",
        plan=SubscriptionPlan.INSTITUTIONAL,
        subscription_status=SubscriptionStatus.ACTIVE,
    )
    user.grant_plan_entitlements()
    identity._users[user.user_id] = user
    monkeypatch.setenv(
        "IDENTITY_PRIMARY_EMAIL", "affiliate-operator@example.test")
    monkeypatch.setattr("operations.api._acting_actor", lambda: user.user_id)
    yield user.user_id
    identity._users, identity._subscriptions, identity._audit = saved


def test_public_redirect_counts_requests_without_collecting_visitor_data(
    client, store, monkeypatch
):
    monkeypatch.setenv("TRADERAIG_AUTH", "1")
    from governance.auth import auth

    assert auth.requires_session("GET", "/r/fortraders") is False
    assert auth.requires_session("POST", "/r/fortraders") is True

    first = client.get("/r/fortraders")
    second = client.get("/r/fortraders")

    assert first.status_code == second.status_code == 302
    expected = (
        "https://app.fortraders.com/trading/new-challenge"
        "?affiliateCode=GL0TZ8VSBI"
    )
    assert first.headers["location"] == expected
    assert second.headers["location"] == expected
    assert first.headers["cache-control"] == "no-store"
    assert first.headers["referrer-policy"] == "no-referrer"
    from persistence.repositories_attribution import (
        ForTradersAffiliateClickRepository,
    )

    assert ForTradersAffiliateClickRepository().summary("fortraders")[
        "redirect_requests"
    ] == 2


def test_operator_summary_reports_redirects_not_conversions(
    client, store, operator, monkeypatch
):
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    client.get("/r/fortraders")
    client.get("/r/fortraders")

    response = client.get("/fortraders/affiliate-tracking")

    assert response.status_code == 200
    body = response.json()
    assert body["affiliate_code"] == "GL0TZ8VSBI"
    assert body["redirect_requests"] == 2
    assert body["click_tracking_only"] is True
    assert body["conversion_tracking"] is False
    assert body["is_authorisation"] is False
    assert "registrations" not in body
    assert "purchases" not in body


def test_tracking_summary_requires_configured_primary_owner(
    client, store, monkeypatch
):
    import governance.identity as gov
    from governance.identity import (
        SubscriptionPlan,
        SubscriptionStatus,
        User,
    )

    identity = gov.identity
    saved = (identity._users, identity._subscriptions, identity._audit)
    identity._users = {}
    identity._subscriptions = {}
    identity._audit = []
    reader = User(
        user_id="affiliate-reader",
        email="affiliate-reader@example.test",
        display_name="Reader",
        plan=SubscriptionPlan.INSTITUTIONAL,
        subscription_status=SubscriptionStatus.ACTIVE,
    )
    reader.grant_plan_entitlements()
    identity._users[reader.user_id] = reader
    monkeypatch.setenv(
        "IDENTITY_PRIMARY_EMAIL", "affiliate-owner@example.test")
    monkeypatch.setattr("operations.api._acting_actor", lambda: reader.user_id)
    monkeypatch.setenv("TRADERAIG_AUTH", "0")

    try:
        response = client.get("/fortraders/affiliate-tracking")
    finally:
        identity._users, identity._subscriptions, identity._audit = saved
    assert response.status_code == 403
    assert response.json()["detail"] == "primary owner required"


def test_redirect_refuses_a_destination_outside_the_fortraders_link(
    client, store
):
    from persistence.repositories_accounts import ExternalProviderRepository

    ExternalProviderRepository(store).register(
        provider_id="fortraders",
        name="ForTraders",
        provider_type="funded-prop",
        referral_program="referral",
        tracking_method="referral_code",
        verification_method="operator-review",
        affiliate_code="GL0TZ8VSBI",
        tracking_url=(
            "https://attacker.example/trading/new-challenge"
            "?affiliateCode={affiliate_code}"
        ),
    )

    response = client.get("/r/fortraders")

    assert response.status_code == 503
    assert response.json()["reason"] == "provider_tracking_url_invalid"
    from persistence.repositories_attribution import (
        ForTradersAffiliateClickRepository,
    )

    assert ForTradersAffiliateClickRepository().summary("fortraders")[
        "redirect_requests"
    ] == 0
