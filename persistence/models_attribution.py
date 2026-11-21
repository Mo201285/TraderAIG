"""Attribution models for provider referral offers.

These tables are append-only for conversions/webhooks: payloads are preserved
for audit, grants are idempotent by attribution/conversion, and nothing here
is a trade permission.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


class OfferAttributionRecord(Base):
    __tablename__ = "offer_attributions"

    attribution_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    offer_id: Mapped[str] = mapped_column(String(64), index=True)
    provider: Mapped[str] = mapped_column(String(32), default="skro", index=True)
    campaign_id: Mapped[str] = mapped_column(String(128), default="")
    tracking_url: Mapped[str] = mapped_column(Text, default="")
    click_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    sub1: Mapped[str] = mapped_column(String(128), default="", index=True)
    sub2: Mapped[str] = mapped_column(String(128), default="", index=True)
    sub3: Mapped[str] = mapped_column(String(128), default="", index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    expires_at: Mapped[float] = mapped_column(Float, default=0.0)
    converted_at: Mapped[float] = mapped_column(Float, default=0.0)
    granted_at: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[str] = mapped_column(String(64), default=_now_iso)
    updated_at: Mapped[str] = mapped_column(String(64), default=_now_iso)


class ReferralEmailConsentRecord(Base):
    __tablename__ = "referral_email_consents"

    attribution_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    provider_id: Mapped[str] = mapped_column(String(32), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    consented_at: Mapped[float] = mapped_column(Float, default=0.0)
    revoked_at: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[float] = mapped_column(Float, default=_now_ts)


class ReferralEmailOutboxRecord(Base):
    __tablename__ = "referral_email_outbox"

    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_key: Mapped[str] = mapped_column(String(160), index=True)
    message_type: Mapped[str] = mapped_column(String(32), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    recipient: Mapped[str] = mapped_column(String(255))
    attribution_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    provider_id: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    send_after: Mapped[float] = mapped_column(Float, default=_now_ts)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[float] = mapped_column(Float, default=_now_ts)
    updated_at: Mapped[float] = mapped_column(Float, default=_now_ts)

    __table_args__ = (
        UniqueConstraint(
            "event_key", "message_type",
            name="uq_referral_email_outbox_event_type"),
    )


class OfferConversionRecord(Base):
    __tablename__ = "offer_conversions"

    conversion_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    attribution_id: Mapped[str] = mapped_column(String(64), index=True)
    click_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    offer_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    user_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    provider: Mapped[str] = mapped_column(String(32), default="skro")
    event_type: Mapped[str] = mapped_column(String(64), default="")
    raw_payload: Mapped[str] = mapped_column(Text, default="")
    verified: Mapped[int] = mapped_column(Integer, default=0)
    matched: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[str] = mapped_column(String(64), default=_now_iso)


class OfferEntitlementGrantRecord(Base):
    __tablename__ = "offer_entitlement_grants"

    grant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    attribution_id: Mapped[str] = mapped_column(String(64), index=True)
    conversion_id: Mapped[str] = mapped_column(String(128), index=True)
    offer_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    grant_kind: Mapped[str] = mapped_column(String(16), default="")
    grant_ref: Mapped[str] = mapped_column(String(64), default="")
    entitlement_ref: Mapped[str] = mapped_column(String(64), default="")
    charge_id: Mapped[str] = mapped_column(String(128), default="")
    actor: Mapped[str] = mapped_column(String(64), default="referral_webhook")
    created_at: Mapped[str] = mapped_column(String(64), default=_now_iso)

    __table_args__ = (
        UniqueConstraint("attribution_id", "offer_id", name="uq_offer_grant_attr_offer"),
    )


class ForTradersAffiliateClickDailyRecord(Base):
    __tablename__ = "fortraders_affiliate_click_daily"

    provider_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    click_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    redirect_requests: Mapped[int] = mapped_column(Integer, default=0)
    last_redirect_at: Mapped[float] = mapped_column(Float, default=0.0)


class ForTradersAffiliateEntitlementRecord(Base):
    __tablename__ = "fortraders_affiliate_entitlements"

    entitlement_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    commission_id: Mapped[str] = mapped_column(String(64))
    customer_id: Mapped[str] = mapped_column(String(128), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    product_id: Mapped[str] = mapped_column(String(64), index=True)
    fortraders_product: Mapped[str] = mapped_column(String(255), default="")
    commission_type: Mapped[str] = mapped_column(String(24), default="")
    commission_amount: Mapped[float] = mapped_column(Float, default=0.0)
    purchase_price: Mapped[float] = mapped_column(Float, default=0.0)
    commission_occurred_at: Mapped[float] = mapped_column(Float, default=0.0)
    plan: Mapped[str] = mapped_column(String(64), default="")
    service: Mapped[str] = mapped_column(String(64), default="")
    payload_hash: Mapped[str] = mapped_column(String(64), default="")
    charge_id: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    expires_at: Mapped[float] = mapped_column(Float, default=0.0)
    error_detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[str] = mapped_column(String(64), default=_now_iso)
    updated_at: Mapped[str] = mapped_column(String(64), default=_now_iso)

    __table_args__ = (
        UniqueConstraint(
            "commission_id", name="uq_ft_affiliate_entitlement_commission"),
        UniqueConstraint(
            "customer_id", "product_id", "commission_type",
            name="uq_ft_affiliate_customer_product_kind"),
        UniqueConstraint(
            "user_id", "product_id", "commission_type",
            name="uq_ft_affiliate_user_product_kind"),
    )
