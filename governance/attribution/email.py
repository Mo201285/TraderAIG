"""Verified-recipient referral messages recorded in the SQL outbox only."""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from core.logging import get_logger
from persistence.repositories_attribution import ReferralEmailRepository

log = get_logger("governance.attribution.email")


def verified_email_for(user_id: str) -> Tuple[Optional[str], Optional[str]]:
    """No verified-email source remains on this deployment.

    The only verified-email source was the Firebase identity link, removed
    with the Firebase sign-in (project light-mountain-364518). The local
    user record carries an email but no verification flag, so it cannot
    stand in for a verified address. Referral reminders and congratulations
    therefore stay refused with ``verified_email_required`` until a
    verified-email source exists again (for example Cognito on the cloud
    backend).
    """
    return None, "verified_email_required"


def reminder_payload(
        *, provider_name: str, offer_title: str, tracking_url: str,
        product_name: str, duration_days: int) -> Dict[str, Any]:
    return {
        "template": "referral_reminder",
        "variables": {
            "provider_name": provider_name,
            "offer_title": offer_title,
            "tracking_url": tracking_url,
            "product_name": product_name,
            "duration_days": int(duration_days),
        },
        "subject_en": f"Your {provider_name} referral offer is still available",
        "subject_ar": f"عرض الإحالة من {provider_name} ما زال متاحاً",
        "body_en": (
            f"You asked to hear about this referral offer. If you have not "
            f"completed a qualifying purchase, continue with your provider "
            f"link: {tracking_url}. TraderAIG only activates "
            f"{product_name} after provider verification."
        ),
        "body_ar": (
            f"طلبت تذكيراً بهذا العرض. إذا لم تُكمل الشراء المؤهل، يمكنك "
            f"المتابعة عبر رابط المزوّد: {tracking_url}. لا تفعّل "
            f"TraderAIG خدمة {product_name} إلا بعد التحقق من المزوّد."
        ),
    }


def queue_congratulation(
        *, event_key: str, user_id: str, provider_id: str,
        provider_name: str, product_id: str, product_name: str,
        duration_days: int, attribution_id: str = "") -> Dict[str, Any]:
    recipient, reason = verified_email_for(user_id)
    if reason:
        return {"queued": False, "reason": reason}
    payload = {
        "template": "referral_congratulation",
        "variables": {
            "provider_name": provider_name,
            "product_id": product_id,
            "product_name": product_name,
            "duration_days": int(duration_days),
        },
        "subject_en": "Your referral is verified — your TraderAIG service is active",
        "subject_ar": "تم التحقق من إحالتك وتفعيل خدمة TraderAIG",
        "body_en": (
            f"{provider_name} purchase confirmation was reviewed. "
            f"Your {product_name} service is active for {duration_days} days."
        ),
        "body_ar": (
            f"تمت مراجعة تأكيد الشراء من {provider_name}. "
            f"خدمة {product_name} مفعّلة لمدة {duration_days} يوماً."
        ),
    }
    try:
        record = ReferralEmailRepository().enqueue(
            event_key=event_key,
            message_type="referral_congratulation",
            user_id=user_id,
            recipient=recipient or "",
            provider_id=provider_id,
            attribution_id=attribution_id,
            payload=payload,
        )
    except Exception:
        log.exception("referral congratulation could not be queued")
        return {"queued": False, "reason": "outbox_unavailable"}
    return {
        "queued": True,
        "status": record["status"],
        "existing": not record["created"],
    }
