"""Provider attribution links and operator-reviewed offer entitlements."""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict
from urllib.parse import quote

from core.logging import get_logger
from governance.products import get_product, products
from persistence.repositories_attribution import (
    OfferAttributionRepository,
    OfferConversionRepository,
    OfferEntitlementGrantRepository,
    ReferralEmailRepository,
)
from persistence.repositories_accounts import ExternalProviderRepository
from persistence.repositories_offers import OfferRepository

from .email import queue_congratulation, reminder_payload, verified_email_for
from .models import ConversionResult
from .skro import SkroClient, extract_skro_event

log = get_logger("governance.attribution")
REMINDER_DELAY_SECONDS = 24 * 60 * 60


class AttributionService:
    def __init__(self) -> None:
        self.attrs = OfferAttributionRepository()
        self.convs = OfferConversionRepository()
        self.grants = OfferEntitlementGrantRepository()
        self.offers = OfferRepository()
        self.providers = ExternalProviderRepository()
        self.emails = ReferralEmailRepository()
        self.skro = SkroClient()

    def create_referral_link(self, user_id: str, offer_id: str, expires_hours: int = 24 * 7) -> Dict[str, Any]:
        offer = self.offers.get(offer_id)
        if not offer or offer.get("status") != "active":
            return {"ok": False, "error": "offer_unavailable"}
        if not _requires_manual_verification(offer):
            return {"ok": False, "error": "manual_verification_required"}
        provider = self.providers.get(str(offer.get("provider_id") or ""))
        if not provider or provider.get("status") != "active":
            return {"ok": False, "error": "provider_unavailable"}
        tracking_url = str(provider.get("tracking_url") or "").strip()
        affiliate_code = str(provider.get("affiliate_code") or "").strip()
        if "{affiliate_code}" in tracking_url:
            if not affiliate_code:
                return {"ok": False, "error": "provider_affiliate_code_missing"}
            tracking_url = tracking_url.replace(
                "{affiliate_code}", quote(affiliate_code, safe=""))
        elif affiliate_code:
            return {"ok": False, "error": "provider_tracking_template_missing"}
        if not tracking_url.startswith(("https://", "http://")):
            return {"ok": False, "error": "provider_tracking_url_missing"}
        # Don't duplicate pending attribution for same user/offer
        existing = self.attrs.get_by_user_offer(user_id, offer_id)
        if existing:
            expiry = float(existing.get("expires_at") or 0.0)
            if (
                existing.get("status") == "pending_review"
                or not expiry
                or expiry >= time.time()
            ):
                return {"ok": True, "attribution": existing, "existing": True}
            self.attrs.update_status(existing["attribution_id"], "expired")
        if self.grants.has_grant_for_user_offer(user_id, offer_id):
            return {"ok": False, "error": "offer_already_granted"}
        now = time.time()
        aid = uuid.uuid4().hex
        rec = self.attrs.create(
            {
                "attribution_id": aid,
                "user_id": user_id,
                "offer_id": offer_id,
                "provider": str(offer["provider_id"]),
                "campaign_id": str(offer.get("referral_code") or ""),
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

    def request_manual_review(self, user_id: str, offer_id: str) -> Dict[str, Any]:
        offer = self.offers.get(offer_id)
        if not offer or not _requires_manual_verification(offer):
            return {"ok": False, "error": "manual_verification_not_required"}
        attr = self.attrs.get_by_user_offer(user_id, offer_id)
        if not attr:
            return {"ok": False, "error": "referral_link_required"}
        if attr.get("expires_at") and float(attr["expires_at"]) < time.time():
            return {"ok": False, "error": "referral_link_expired"}
        if attr.get("status") == "pending_review":
            return {"ok": True, "attribution": attr, "existing": True}
        if attr.get("status") != "pending":
            return {"ok": False, "error": "referral_not_reviewable"}
        updated = self.attrs.update_status(
            attr["attribution_id"], "pending_review",
            converted_at=time.time())
        if updated is None:
            return {"ok": False, "error": "attribution_not_found"}
        return {"ok": True, "attribution": updated, "existing": False}

    def pending_manual_reviews(self) -> Dict[str, Any]:
        reviews = []
        from governance.identity import identity

        for attr in self.attrs.list_pending_review():
            offer = self.offers.get(attr["offer_id"])
            user = identity.get_user(attr["user_id"])
            product = get_product(str((offer or {}).get("grant_ref") or ""))
            reviews.append({
                **attr,
                "offer_title": str((offer or {}).get("title") or ""),
                "provider_id": str((offer or {}).get("provider_id") or ""),
                "grant_kind": str((offer or {}).get("grant_kind") or ""),
                "grant_ref": str((offer or {}).get("grant_ref") or ""),
                "duration_days": (
                    product.duration_days if product is not None else None),
                "user_email": str(getattr(user, "email", "") or ""),
            })
        return {"ok": True, "reviews": reviews, "count": len(reviews)}

    def review_manual_attribution(
            self, attribution_id: str, *, approved: bool,
            actor: str, note: str = "") -> Dict[str, Any]:
        attr = self.attrs.get_by_id(attribution_id)
        if not attr:
            return {"ok": False, "error": "attribution_not_found"}
        if attr.get("status") == "granted" and approved:
            return {"ok": True, "attribution": attr, "existing": True}
        if attr.get("status") != "pending_review":
            return {"ok": False, "error": "attribution_not_pending_review"}
        offer = self.offers.get(attr["offer_id"])
        if not offer or not _requires_manual_verification(offer):
            return {"ok": False, "error": "manual_verification_not_required"}
        if not approved:
            updated = self.attrs.update_status(
                attribution_id, "declined", converted_at=time.time())
            if updated is None:
                return {"ok": False, "error": "attribution_not_found"}
            return {"ok": True, "attribution": updated, "existing": False}
        if offer.get("grant_kind") != "product":
            return {"ok": False, "error": "manual_review_product_grant_required"}
        product_id = str(offer.get("grant_ref") or "")
        product = get_product(product_id)
        if product is None:
            return {"ok": False, "error": "grant_target_missing"}
        conversion_id = f"manual:{attribution_id}"
        if self.grants.has_grant(attribution_id, attr["offer_id"]):
            self.attrs.mark_granted(attribution_id)
            reminder_cancelled = self._cancel_reminder(attribution_id)
            notification = self._queue_congratulation(
                attr, offer, product_id, product.name, product.duration_days)
            return {
                "ok": True,
                "attribution": self.attrs.get_by_id(attribution_id),
                "notification": notification,
                "reminder_cancelled": reminder_cancelled,
                "existing": True,
            }
        charge_id = f"offer-review:{attribution_id}"
        current = products.get(attr["user_id"], product_id)
        if (current is not None and products.has(
                attr["user_id"], product.entitlement)
                and current.charge_id != charge_id):
            return {"ok": False, "error": "product_already_active"}
        try:
            products.grant(
                attr["user_id"], product_id,
                charge_id=charge_id,
                actor="manual_referral_review", price_usd=0.0,
                duration_days=product.duration_days,
                note=f"manual verification approved by {actor}: {note}".strip(),
                source_event_key=f"offer-review:{attribution_id}",
            )
            grant = self.grants.create({
                "grant_id": uuid.uuid4().hex,
                "attribution_id": attribution_id,
                "conversion_id": conversion_id,
                "offer_id": attr["offer_id"],
                "user_id": attr["user_id"],
                "grant_kind": offer["grant_kind"],
                "grant_ref": product_id,
                "entitlement_ref": product_id,
                "charge_id": f"offer-review:{attribution_id}",
                "actor": actor,
            })
        except Exception:
            log.exception("manual referral review grant failed")
            raise
        updated = self.attrs.mark_granted(attribution_id)
        reminder_cancelled = self._cancel_reminder(attribution_id)
        notification = self._queue_congratulation(
            attr, offer, product_id, product.name, product.duration_days)
        return {
            "ok": True,
            "attribution": updated,
            "grant": grant,
            "notification": notification,
            "reminder_cancelled": reminder_cancelled,
            "existing": False,
        }

    def my_attributions(self, user_id: str) -> Dict[str, Any]:
        return {"ok": True, "attributions": self.attrs.list_for_user(user_id)}

    def set_reminder_consent(
            self, user_id: str, attribution_id: str, *, enabled: bool
            ) -> Dict[str, Any]:
        attr = self.attrs.get_by_id(attribution_id)
        if not attr or attr.get("user_id") != user_id:
            return {"ok": False, "error": "attribution_not_found"}
        now = time.time()
        if enabled:
            if attr.get("status") != "pending":
                return {"ok": False, "error": "referral_not_remindable"}
            expires_at = float(attr.get("expires_at") or 0.0)
            send_after = now + REMINDER_DELAY_SECONDS
            if expires_at and send_after >= expires_at:
                return {"ok": False, "error": "reminder_window_too_short"}
            recipient, reason = verified_email_for(user_id)
            if reason:
                return {"ok": False, "error": reason}
            offer = self.offers.get(str(attr.get("offer_id") or ""))
            provider = self.providers.get(str(attr.get("provider") or ""))
            if not offer:
                return {"ok": False, "error": "offer_unavailable"}
            if not provider:
                return {"ok": False, "error": "provider_unavailable"}
            product_id = str(offer.get("grant_ref") or "")
            product = get_product(product_id)
            if product is None:
                return {"ok": False, "error": "grant_target_missing"}
            payload = reminder_payload(
                provider_name=str(provider.get("name") or attr.get("provider")),
                offer_title=str(offer.get("title") or "referral offer"),
                tracking_url=str(attr.get("tracking_url") or ""),
                product_name=product.name,
                duration_days=product.duration_days,
            )
        else:
            recipient = ""
            send_after = 0.0
            payload = {}

        result = self.emails.set_reminder_consent(
            attribution_id=attribution_id,
            user_id=user_id,
            provider_id=str(attr.get("provider") or ""),
            enabled=enabled,
            recipient=recipient or "",
            send_after=send_after,
            payload=payload,
            now=now,
        )
        if not result.get("ok"):
            return {"ok": False, "error": result.get("reason", "consent_failed")}
        return {
            "ok": True,
            "reminder": {
                "enabled": result["enabled"],
                "status": result["outbox_status"],
                "send_after": result["send_after"],
            },
        }

    def _queue_congratulation(
            self, attr: Dict[str, Any], offer: Dict[str, Any],
            product_id: str, product_name: str,
            duration_days: int) -> Dict[str, Any]:
        provider_id = str(offer.get("provider_id") or attr.get("provider") or "")
        try:
            provider = self.providers.get(provider_id)
        except Exception:
            log.exception("provider lookup failed for referral congratulation")
            return {"queued": False, "reason": "provider_store_unavailable"}
        return queue_congratulation(
            event_key=f"offer-attribution:{attr['attribution_id']}",
            user_id=str(attr["user_id"]),
            provider_id=provider_id,
            provider_name=str((provider or {}).get("name") or provider_id),
            product_id=product_id,
            product_name=product_name,
            duration_days=duration_days,
            attribution_id=str(attr["attribution_id"]),
        )

    def _cancel_reminder(self, attribution_id: str) -> bool:
        try:
            return self.emails.cancel_reminder(attribution_id)
        except Exception:
            log.exception("referral reminder cancellation failed")
            return False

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
        self.convs.record(
            {
                "conversion_id": conversion_id,
                "attribution_id": attribution_id,
                "click_id": click_id,
                "offer_id": offer_id,
                "user_id": user_id,
                "provider": str(attr.get("provider") or "skro"),
                "event_type": evt["event"] or evt["status"],
                "raw_payload": json.dumps(payload, ensure_ascii=False),
                "verified": 0,
                "matched": 1,
                "reason": "manual_verification_required",
            }
        )
        return ConversionResult(
            ok=True, reason="manual_verification_required",
            conversion_id=conversion_id, attribution_id=attribution_id,
        )


attribution_service = AttributionService()


def _requires_manual_verification(offer: Dict[str, Any]) -> bool:
    return bool(
        str(offer.get("referral_code") or "").strip()
        or (offer.get("conditions") or {}).get("requires_verification"))
