"""Referral links grant nothing until the operator approves a manual review."""
import hmac
import json
import time
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from operations.api import app


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def acting_user(monkeypatch, tmp_path):
    import governance.identity as gov
    from governance.products import products
    from governance.identity import SubscriptionPlan, SubscriptionStatus, User

    idents = gov.identity
    saved = (idents._users, idents._subscriptions, idents._audit,
             products._entitlements)
    idents._users = {}
    idents._subscriptions = {}
    idents._audit = []
    products._entitlements = {}

    uid = "attr-user-1"
    user = User(user_id=uid, email=f"{uid}@x.co", display_name="Attr",
                plan=SubscriptionPlan.FREE, subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    idents._users[uid] = user
    monkeypatch.setattr("operations.api._acting_actor", lambda: uid)
    monkeypatch.setattr("operations.api.owner_scope", lambda: uid)
    yield uid
    (idents._users, idents._subscriptions, idents._audit,
     products._entitlements) = saved


@pytest.fixture()
def store(monkeypatch):
    import persistence.repositories_accounts as accounts_repo
    import persistence.repositories_attribution as attribution_repo
    import persistence.repositories_offers as offers_repo
    from persistence.db import bind_test_session
    from persistence.models_accounts import ExternalProviderRecord, ReferralRecord
    from persistence.models_attribution import (
        OfferAttributionRecord,
        OfferConversionRecord,
        OfferEntitlementGrantRecord,
        ReferralEmailConsentRecord,
        ReferralEmailOutboxRecord,
    )
    from persistence.models_auth import FirebaseIdentityRecord
    from persistence.models_offers import CommercialOfferRecord

    session = bind_test_session()
    for model in (
        ReferralEmailOutboxRecord,
        ReferralEmailConsentRecord,
        FirebaseIdentityRecord,
        OfferEntitlementGrantRecord,
        OfferConversionRecord,
        OfferAttributionRecord,
        CommercialOfferRecord,
        ReferralRecord,
        ExternalProviderRecord,
    ):
        session.execute(delete(model))
    session.commit()
    monkeypatch.setattr(accounts_repo, "make_live_session", lambda: session)
    monkeypatch.setattr(attribution_repo, "make_live_session", lambda: session)
    monkeypatch.setattr(offers_repo, "make_live_session", lambda: session)
    import persistence.repositories_auth as auth_repo
    monkeypatch.setattr(auth_repo, "make_live_session", lambda: session)
    return session


@pytest.fixture()
def offer_fixture(store):
    from persistence.repositories_accounts import ExternalProviderRepository
    from persistence.repositories_offers import OfferRepository

    ExternalProviderRepository().register(
        provider_id="prov-skro", name="Provider Test",
        provider_type="funded-prop", referral_program="affiliate",
        tracking_method="affiliate_code",
        verification_method="operator-review",
        affiliate_code="TEST-CODE",
        tracking_url="https://provider.test/new?affiliateCode={affiliate_code}",
    )
    repo = OfferRepository()
    oid = repo.create(
        title="Skro Test",
        provider_id="prov-skro",
        grant_kind="product",
        grant_ref="challenge_basic",
        referral_code="SKRO",
        conditions={"requires_verification": True},
        starts_at=0.0,
        ends_at=0.0,
        max_redemptions=0,
        created_by="test",
        note="",
        status="active",
    )["offer_id"]
    yield oid


@pytest.fixture()
def webhook_secret(monkeypatch):
    """A conversion grants an entitlement, so it must be signed.

    The service reads the secret from its instance, which was built at import
    time; monkeypatch restores it after the test so one suite cannot turn
    signature enforcement off for another.
    """
    import governance.attribution.service as svc_mod

    monkeypatch.setattr(svc_mod.attribution_service.skro, "secret", "testsecret")
    return "testsecret"


def _post_signed(client, payload, secret="testsecret", signature=None):
    """POST a webhook with the HMAC over the exact bytes TestClient sends."""
    raw = json.dumps(payload).encode("utf-8")
    sig = signature or hmac.new(secret.encode("utf-8"), raw, sha256).hexdigest()
    return client.post(
        "/webhooks/referrals/skro",
        content=raw,
        headers={"Content-Type": "application/json", "X-Skro-Signature": sig},
    )


def _link_verified_email(user_id):
    from persistence.repositories_auth import FirebaseIdentityRepository

    return FirebaseIdentityRepository().link(
        firebase_uid=f"firebase-{user_id}",
        user_id=user_id,
        email=f"{user_id}@verified.test",
        email_verified=True,
    )


def test_create_referral_link_does_not_grant(client, acting_user, offer_fixture):
    from governance.products import products

    r = client.post(f"/offers/{offer_fixture}/referral-link")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["attribution"]["tracking_url"]
    assert products.has(acting_user, "challenge_basic") is False


def test_my_attributions_lists_it(client, acting_user, offer_fixture):
    client.post(f"/offers/{offer_fixture}/referral-link")
    r = client.get("/offers/attributions/me")
    assert r.status_code == 200
    assert len(r.json()["attributions"]) >= 1
    assert r.json()["attributions"][0]["reminder_opt_in"] is False


def test_reminder_requires_verified_email_and_explicit_consent(
        client, acting_user, offer_fixture):
    link = client.post(f"/offers/{offer_fixture}/referral-link")
    aid = link.json()["attribution"]["attribution_id"]

    refused = client.put(
        f"/offers/attributions/{aid}/reminder-consent",
        json={"enabled": True})
    assert refused.status_code == 409
    assert refused.json()["reason"] == "verified_email_required"
    from persistence.repositories_attribution import ReferralEmailRepository

    assert ReferralEmailRepository().get_by_event(
        f"referral-reminder:{aid}", "referral_reminder") is None
    assert client.get("/offers/attributions/me").json()["attributions"][0][
        "reminder_opt_in"] is False

    _link_verified_email(acting_user)
    enabled = client.put(
        f"/offers/attributions/{aid}/reminder-consent",
        json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["reminder"]["enabled"] is True
    assert enabled.json()["reminder"]["status"] == "queued"
    assert enabled.json()["reminder"]["send_after"] >= time.time() + 86390
    assert "recipient" not in enabled.json()["reminder"]

    from persistence.repositories_attribution import ReferralEmailRepository

    queued = ReferralEmailRepository().get_by_event(
        f"referral-reminder:{aid}", "referral_reminder")
    assert queued is not None
    assert queued["status"] == "queued"
    assert queued["recipient"] == f"{acting_user}@verified.test"

    revoked = client.put(
        f"/offers/attributions/{aid}/reminder-consent",
        json={"enabled": False})
    assert revoked.status_code == 200
    assert revoked.json()["reminder"]["enabled"] is False
    assert revoked.json()["reminder"]["status"] == "cancelled"
    assert client.get("/offers/attributions/me").json()["attributions"][0][
        "reminder_opt_in"] is False

    cancelled = ReferralEmailRepository().get_by_event(
        f"referral-reminder:{aid}", "referral_reminder")
    assert cancelled["status"] == "cancelled"
    assert cancelled["recipient"] == ""
    assert cancelled["payload"] == {}


def test_reminder_consent_is_owner_scoped_and_expiry_bounded(
        client, acting_user, offer_fixture, store, monkeypatch):
    from persistence.repositories_attribution import OfferAttributionRepository

    link = client.post(f"/offers/{offer_fixture}/referral-link")
    aid = link.json()["attribution"]["attribution_id"]
    _link_verified_email(acting_user)

    monkeypatch.setattr("operations.api.owner_scope", lambda: "another-user")
    foreign = client.put(
        f"/offers/attributions/{aid}/reminder-consent",
        json={"enabled": True})
    assert foreign.status_code == 404

    monkeypatch.setattr("operations.api.owner_scope", lambda: acting_user)
    OfferAttributionRepository().update_status(
        aid, "pending", expires_at=time.time() + 23 * 60 * 60)
    too_late = client.put(
        f"/offers/attributions/{aid}/reminder-consent",
        json={"enabled": True})
    assert too_late.status_code == 409
    assert too_late.json()["reason"] == "reminder_window_too_short"


def test_webhook_never_grants_without_manual_review(client, acting_user,
                                                    offer_fixture,
                                                    webhook_secret,
                                                    monkeypatch):
    from governance.products import products

    link = client.post(f"/offers/{offer_fixture}/referral-link")
    assert link.status_code == 200
    aid = link.json()["attribution"]["attribution_id"]
    assert link.json()["attribution"]["tracking_url"] == (
        "https://provider.test/new?affiliateCode=TEST-CODE")
    _link_verified_email(acting_user)
    consent = client.put(
        f"/offers/attributions/{aid}/reminder-consent",
        json={"enabled": True})
    assert consent.status_code == 200
    payload = {"conversion_id": "conv-1", "click_id": "click-1", "sub1": acting_user, "sub2": offer_fixture, "sub3": aid, "event": "signup_success"}
    r = _post_signed(client, payload)
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["reason"] == "manual_verification_required"
    assert products.has(acting_user, "challenge_management") is False

    requested = client.post(
        f"/offers/{offer_fixture}/verification-request")
    assert requested.status_code == 200
    assert requested.json()["attribution"]["status"] == "pending_review"
    assert products.has(acting_user, "challenge_management") is False

    from governance.identity import SubscriptionPlan, identity

    operator = identity.create_user("operator@example.test", "Operator")
    identity.activate_subscription(
        operator.user_id, SubscriptionPlan.INSTITUTIONAL)
    # A second user exists now, so slice I4 turns enforcement on: the review
    # routes must be reached with a real session, exactly as an operator would.
    identity.set_password(operator.user_id, "operator-password-123")
    token = client.post("/auth/login", json={
        "email": operator.email,
        "password": "operator-password-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    monkeypatch.setattr(
        "operations.api._acting_actor", lambda: operator.user_id)
    review_queue = client.get("/offers/attributions/review", headers=headers)
    assert review_queue.status_code == 200
    assert review_queue.json()["count"] == 1
    assert review_queue.json()["reviews"][0]["user_email"] == (
        f"{acting_user}@x.co")

    approved = client.post(
        f"/offers/attributions/{aid}/review",
        json={"approved": True, "note": "confirmed in provider account"},
        headers=headers)
    assert approved.status_code == 200
    assert approved.json()["attribution"]["status"] == "granted"
    assert approved.json()["notification"]["queued"] is True
    assert approved.json()["reminder_cancelled"] is True
    entitlement = products.get(acting_user, "challenge_basic")
    assert entitlement is not None
    assert entitlement.source_event_key == f"offer-review:{aid}"
    assert entitlement.expires_at - entitlement.started_at == pytest.approx(
        30 * 86400)
    assert entitlement.grace_until == pytest.approx(entitlement.expires_at)

    repeated = client.post(
        f"/offers/attributions/{aid}/review",
        json={"approved": True, "note": "duplicate approval"},
        headers=headers)
    assert repeated.status_code == 200
    assert repeated.json()["existing"] is True
    assert products.get(acting_user, "challenge_basic").expires_at == (
        entitlement.expires_at)
    from persistence.repositories_attribution import ReferralEmailRepository

    congratulation = ReferralEmailRepository().get_by_event(
        f"offer-attribution:{aid}", "referral_congratulation")
    assert congratulation is not None
    assert congratulation["recipient"] == f"{acting_user}@verified.test"
    reminder = ReferralEmailRepository().get_by_event(
        f"referral-reminder:{aid}", "referral_reminder")
    assert reminder is not None
    assert reminder["status"] == "cancelled"
    assert reminder["recipient"] == ""

    r2 = _post_signed(client, payload)
    assert r2.status_code == 200
    assert r2.json()["ok"] is True


def test_declined_manual_review_does_not_grant(
        client, acting_user, offer_fixture, monkeypatch):
    from governance.identity import SubscriptionPlan, identity
    from governance.products import products

    link = client.post(
        f"/offers/{offer_fixture}/referral-link").json()["attribution"]
    requested = client.post(
        f"/offers/{offer_fixture}/verification-request")
    assert requested.status_code == 200

    operator = identity.create_user("operator@example.test", "Operator")
    identity.activate_subscription(
        operator.user_id, SubscriptionPlan.INSTITUTIONAL)
    # A second user turns enforcement on (slice I4); present a real session.
    identity.set_password(operator.user_id, "operator-password-123")
    token = client.post("/auth/login", json={
        "email": operator.email,
        "password": "operator-password-123"}).json()["token"]
    monkeypatch.setattr(
        "operations.api._acting_actor", lambda: operator.user_id)
    declined = client.post(
        f"/offers/attributions/{link['attribution_id']}/review",
        json={"approved": False, "note": "not found in provider account"},
        headers={"Authorization": f"Bearer {token}"})
    assert declined.status_code == 200
    assert declined.json()["attribution"]["status"] == "declined"
    assert products.has(acting_user, "challenge_management") is False


def test_expired_referral_cannot_be_submitted_for_review(
        client, acting_user, offer_fixture, store):
    from persistence.repositories_attribution import OfferAttributionRepository

    link = client.post(
        f"/offers/{offer_fixture}/referral-link").json()["attribution"]
    OfferAttributionRepository().update_status(
        link["attribution_id"], "pending", expires_at=time.time() - 1)

    response = client.post(
        f"/offers/{offer_fixture}/verification-request")
    assert response.status_code == 409
    assert response.json()["reason"] == "referral_link_expired"


def test_manual_review_routes_require_operator_entitlement(
        client, acting_user):
    assert client.get("/offers/attributions/review").status_code == 403
    response = client.post(
        "/offers/attributions/not-a-real-attribution/review",
        json={"approved": True})
    assert response.status_code == 403


def test_another_registered_provider_can_issue_its_own_link(
        client, acting_user, offer_fixture, store):
    from persistence.repositories_accounts import ExternalProviderRepository
    from persistence.repositories_offers import OfferRepository

    ExternalProviderRepository(store).register(
        provider_id="another-provider", name="Another Provider",
        provider_type="funded-prop", referral_program="affiliate",
        tracking_method="affiliate_code",
        verification_method="operator-review",
        affiliate_code="ALT-CODE",
        tracking_url="https://another.test/challenge?ref={affiliate_code}",
    )
    offer = OfferRepository(store).create(
        title="Second provider offer",
        provider_id="another-provider",
        grant_kind="product",
        grant_ref="challenge_basic",
        conditions={"requires_verification": True},
        created_by="test",
    )
    response = client.post(
        f"/offers/{offer['offer_id']}/referral-link")
    assert response.status_code == 200
    assert response.json()["attribution"]["tracking_url"] == (
        "https://another.test/challenge?ref=ALT-CODE")
    assert response.json()["attribution"]["provider"] == "another-provider"


def test_webhook_refuses_unsigned_event_when_no_secret(client, acting_user,
                                                       offer_fixture, monkeypatch):
    """No configured secret means no way to verify the sender -- refuse.

    The alternative (treating "unsigned" as trusted) would let an anonymous
    POST mint an entitlement, which is exactly what the link-click rule forbids.
    """
    from governance.attribution import attribution_service
    from governance.products import products

    monkeypatch.delenv("SKRO_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(attribution_service.skro, "secret", "")

    link = client.post(f"/offers/{offer_fixture}/referral-link")
    aid = link.json()["attribution"]["attribution_id"]
    payload = {"conversion_id": "conv-unsigned", "click_id": "click-u", "sub1": acting_user, "sub2": offer_fixture, "sub3": aid, "event": "signup_success"}
    r = client.post("/webhooks/referrals/skro", json=payload)
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert r.json()["reason"] == "webhook_secret_not_configured"
    assert products.has(acting_user, "challenge_basic") is False


def test_webhook_rejects_mismatched_user_offer(client, acting_user, offer_fixture,
                                               webhook_secret):
    link = client.post(f"/offers/{offer_fixture}/referral-link").json()
    aid = link["attribution"]["attribution_id"]
    payload = {"conversion_id": "conv-2", "click_id": "click-2", "sub1": "other-user", "sub2": offer_fixture, "sub3": aid, "event": "signup_success"}
    r = _post_signed(client, payload)
    assert r.json()["ok"] is False
    assert r.json()["reason"] in ("user_offer_mismatch", "attribution_not_found")


def test_webhook_rejects_bad_signature_when_secret_set(client, acting_user, offer_fixture, monkeypatch):
    monkeypatch.setenv("SKRO_WEBHOOK_SECRET", "testsecret")
    import governance.attribution.service as svc_mod
    import governance.attribution.skro as skro_mod

    monkeypatch.setattr(skro_mod.SkroClient, "secret", "testsecret")
    monkeypatch.setattr(svc_mod.attribution_service.skro, "secret", "testsecret")
    link = client.post(f"/offers/{offer_fixture}/referral-link")
    assert link.status_code == 200
    aid = link.json()["attribution"]["attribution_id"]
    payload = {"conversion_id": "conv-3", "click_id": "click-3", "sub1": acting_user, "sub2": offer_fixture, "sub3": aid, "event": "signup_success"}
    r = _post_signed(client, payload, signature="bad")
    assert r.json()["ok"] is False
    assert r.json()["reason"] == "invalid_signature"
