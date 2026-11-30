"""The `/referrals/tracking` read routes over the real app.

The layer under test is the one the domain tests cannot see: routes that
resolve the acting principal, enforce the operator/owner scope, and serialise
the funnel and the journey. The route-specific failures guarded here are:

- the operator funnel read by anyone but the primary owner (`403`), and
  without a principal at all (`409`);
- the literal `/referrals/tracking` being swallowed by the
  `/referrals/{referral_id}` path parameter (route registration order);
- a user funnel that leaks another sponsor's codes (`403` via `_own`);
- a journey read by a sponsor who does not own the code (`403`), distinct
  from \"no such code\" (`404`) and from a missing `provider_id` (`422`);
- a malformed `since`/`until` date is a `400`, not a silently unfiltered
  funnel;
- the alert check is operator-only and reports its state without alerting
  when nothing is breached (the breach path lives in the service test,
  where the watermark goes to a tmp path).
"""

from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_accounts import (  # noqa: E402
    AccountConnectionRecord,
    AccountIdentityRecord,
    AccountRecord,
    ExternalProviderRecord,
    ExternalReferralEvent,
    ProviderWebhookDelivery,
    ReferralRecord,
)
from persistence.models_attribution import (  # noqa: E402
    ForTradersAffiliateClickDailyRecord,
)
from persistence.models_trades import AccountStrategyBindingRecord  # noqa: E402
from persistence.repositories_accounts import (  # noqa: E402
    REFERRAL_ATTRIBUTED,
    REFERRAL_VERIFIED,
    AccountRegistryRepository,
    ExternalProviderRepository,
    ReferralEventRepository,
    ReferralRepository,
)

OPERATOR = "route-tracking-operator"
OPERATOR_EMAIL = "tracking-operator@example.test"
SPONSOR = "route-tracking-sponsor"
SPONSOR_EMAIL = "tracking-sponsor@example.test"
REFERRED = "route-tracking-referred"


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture
def referral_db(monkeypatch):
    """The stores the routes build for themselves, on one test session."""
    session = bind_test_session()
    for model in (ReferralRecord, AccountRecord, ExternalProviderRecord,
                  ExternalReferralEvent, AccountConnectionRecord,
                  AccountIdentityRecord, AccountStrategyBindingRecord,
                  ProviderWebhookDelivery, ForTradersAffiliateClickDailyRecord):
        session.execute(delete(model))
    session.commit()
    monkeypatch.setattr("persistence.repositories_accounts.make_live_session",
                        lambda: session)
    monkeypatch.setattr(
        "persistence.repositories_attribution.make_live_session",
        lambda: session)
    ExternalProviderRepository(session).register(
        provider_id="fortraders", name="ForTraders",
        provider_type="funded-prop", referral_program="referral",
        tracking_method="referral_code",
        verification_method="verified-provider-purchase",
        supported_venues=["mt5"],
        supported_accounts=["challenge", "demo", "funded"],
        policy_adapter="providers.fortraders:ForTradersProviderAdapter")
    return session


def _make_user(monkeypatch, user_id, email, primary_email):
    """A user acting as `user_id`; `primary_email` is who the deployment
    treats as its primary owner (so a sponsor is never one by accident)."""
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
    user = User(user_id=user_id, email=email, display_name=user_id,
                plan=SubscriptionPlan.INSTITUTIONAL,
                subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    identity._users[user.user_id] = user
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", primary_email)
    monkeypatch.setattr("operations.api._acting_actor", lambda: user.user_id)
    return user_id, saved


@pytest.fixture
def operator(monkeypatch):
    user_id, saved = _make_user(monkeypatch, OPERATOR, OPERATOR_EMAIL,
                                OPERATOR_EMAIL)
    yield user_id
    import governance.identity as gov

    gov.identity._users, gov.identity._subscriptions, \
        gov.identity._audit = saved


@pytest.fixture
def sponsor(monkeypatch):
    """A non-primary-owner sponsor: can read their own codes, not the funnel."""
    user_id, saved = _make_user(monkeypatch, SPONSOR, SPONSOR_EMAIL,
                                OPERATOR_EMAIL)
    yield user_id
    import governance.identity as gov

    gov.identity._users, gov.identity._subscriptions, \
        gov.identity._audit = saved


@pytest.fixture
def no_principal(monkeypatch):
    monkeypatch.setattr("operations.api.identity.principal_user_id",
                        lambda: None)
    return None


def _seed(referral_db):
    """One verified+rewarded code (operator), one attributed (sponsor)."""
    account1 = AccountRegistryRepository(referral_db).register(
        venue="mt5", venue_login="TRK-R-1", venue_server="S",
        owner_user_id=REFERRED, display_name="Referred")
    account2 = AccountRegistryRepository(referral_db).register(
        venue="mt5", venue_login="TRK-R-2", venue_server="S",
        owner_user_id=REFERRED, display_name="Referred")
    mine = ReferralRepository(referral_db).issue(
        provider_id="fortraders", referral_code="FT-R-1",
        owner_user_id=OPERATOR)
    ReferralRepository(referral_db).attribute(
        mine["referral_id"], account1["account_id"], REFERRED)
    ReferralRepository(referral_db).verify(mine["referral_id"])
    event = ReferralEventRepository(referral_db).record(
        provider_id="fortraders", referral_code="FT-R-1",
        external_registration_id="REG-R-1",
        referral_id=mine["referral_id"], channel="external",
        reward_product="challenge_basic")
    ReferralEventRepository(referral_db).attribute(
        event["event_id"], mine["referral_id"], account1["account_id"],
        REFERRED)
    ReferralEventRepository(referral_db).set_reward(
        event["event_id"], "issued")

    theirs = ReferralRepository(referral_db).issue(
        provider_id="fortraders", referral_code="FT-R-2",
        owner_user_id=SPONSOR)
    ReferralRepository(referral_db).attribute(
        theirs["referral_id"], account2["account_id"], REFERRED)
    return mine, theirs


# -- GET /referrals/tracking ----------------------------------------------


def test_operator_tracking_returns_the_funnel(client, referral_db, operator):
    _seed(referral_db)
    response = client.get("/referrals/tracking")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["read_only"] is True
    assert body["is_authorisation"] is False
    funnel = body["tracking"]
    assert funnel["issued"] == 2
    assert funnel["attributed"] == 2
    assert funnel["verified"] == 1
    assert funnel["rewarded"] == 1
    assert funnel["by_provider"]["fortraders"]["issued"] == 2
    # Clicks are a separate column, never folded into the signup counts.
    assert "clicks" in funnel
    assert funnel["clicks"] is None or "click_tracking_only" in funnel["clicks"]


def test_operator_tracking_is_not_swallowed_by_the_referral_id_route(
        client, referral_db, operator):
    _seed(referral_db)
    response = client.get("/referrals/tracking")
    assert response.status_code == 200
    assert response.json()["tracking"]["issued"] == 2


def test_operator_tracking_rejects_a_bad_date(client, referral_db, operator):
    response = client.get("/referrals/tracking?since=not-a-date")
    assert response.status_code == 400
    assert response.json()["reason"] == "invalid_tracking"


def test_operator_tracking_is_403_for_a_non_owner(client, referral_db,
                                                  sponsor):
    response = client.get("/referrals/tracking")
    assert response.status_code == 403


def test_operator_tracking_is_409_without_a_principal(client, referral_db,
                                                      no_principal):
    response = client.get("/referrals/tracking")
    assert response.status_code == 409
    assert response.json()["reason"] == "no_principal"


def test_operator_tracking_filters_by_provider(client, referral_db, operator):
    _seed(referral_db)
    response = client.get("/referrals/tracking?provider_id=elsewhere")
    assert response.status_code == 200
    assert response.json()["tracking"]["issued"] == 0


# -- GET /users/{uid}/referrals/tracking -----------------------------------


def test_user_tracking_is_scoped_to_the_owner(client, referral_db, operator):
    _seed(referral_db)
    response = client.get(f"/users/{OPERATOR}/referrals/tracking")
    assert response.status_code == 200
    funnel = response.json()["tracking"]
    assert funnel["issued"] == 1
    assert funnel["verified"] == 1
    # The sponsor's code is not in the operator's funnel.
    assert {row["referral_code"] for row in funnel["by_code"]} == {"FT-R-1"}


def test_user_tracking_is_403_for_another_users_programme(client, referral_db,
                                                          operator):
    _seed(referral_db)
    response = client.get(f"/users/{SPONSOR}/referrals/tracking")
    assert response.status_code == 403


# -- GET /referrals/{code}/journey -----------------------------------------


def test_journey_returns_the_full_journey(client, referral_db, operator):
    _seed(referral_db)
    response = client.get("/referrals/FT-R-1/journey?provider_id=fortraders")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    journey = body["journey"]
    assert journey["referral"]["referral_code"] == "FT-R-1"
    assert journey["referral"]["attribution_status"] == REFERRAL_VERIFIED
    assert len(journey["events"]) == 1
    assert journey["reward"]["granted"] is True
    assert journey["gaps"] == []


def test_journey_is_404_for_an_unknown_code(client, referral_db, operator):
    response = client.get("/referrals/FT-NOPE/journey?provider_id=fortraders")
    assert response.status_code == 404
    assert response.json()["reason"] == "unknown_referral"


def test_journey_requires_provider_id(client, referral_db, operator):
    _seed(referral_db)
    response = client.get("/referrals/FT-R-1/journey")
    assert response.status_code == 422


def test_journey_is_403_for_another_sponsor(client, referral_db, sponsor):
    _seed(referral_db)
    response = client.get("/referrals/FT-R-1/journey?provider_id=fortraders")
    assert response.status_code == 403


def test_journey_is_readable_by_its_sponsor(client, referral_db, sponsor):
    _seed(referral_db)
    response = client.get("/referrals/FT-R-2/journey?provider_id=fortraders")
    assert response.status_code == 200
    journey = response.json()["journey"]
    assert journey["referral"]["attribution_status"] == REFERRAL_ATTRIBUTED
    assert journey["gaps"] == ["no_event", "attributed_not_verified"]


# -- POST /referrals/tracking/check-alerts ---------------------------------


def test_check_alerts_is_quiet_when_nothing_is_breached(client, referral_db,
                                                         operator, monkeypatch):
    sent = []

    class _FakeAlerts:
        def alert(self, level, title, body, channel="all"):
            sent.append((level, title, body))

    monkeypatch.setattr("operations.alerts.alerts", _FakeAlerts())
    response = client.post("/referrals/tracking/check-alerts", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["alerts"]["alerted"] == []
    assert sent == []


def test_check_alerts_is_403_for_a_non_owner(client, referral_db, sponsor):
    response = client.post("/referrals/tracking/check-alerts", json={})
    assert response.status_code == 403


def test_check_alerts_is_409_without_a_principal(client, referral_db,
                                                 no_principal):
    response = client.post("/referrals/tracking/check-alerts", json={})
    assert response.status_code == 409
    assert response.json()["reason"] == "no_principal"
