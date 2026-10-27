"""Attribution service: generate referral links, process Skro conversions, grant entitlements safely."""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict

from core.logging import get_logger
from governance.products import products
from persistence.repositories_attribution import (
    OfferAttributionRepository,
    OfferConversionRepository,
    OfferEntitlementGrantRepository,
)
from persistence.repositories_offers import OfferRepository

from .models import ConversionResult
from .skro import SkroClient, extract_skro_event

log = get_logger("governance.attribution")


class AttributionService:
    def __init__(self) -> None:
        self.attrs = OfferAttributionRepository()
        self.convs = OfferConversionRepository()
        self.grants = OfferEntitlementGrantRepository()
        self.offers = OfferRepository()
        self.skro = SkroClient()

    def create_referral_link(self, user_id: str, offer_id: str, expires_hours: int = 24 * 7) -> Dict[str, Any]:
        offer = self.offers.get(offer_id)
        if not offer or offer.get("status") != "active":
            return {"ok": False, "error": "offer_unavailable"}
        # Don't duplicate pending attribution for same user/offer
        existing = self.attrs.get_by_user_offer(user_id, offer_id)
        if existing and existing.get("status") == "pending":
            return {"ok": True, "attribution": existing, "existing": True}
        now = time.time()
        aid = uuid.uuid4().hex
        tracking_url = self.skro.build_url(aid, user_id, offer_id)
        rec = self.attrs.create(
            {
                "attribution_id": aid,
                "user_id": user_id,
                "offer_id": offer_id,
                "provider": "skro",
                "campaign_id": self.skro.campaign_id,
                "tracking_url": tracking_url,
                "sub1": user_id,
                "sub2": offer_id,
                "sub3": aid,
                "status": "pending",
                "expires_at": now + expires_hours * 3600,
                "converted_at": 0.0,
                "granted_at": 0.0,
            }
        )
        return {"ok": True, "attribution": rec, "existing": False}

    def my_attributions(self, user_id: str) -> Dict[str, Any]:
        return {"ok": True, "attributions": self.attrs.list_for_user(user_id)}

    def process_skro_webhook(self, payload: Dict[str, Any], raw_bytes: bytes = b"", signature: str = "") -> ConversionResult:
        # A conversion grants an entitlement, so "unsigned" must never mean
        # "trusted". Without a configured secret there is no way to tell the
        # provider from an anonymous POST, and the honest answer is to refuse
        # the webhook entirely rather than grant on an unverifiable event.
        secret = getattr(self.skro, "secret", "") or os.getenv("SKRO_WEBHOOK_SECRET", "")
        if not secret:
            log.warning("skro webhook refused: no webhook secret configured")
            return ConversionResult(ok=False, reason="webhook_secret_not_configured")
        if not self.skro.verify_signature(raw_bytes, signature):
            return ConversionResult(ok=False, reason="invalid_signature")
        evt = extract_skro_event(payload)
        conversion_id = evt["conversion_id"] or f"skro:{uuid.uuid4().hex}"
        if self.convs.get(conversion_id):
            return ConversionResult(ok=True, reason="already_processed", conversion_id=conversion_id)
        attribution_id = evt["attribution_id"]
        user_id = evt["user_id"]
        offer_id = evt["offer_id"]
        click_id = evt["click_id"]
        attr = self.attrs.get_by_id(attribution_id) if attribution_id else None
        if not attr:
            self.convs.record(
                {
                    "conversion_id": conversion_id,
                    "attribution_id": attribution_id,
                    "click_id": click_id,
                    "offer_id": offer_id,
                    "user_id": user_id,
                    "provider": "skro",
                    "event_type": evt["event"] or evt["status"],
                    "raw_payload": json.dumps(payload, ensure_ascii=False),
                    "verified": 0,
                    "matched": 0,
                    "reason": "attribution_not_found",
                }
            )
            return ConversionResult(ok=False, reason="attribution_not_found", conversion_id=conversion_id)
        if attr.get("user_id") != user_id or attr.get("offer_id") != offer_id:
            self.convs.record(
                {
                    "conversion_id": conversion_id,
                    "attribution_id": attribution_id,
                    "click_id": click_id,
                    "offer_id": offer_id,
                    "user_id": user_id,
                    "provider": "skro",
                    "event_type": evt["event"] or evt["status"],
                    "raw_payload": json.dumps(payload, ensure_ascii=False),
                    "verified": 0,
                    "matched": 0,
                    "reason": "user_offer_mismatch",
                }
            )
            return ConversionResult(ok=False, reason="user_offer_mismatch", conversion_id=conversion_id)
        if attr.get("status") == "granted":
            self.convs.record(
                {
                    "conversion_id": conversion_id,
                    "attribution_id": attribution_id,
                    "click_id": click_id,
                    "offer_id": offer_id,
                    "user_id": user_id,
                    "provider": "skro",
                    "event_type": evt["event"] or evt["status"],
                    "raw_payload": json.dumps(payload, ensure_ascii=False),
                    "verified": 1,
                    "matched": 1,
                    "reason": "already_granted",
                }
            )
            return ConversionResult(ok=True, reason="already_granted", conversion_id=conversion_id)
        if self.grants.has_grant(attribution_id, offer_id):
            self.attrs.mark_granted(attribution_id)
            self.convs.record(
                {
                    "conversion_id": conversion_id,
                    "attribution_id": attribution_id,
                    "click_id": click_id,
                    "offer_id": offer_id,
                    "user_id": user_id,
                    "provider": "skro",
                    "event_type": evt["event"] or evt["status"],
                    "raw_payload": json.dumps(payload, ensure_ascii=False),
                    "verified": 1,
                    "matched": 1,
                    "reason": "grant_exists",
                }
            )
            return ConversionResult(ok=True, reason="grant_exists", conversion_id=conversion_id)
        offer = self.offers.get(offer_id)
        if not offer:
            self.convs.record(
                {
                    "conversion_id": conversion_id,
                    "attribution_id": attribution_id,
                    "click_id": click_id,
                    "offer_id": offer_id,
                    "user_id": user_id,
                    "provider": "skro",
                    "event_type": evt["event"] or evt["status"],
                    "raw_payload": json.dumps(payload, ensure_ascii=False),
                    "verified": 0,
                    "matched": 0,
                    "reason": "offer_missing",
                }
            )
            return ConversionResult(ok=False, reason="offer_missing", conversion_id=conversion_id)
        self.attrs.mark_converted(attribution_id, click_id)
        try:
            if offer.get("grant_kind") == "product" and offer.get("grant_ref"):
                try:
                    products.grant(user_id, offer["grant_ref"], charge_id=f"skro:{conversion_id}", actor="referral_webhook")
                except Exception:
                    from governance.identity import identity

                    identity.ensure_user(user_id)
                    products.grant(user_id, offer["grant_ref"], charge_id=f"skro:{conversion_id}", actor="referral_webhook")
                entitlement_ref = offer["grant_ref"]
            elif offer.get("grant_kind") == "plan" and offer.get("grant_ref"):
                from governance.identity import SubscriptionPlan, identity

                try:
                    plan = SubscriptionPlan(offer["grant_ref"])
                except Exception:
                    plan = offer["grant_ref"]
                identity.activate_subscription(user_id, plan, actor="referral_webhook")
                entitlement_ref = str(offer["grant_ref"])
            else:
                self.convs.record(
                    {
                        "conversion_id": conversion_id,
                        "attribution_id": attribution_id,
                        "click_id": click_id,
                        "offer_id": offer_id,
                        "user_id": user_id,
                        "provider": "skro",
                        "event_type": evt["event"] or evt["status"],
                        "raw_payload": json.dumps(payload, ensure_ascii=False),
                        "verified": 0,
                        "matched": 0,
                        "reason": "grant_kind_unknown",
                    }
                )
                return ConversionResult(ok=False, reason="grant_kind_unknown", conversion_id=conversion_id)
        except Exception as exc:
            log.exception("attribution grant failed")
            self.convs.record(
                {
                    "conversion_id": conversion_id,
                    "attribution_id": attribution_id,
                    "click_id": click_id,
                    "offer_id": offer_id,
                    "user_id": user_id,
                    "provider": "skro",
                    "event_type": evt["event"] or evt["status"],
                    "raw_payload": json.dumps(payload, ensure_ascii=False),
                    "verified": 0,
                    "matched": 0,
                    "reason": f"grant_exception:{exc}",
                }
            )
            return ConversionResult(ok=False, reason="grant_exception", conversion_id=conversion_id)
        grant_rec = self.grants.create(
            {
                "grant_id": uuid.uuid4().hex,
                "attribution_id": attribution_id,
                "conversion_id": conversion_id,
                "offer_id": offer_id,
                "user_id": user_id,
                "grant_kind": offer.get("grant_kind", ""),
                "grant_ref": offer.get("grant_ref", ""),
                "entitlement_ref": entitlement_ref,
                "charge_id": f"skro:{conversion_id}",
                "actor": "referral_webhook",
            }
        )
        self.attrs.mark_granted(attribution_id)
        self.convs.record(
            {
                "conversion_id": conversion_id,
                "attribution_id": attribution_id,
                "click_id": click_id,
                "offer_id": offer_id,
                "user_id": user_id,
                "provider": "skro",
                "event_type": evt["event"] or evt["status"],
                "raw_payload": json.dumps(payload, ensure_ascii=False),
                "verified": 1,
                "matched": 1,
                "reason": "granted",
            }
        )
        return ConversionResult(ok=True, reason="granted", grant=grant_rec, attribution_id=attribution_id, conversion_id=conversion_id)


attribution_service = AttributionService()
