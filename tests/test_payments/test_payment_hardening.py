"""Regression tests for payment webhook hardening + money-mutation idempotency.

These cover the guard-audit P0 items that were missing:

* a webhook is only honoured with a real signature (sandbox included) and a
  fresh timestamp, so a captured body cannot be replayed;
* a provider event is processed at most once, so a re-delivery cannot re-apply
  an entitlement grant or a refund;
* the money-moving HTTP routes are idempotent when a client supplies a retry
  key, so a lost response does not become a second charge.
"""

import hashlib
import hmac
import json
import os
import time

import pytest


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from operations.api import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _no_leaked_principal(monkeypatch):
    """Make this module hermetic; see test_payments.py for why this matters."""
    from governance.identity import identity

    monkeypatch.delenv("IDENTITY_PRIMARY_EMAIL", raising=False)
    users = dict(identity._users)
    subs = dict(identity._subscriptions)
    try:
        yield
    finally:
        identity._users.clear()
        identity._users.update(users)
        identity._subscriptions.clear()
        identity._subscriptions.update(subs)


def _user_id(client, plan="free") -> str:
    resp = client.post("/users", json={"email": f"{time.time_ns()}@x.co",
                                       "display_name": "hardening-test",
                                       "plan": plan})
    assert resp.status_code == 201
    uid = resp.json()["user_id"]
    os.environ["IDENTITY_PRIMARY_EMAIL"] = resp.json().get("email", "")
    return uid


def _signed(body: str, secret: str, ts: int | None = None) -> str:
    """A Stripe-style ``t=<ts>,v1=<hmac>`` signature over ``body``."""
    stamp = int(time.time()) if ts is None else int(ts)
    mac = hmac.new(secret.encode(), f"{stamp}.{body}".encode(),
                   hashlib.sha256).hexdigest()
    return f"t={stamp},v1={mac}"


# -- Webhook authenticity ------------------------------------------------


def test_sandbox_webhook_is_refused_when_no_secret_is_enrolled():
    """A default sandbox provider must not accept an unsigned event.

    Sandbox charges confirm inline, so there is no legitimate unsigned webhook
    path. Accepting one let any caller that knew a charge id flip its status
    through the public route.
    """
    from governance.payments import (
        PaymentLockedError, PaymentService, SandboxPaymentProvider)

    prov = SandboxPaymentProvider()  # no webhook secret
    svc = PaymentService(mode="sandbox", provider=prov)
    body = json.dumps({"id": "evt_1", "type": "charge.succeeded",
                       "data": {"object": {"id": "ch_x"}}})
    assert prov.verify_webhook(body, "") is False
    with pytest.raises(PaymentLockedError):
        svc.handle_webhook(body, "")


def test_api_webhook_refuses_unsigned_sandbox_event(client):
    body = json.dumps({"id": "evt_api", "type": "charge.succeeded",
                       "data": {"object": {"id": "ch_x"}}})
    resp = client.post("/payments/webhook", json={
        "provider": "sandbox", "payload": body, "signature": ""})
    assert resp.status_code == 409
    assert "signature" in resp.json()["detail"].lower()


def test_signed_webhook_with_stale_timestamp_is_refused():
    from governance.payments import StripePaymentProvider

    secret = "whsec_skew"
    prov = StripePaymentProvider(secret_key="sk_test_fake",
                                 webhook_secret=secret)
    body = json.dumps({"id": "evt_old", "type": "charge.succeeded"})
    stale = int(time.time()) - 10_000
    assert prov.verify_webhook(body, _signed(body, secret, ts=stale)) is False
    # The same body signed now is accepted, so the refusal is the clock and
    # not a broken signature.
    assert prov.verify_webhook(body, _signed(body, secret)) is True


def test_signed_sandbox_webhook_is_accepted_when_a_secret_is_enrolled():
    from governance.payments import PaymentService, SandboxPaymentProvider

    secret = "whsec_sandbox"
    prov = SandboxPaymentProvider(webhook_secret=secret)
    svc = PaymentService(mode="sandbox", provider=prov)
    body = json.dumps({"id": "evt_ok", "type": "charge.succeeded",
                       "data": {"object": {"id": "ch_unknown"}}})
    out = svc.handle_webhook(body, _signed(body, secret))
    assert out["received"] is True
    assert out["processed"] is False  # unknown charge, but it was trusted


# -- Webhook replay protection ------------------------------------------


def test_replayed_signed_event_is_deduplicated_and_grants_once():
    from governance.identity import SubscriptionPlan, identity
    from governance.payments import (
        PaymentService, PaymentStatus, _verify_hs256)

    secret = "whsec_replay"

    class FakeStripe:
        name = "stripe"
        _webhook_secret = secret

        def configured(self):
            return True

        def charge(self, amount_usd, description="", metadata=None):
            return {"ok": True, "charge_id": "ch_replay_1",
                    "status": "succeeded", "amount_usd": amount_usd}

        def refund(self, charge_id):
            return {"ok": True}

        def verify_webhook(self, payload, signature):
            return _verify_hs256(payload, signature, secret)

    user = identity.create_user(
        email=f"{time.time_ns()}@replay.co", display_name="replay",
        plan=SubscriptionPlan.FREE)
    svc = PaymentService(mode="live", live_allowed=True, provider=FakeStripe())
    pending = svc.charge(user.user_id, 399, plan="institutional")
    assert pending.status == PaymentStatus.PENDING

    body = json.dumps({"id": "evt_replay_1", "type": "charge.succeeded",
                       "data": {"object": {"id": "ch_replay_1"}}})
    sig = _signed(body, secret)

    first = svc.handle_webhook(body, sig)
    assert first["processed"] is True
    assert first["subscription_activated"] is True

    second = svc.handle_webhook(body, sig)
    assert second["processed"] is False
    assert second.get("duplicate") is True
    assert second["event_id"] == "evt_replay_1"

    wallet = svc.wallet(user.user_id)
    assert wallet["balance_usd"] == 399.0
    assert wallet["succeeded"] == 1


def test_product_grant_uses_verified_payment_event_id(monkeypatch):
    from governance.identity import SubscriptionPlan, identity
    from governance.payments import (
        PaymentService, PaymentStatus, _verify_hs256)
    from governance.products import products

    secret = "whsec_product_event"
    grants = []

    class FakeStripe:
        name = "stripe"
        _webhook_secret = secret

        def configured(self):
            return True

        def charge(self, amount_usd, description="", metadata=None):
            return {"ok": True, "charge_id": "ch_product_event",
                    "status": "succeeded", "amount_usd": amount_usd}

        def refund(self, charge_id):
            return {"ok": True}

        def verify_webhook(self, payload, signature):
            return _verify_hs256(payload, signature, secret)

    monkeypatch.setattr(
        products, "grant",
        lambda *args, **kwargs: grants.append(kwargs))
    user = identity.create_user(
        email=f"{time.time_ns()}@payment-product.test",
        display_name="payment-product",
        plan=SubscriptionPlan.FREE)
    service = PaymentService(
        mode="live", live_allowed=True, provider=FakeStripe())
    pending = service.charge(
        user.user_id, 9.99, product_id="challenge_basic")
    assert pending.status == PaymentStatus.PENDING

    event_id = "evt_product_event"
    body = json.dumps({
        "id": event_id,
        "type": "charge.succeeded",
        "data": {"object": {"id": pending.charge_id}},
    })
    result = service.handle_webhook(body, _signed(body, secret))

    assert result["product_activated"] is True
    assert grants[0]["source_event_key"] == f"payment:{event_id}"


def test_payment_webhook_replay_guard_is_durable_across_services():
    """A redelivery reaching a different service/worker is still a duplicate.

    Each service gets its own repository instance and its own in-memory set, so
    the only way the second one can know the event is the shared durable claim.
    This is the multi-worker / after-restart shape an in-memory set cannot cover.
    """
    from governance.identity import SubscriptionPlan, identity
    from governance.payments import PaymentService, _verify_hs256
    from persistence.repositories_accounts import PaymentWebhookEventRepository

    secret = "whsec_durable"

    class FakeStripe:
        name = "stripe"
        _webhook_secret = secret

        def configured(self):
            return True

        def charge(self, amount_usd, description="", metadata=None):
            return {"ok": True, "charge_id": "ch_durable",
                    "status": "succeeded", "amount_usd": amount_usd}

        def refund(self, charge_id):
            return {"ok": True}

        def verify_webhook(self, payload, signature):
            return _verify_hs256(payload, signature, secret)

    event_id = f"evt_durable_{time.time_ns()}"
    body = json.dumps({"id": event_id, "type": "charge.succeeded",
                       "data": {"object": {"id": "ch_durable"}}})
    sig = _signed(body, secret)

    user = identity.create_user(
        email=f"{time.time_ns()}@durable.co", display_name="durable",
        plan=SubscriptionPlan.FREE)
    first_svc = PaymentService(
        mode="live", live_allowed=True, provider=FakeStripe(),
        event_store=PaymentWebhookEventRepository())
    second_svc = PaymentService(
        mode="live", live_allowed=True, provider=FakeStripe(),
        event_store=PaymentWebhookEventRepository())
    first_svc.charge(user.user_id, 399, plan="institutional")

    first = first_svc.handle_webhook(body, sig)
    assert first["processed"] is True

    second = second_svc.handle_webhook(body, sig)
    assert second["processed"] is False
    assert second["duplicate"] is True
    assert second["event_id"] == event_id
    # The second service has an empty ledger, so even without the durable claim
    # it could not have applied a grant; the duplicate verdict is the guarantee.
    assert second_svc._webhook_events == set()


def test_payment_webhook_replay_claim_is_atomic():
    """The primary-key insert yields one winner and a definite duplicate."""
    from persistence.repositories_accounts import PaymentWebhookEventRepository

    event_id = f"evt_claim_{time.time_ns()}"
    first_claim = PaymentWebhookEventRepository().claim(event_id, "charge.succeeded")
    second_claim = PaymentWebhookEventRepository().claim(event_id, "charge.succeeded")
    assert first_claim is True
    assert second_claim is False


def test_payment_webhook_fails_closed_when_replay_store_unavailable():
    """No signed event is processed when its replay cannot be deduplicated."""
    from governance.identity import SubscriptionPlan, identity
    from governance.payments import (
        PaymentLockedError, PaymentService, PaymentStatus, _verify_hs256)

    secret = "whsec_failing_store"

    class FakeStripe:
        name = "stripe"
        _webhook_secret = secret

        def configured(self):
            return True

        def charge(self, amount_usd, description="", metadata=None):
            return {"ok": True, "charge_id": "ch_fail_store",
                    "status": "succeeded", "amount_usd": amount_usd}

        def refund(self, charge_id):
            return {"ok": True}

        def verify_webhook(self, payload, signature):
            return _verify_hs256(payload, signature, secret)

    class FailingStore:
        def claim(self, event_id, kind=""):
            raise RuntimeError("database is down")

    user = identity.create_user(
        email=f"{time.time_ns()}@failstore.co", display_name="fail-store",
        plan=SubscriptionPlan.FREE)
    svc = PaymentService(mode="live", live_allowed=True, provider=FakeStripe(),
                         event_store=FailingStore())
    pending = svc.charge(user.user_id, 399, plan="institutional")
    assert pending.status == PaymentStatus.PENDING

    body = json.dumps({"id": f"evt_fail_{time.time_ns()}",
                       "type": "charge.succeeded",
                       "data": {"object": {"id": "ch_fail_store"}}})
    with pytest.raises(PaymentLockedError, match="replay store unavailable"):
        svc.handle_webhook(body, _signed(body, secret))
    # Nothing moved: the charge stays pending and no grant was issued.
    assert svc.wallet(user.user_id)["pending"] == 1
    assert svc.wallet(user.user_id)["succeeded"] == 0


def test_production_payment_service_has_a_durable_replay_guard():
    """The live ``/payments/webhook`` singleton must not fall back to memory."""
    from governance.payments import payments_service

    assert payments_service._event_store is not None


# -- Money-mutation idempotency -----------------------------------------


def test_repeated_charge_with_same_key_charges_once(client):
    uid = _user_id(client)
    headers = {"Idempotency-Key": "idem-charge-1"}
    body = {"user_id": uid, "amount_usd": 49, "plan": "starter"}

    first = client.post("/payments/charge", json=body, headers=headers)
    second = client.post("/payments/charge", json=body, headers=headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["charge_id"] == first.json()["charge_id"]
    assert second.json().get("idempotent_replay") is True

    wallet = client.get(f"/payments/wallet/{uid}").json()
    assert wallet["balance_usd"] == 49.0
    assert wallet["succeeded"] == 1


def test_repeated_product_purchase_with_same_key_charges_once(client):
    uid = _user_id(client)
    headers = {"Idempotency-Key": "idem-product-1"}
    body = {"user_id": uid, "product_id": "challenge_basic"}

    first = client.post("/payments/product", json=body, headers=headers)
    second = client.post("/payments/product", json=body, headers=headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json().get("idempotent_replay") is True

    wallet = client.get(f"/payments/wallet/{uid}").json()
    assert wallet["succeeded"] == 1


def test_in_flight_idempotency_key_is_refused(client):
    uid = _user_id(client)
    from governance.payments import payments_service as svc

    key = "idem-inflight-1"
    assert svc.claim_mutation(uid, key) is True
    try:
        resp = client.post("/payments/charge",
                           json={"user_id": uid, "amount_usd": 49},
                           headers={"Idempotency-Key": key})
        assert resp.status_code == 409
        assert "in flight" in resp.json()["detail"]
    finally:
        svc.release_mutation(uid, key, None)


def test_a_failed_charge_frees_its_key_for_retry(client):
    """A refusal that moved no money must not poison the retry key."""
    uid = _user_id(client)
    headers = {"Idempotency-Key": "idem-retry-1"}

    bad = client.post("/payments/charge",
                      json={"user_id": uid, "amount_usd": 0},
                      headers=headers)
    assert bad.status_code == 400

    good = client.post("/payments/charge",
                       json={"user_id": uid, "amount_usd": 49, "plan": "starter"},
                       headers=headers)
    assert good.status_code == 200
    assert good.json()["status"] == "succeeded"
