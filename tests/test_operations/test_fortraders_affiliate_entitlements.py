"""Commission-backed ForTraders entitlements are signed and idempotent."""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def affiliate_store(monkeypatch):
    import persistence.repositories_accounts as accounts_repo
    import persistence.repositories_attribution as attribution_repo
    from persistence.db import bind_test_session
    from persistence.models_accounts import ExternalProviderRecord
    from persistence.models_attribution import (
        ForTradersAffiliateEntitlementRecord,
        ReferralEmailConsentRecord,
        ReferralEmailOutboxRecord,
    )
    from persistence.models_auth import FirebaseIdentityRecord
    from persistence.repositories_accounts import ExternalProviderRepository

    session = bind_test_session()
    session.execute(delete(ForTradersAffiliateEntitlementRecord))
    session.execute(delete(ReferralEmailOutboxRecord))
    session.execute(delete(ReferralEmailConsentRecord))
    session.execute(delete(FirebaseIdentityRecord))
    session.execute(delete(ExternalProviderRecord))
    session.commit()
    monkeypatch.setattr(accounts_repo, "make_live_session", lambda: session)
    monkeypatch.setattr(attribution_repo, "make_live_session", lambda: session)
    import persistence.repositories_auth as auth_repo
    monkeypatch.setattr(auth_repo, "make_live_session", lambda: session)
    ExternalProviderRepository(session).register(
        provider_id="fortraders",
        name="ForTraders",
        provider_type="funded-prop",
        referral_program="referral",
        tracking_method="referral_code",
        verification_method="verified-provider-purchase",
        affiliate_code="GL0TZ8VSBI",
        status="active",
    )
    yield session
    session.execute(delete(ForTradersAffiliateEntitlementRecord))
    session.execute(delete(ReferralEmailOutboxRecord))
    session.execute(delete(ReferralEmailConsentRecord))
    session.execute(delete(FirebaseIdentityRecord))
    session.execute(delete(ExternalProviderRecord))
    session.commit()
    session.close()


@pytest.fixture()
def affiliate_user(monkeypatch):
    import governance.identity as identity_module
    import governance.products as products_module
    from governance.identity import (
        SubscriptionPlan,
        SubscriptionStatus,
        User,
    )

    identity = identity_module.identity
    saved_identity = (
        identity._users, identity._subscriptions, identity._audit)
    saved_entitlements = products_module.products._entitlements
    identity._users = {}
    identity._subscriptions = {}
    identity._audit = []
    products_module.products._entitlements = {}
    monkeypatch.setattr(products_module, "_persist", lambda _ent: None)
    user = User(
        user_id="affiliate-customer",
        email="affiliate-customer@example.test",
        display_name="Affiliate customer",
        plan=SubscriptionPlan.FREE,
        subscription_status=SubscriptionStatus.ACTIVE,
    )
    identity._users[user.user_id] = user
    yield user.user_id
    identity._users, identity._subscriptions, identity._audit = saved_identity
    products_module.products._entitlements = saved_entitlements


@pytest.fixture()
def signing_secret(monkeypatch):
    import providers.fortraders_affiliate_entitlements as service_module

    class TestVault:
        @staticmethod
        def resolve(_slot):
            return "test-signing-secret"

    monkeypatch.setattr(service_module, "vault", TestVault())
    return "test-signing-secret"


def _request_body(user_id: str, commission_id: str = "commission-001",
                  commission_type: str = "first",
                  customer_id: str = "fortraders-customer-42") -> bytes:
    payload = {
        "event": "affiliate.entitlement",
        "entitlement_id": f"ent:{commission_id}",
        "commission_id": commission_id,
        "customer_id": customer_id,
        "customer_ref": user_id,
        "referral_code": "GL0TZ8VSBI",
        "commission_type": commission_type,
        "commission_amount": 1.50,
        "purchase_price": 9.99,
        "commission_occurred_at": datetime.now(
            timezone.utc).isoformat(timespec="seconds"),
        "product": "Challenge package",
        "product_id": "challenge_basic",
        "plan": "challenge-access",
        "service": "challenge",
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def _post(client, body: bytes, secret: str, commission_id: str,
          timestamp: int | None = None):
    from providers.webhooks import sign_payload

    timestamp = int(time.time()) if timestamp is None else timestamp
    signature = sign_payload(secret, timestamp=timestamp, body=body)
    return client.post(
        "/webhooks/fortraders/affiliate-entitlement",
        content=body,
        headers={
            "X-FT-Signature": signature,
            "X-FT-Timestamp": str(timestamp),
            "X-FT-Event": "affiliate.entitlement",
            "Idempotency-Key": f"ent:{commission_id}",
            "Content-Type": "application/json",
        },
    )


def test_verified_first_commission_grants_catalog_duration_at_zero_price(
    client, affiliate_store, affiliate_user, signing_secret
):
    import governance.products as products_module
    from persistence.repositories_attribution import (
        ForTradersAffiliateEntitlementRepository,
        ReferralEmailRepository,
    )
    from persistence.repositories_auth import FirebaseIdentityRepository

    FirebaseIdentityRepository().link(
        firebase_uid="firebase-affiliate-customer",
        user_id=affiliate_user,
        email="affiliate-customer@verified.test",
        email_verified=True,
    )
    request_body = _request_body(affiliate_user)
    response = _post(
        client, request_body, signing_secret, "commission-001")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "granted"
    entitlement = products_module.products.get(
        affiliate_user, "challenge_basic")
    assert entitlement is not None
    assert entitlement.source_event_key == (
        "ft_affiliate:commission-001")
    assert entitlement.price_usd == 0
    assert entitlement.expires_at - entitlement.started_at == pytest.approx(
        30 * 24 * 60 * 60)
    saved = ForTradersAffiliateEntitlementRepository().get_by_commission_id(
        "commission-001")
    assert saved is not None
    assert saved["status"] == "granted"
    assert saved["payload_hash"] == hashlib.sha256(request_body).hexdigest()
    assert body["notification"]["queued"] is True
    congratulation = ReferralEmailRepository().get_by_event(
        "fortraders-commission:commission-001", "referral_congratulation")
    assert congratulation is not None
    assert congratulation["recipient"] == "affiliate-customer@verified.test"


def test_parser_generated_commission_id_is_accepted_by_entitlement_webhook(
    client, affiliate_store, affiliate_user, signing_secret
):
    from ft_affiliate.parser import parse_visible_page
    from persistence.repositories_auth import FirebaseIdentityRepository

    FirebaseIdentityRepository().link(
        firebase_uid="firebase-affiliate-customer",
        user_id=affiliate_user,
        email="affiliate-customer@verified.test",
        email_verified=True,
    )
    commission = parse_visible_page({
        "headers": [
            "Customer ID",
            "Commission Type",
            "Amount",
            "Purchase Price",
            "Product",
            "Date",
        ],
        "rows": [
            ["1042", "first", "12.50", "250.00", "Challenge Basic",
             "2026-10-28"]
        ],
    }).commissions[0]
    request_body = _request_body(
        affiliate_user,
        commission.commission_id,
        commission.commission_type,
        commission.customer_id,
    )

    response = _post(
        client, request_body, signing_secret, commission.commission_id)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "granted"
    assert response.json()["entitlement_id"] == (
        f"ent:{commission.commission_id}")


def test_replay_is_idempotent_and_never_grants_first_purchase_twice(
    client, affiliate_store, affiliate_user, signing_secret
):
    from persistence.repositories_auth import FirebaseIdentityRepository

    FirebaseIdentityRepository().link(
        firebase_uid="firebase-affiliate-customer",
        user_id=affiliate_user,
        email="affiliate-customer@verified.test",
        email_verified=True,
    )
    body = _request_body(affiliate_user)
    first = _post(client, body, signing_secret, "commission-001")
    replay = _post(client, body, signing_secret, "commission-001")

    assert first.status_code == replay.status_code == 200
    assert first.json()["status"] == "granted"
    assert replay.json()["status"] == "duplicate"
    assert first.json()["notification"]["existing"] is False
    assert replay.json()["notification"]["existing"] is True
    second_commission = _post(
        client, _request_body(
            affiliate_user, "commission-002",
            customer_id="different-fortraders-customer"),
        signing_secret, "commission-002")
    assert second_commission.status_code == 200
    assert second_commission.json()["status"] == "duplicate"


def test_unverified_email_never_receives_a_congratulation(
    client, affiliate_store, affiliate_user, signing_secret
):
    from persistence.repositories_attribution import ReferralEmailRepository

    response = _post(
        client, _request_body(affiliate_user), signing_secret,
        "commission-001")

    assert response.status_code == 200
    assert response.json()["status"] == "granted"
    assert response.json()["notification"] == {
        "queued": False,
        "reason": "verified_email_required",
    }
    assert ReferralEmailRepository().get_by_event(
        "fortraders-commission:commission-001",
        "referral_congratulation",
    ) is None


def test_stale_signed_delivery_and_changed_replay_are_refused(
    client, affiliate_store, affiliate_user, signing_secret
):
    body = _request_body(affiliate_user)
    stale = _post(
        client, body, signing_secret, "commission-001",
        timestamp=int(time.time()) - 301)
    assert stale.status_code == 401
    assert stale.json()["reason"] == "stale_timestamp"

    accepted = _post(client, body, signing_secret, "commission-001")
    payload = json.loads(body)
    payload["purchase_price"] = 10.99
    changed = json.dumps(
        payload, sort_keys=True, separators=(",", ":")).encode()
    conflict = _post(client, changed, signing_secret, "commission-001")
    assert accepted.status_code == 200
    assert conflict.status_code == 409
    assert conflict.json()["reason"] == "commission_payload_conflict"


def test_missing_signing_secret_fails_closed(
    client, affiliate_store, affiliate_user, signing_secret, monkeypatch
):
    import providers.fortraders_affiliate_entitlements as service_module

    class EmptyVault:
        @staticmethod
        def resolve(_slot):
            return ""

    monkeypatch.setattr(service_module, "vault", EmptyVault())
    response = _post(
        client, _request_body(affiliate_user), signing_secret,
        "commission-001")

    assert response.status_code == 401
    assert response.json()["reason"] == "no_signing_secret"


def test_oversized_delivery_is_rejected_before_json_parsing(client):
    response = client.post(
        "/webhooks/fortraders/affiliate-entitlement",
        content=b"x" * 65537,
    )

    assert response.status_code == 413
    assert response.json()["reason"] == "body_too_large"


def test_registered_provider_signing_secret_can_be_enrolled_in_vault(
    client, affiliate_store, monkeypatch
):
    import governance.identity as identity_module
    import core.secrets_vault as vault_module

    identity = identity_module.identity
    saved_users = identity._users
    identity._users = {}
    values = {}

    class TestVault:
        @staticmethod
        def exists(slot):
            return slot in values

        @staticmethod
        def set(slot, value):
            values[slot] = value

        @staticmethod
        def delete(slot):
            return values.pop(slot, None) is not None

    monkeypatch.setattr(vault_module, "vault", TestVault())
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    try:
        unregistered = client.put(
            "/secrets/webhook.unregistered.signing_secret",
            json={"value": "should-not-be-stored"})
        assert unregistered.status_code == 400
        enrolled = client.put(
            "/secrets/webhook.fortraders.signing_secret",
            json={"value": "test-signing-secret"})
        assert enrolled.status_code == 200
        assert enrolled.json()["set"] is True
        assert "test-signing-secret" not in enrolled.text
        revoked = client.delete(
            "/secrets/webhook.fortraders.signing_secret")
        assert revoked.status_code == 200
        assert revoked.json()["removed"] is True
    finally:
        identity._users = saved_users


def test_seeded_fortraders_provider_has_no_fixed_referral_reward(
    affiliate_store,
):
    from persistence.repositories_accounts import ExternalProviderRepository
    from providers.seed import seed_default_providers

    seeded = seed_default_providers(ExternalProviderRepository(affiliate_store))

    assert seeded[0]["provider_id"] == "fortraders"
    assert seeded[0]["referral_reward_product"] == ""


def test_nonfirst_commission_is_refused(
    client, affiliate_store, affiliate_user, signing_secret,
):
    payload = json.loads(_request_body(
        affiliate_user, commission_type="subsequent"))
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    response = _post(client, body, signing_secret, "commission-001")

    assert response.status_code == 400
    assert response.json()["reason"] == "commission_type_not_eligible"


def test_unclaimed_customer_ref_is_refused(
    client, affiliate_store, signing_secret,
):
    payload = json.loads(_request_body("not-a-registered-user"))
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    response = _post(client, body, signing_secret, "commission-001")

    assert response.status_code == 400
    assert response.json()["reason"] == "unknown_customer_ref"
    assert response.json()["status"] == "rejected"
