"""Attribution models for provider referral offers.

These tables are append-only for conversions/webhooks: payloads are preserved
for audit, grants are idempotent by attribution/conversion, and nothing here
is a trade permission.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Float, Integer, String, Text, UniqueConstraint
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
