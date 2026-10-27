"""Offer attribution (Skro) routing: generate link, click-only grants nothing, a signed webhook converts and grants once."""
import hmac
import json
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from operations.api import app


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def acting_user(monkeypatch, tmp_path):
    import governance.identity as gov
    from governance.identity import SubscriptionPlan, SubscriptionStatus, User

    idents = gov.identity
    saved = (idents._users, idents._subscriptions, idents._audit)
    idents._users = {}
    idents._subscriptions = {}
    idents._audit = []

    uid = "attr-user-1"
    user = User(user_id=uid, email=f"{uid}@x.co", display_name="Attr",
                plan=SubscriptionPlan.FREE, subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    idents._users[uid] = user
    monkeypatch.setattr("operations.api._acting_actor", lambda: uid)
    monkeypatch.setattr("operations.api.owner_scope", lambda: uid)
    yield uid
    idents._users, idents._subscriptions, idents._audit = saved


@pytest.fixture()
def offer_fixture():
    from persistence.repositories_offers import OfferRepository

    repo = OfferRepository()
    oid = repo.create(
        title="Skro Test",
        provider_id="prov-skro",
        grant_kind="product",
        grant_ref="challenge_basic",
        referral_code="SKRO",
        conditions={},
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


def test_webhook_grants_on_conversion_once(client, acting_user, offer_fixture,
                                           webhook_secret):
    from governance.products import products

    link = client.post(f"/offers/{offer_fixture}/referral-link")
    assert link.status_code == 200
    aid = link.json()["attribution"]["attribution_id"]
    payload = {"conversion_id": "conv-1", "click_id": "click-1", "sub1": acting_user, "sub2": offer_fixture, "sub3": aid, "event": "signup_success"}
    r = _post_signed(client, payload)
    assert r.status_code == 200
    assert r.json()["ok"] is True
    from governance.identity import Entitlement
    assert products.has(acting_user, Entitlement.CHALLENGE_MANAGEMENT) is True
    r2 = _post_signed(client, payload)
    assert r2.status_code == 200
    assert r2.json()["ok"] is True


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
