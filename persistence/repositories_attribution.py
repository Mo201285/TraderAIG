"""Repositories for provider-offer attribution, conversions, and grants."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import select

from .db import make_live_session
from .models_attribution import (
    OfferAttributionRecord,
    OfferConversionRecord,
    OfferEntitlementGrantRecord,
)


class OfferAttributionRepository:
    def create(self, attr: Dict[str, Any]) -> Dict[str, Any]:
        with make_live_session() as session:
            rec = OfferAttributionRecord(**attr)
            session.add(rec)
            session.commit()
            session.refresh(rec)
            return self._to_dict(rec)

    def get_by_id(self, attribution_id: str) -> Optional[Dict[str, Any]]:
        with make_live_session() as session:
            rec = session.get(OfferAttributionRecord, attribution_id)
            return self._to_dict(rec) if rec else None

    def get_by_user_offer(self, user_id: str, offer_id: str) -> Optional[Dict[str, Any]]:
        with make_live_session() as session:
            stmt = select(OfferAttributionRecord).where(
                OfferAttributionRecord.user_id == user_id,
                OfferAttributionRecord.offer_id == offer_id,
                OfferAttributionRecord.status.in_(("pending", "pending_review")),
            ).order_by(OfferAttributionRecord.created_at.desc())
            rec = session.execute(stmt).scalars().first()
            return self._to_dict(rec) if rec else None

    def list_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        with make_live_session() as session:
            stmt = select(OfferAttributionRecord).where(
                OfferAttributionRecord.user_id == user_id
            ).order_by(OfferAttributionRecord.created_at.desc())
            return [self._to_dict(r) for r in session.execute(stmt).scalars().all()]

    def list_pending_review(self, limit: int = 200) -> List[Dict[str, Any]]:
        with make_live_session() as session:
            stmt = select(OfferAttributionRecord).where(
                OfferAttributionRecord.status == "pending_review"
            ).order_by(
                OfferAttributionRecord.created_at.asc()
            ).limit(max(1, min(int(limit), 500)))
            return [self._to_dict(r) for r in session.execute(stmt).scalars().all()]

    def update_status(self, attribution_id: str, status: str, **extra: Any) -> Optional[Dict[str, Any]]:
        with make_live_session() as session:
            rec = session.get(OfferAttributionRecord, attribution_id)
            if not rec:
                return None
            rec.status = status
            if extra:
                for k, v in extra.items():
                    if hasattr(rec, k):
                        setattr(rec, k, v)
            session.commit()
            session.refresh(rec)
            return self._to_dict(rec)

    def mark_converted(self, attribution_id: str, click_id: str = "") -> Optional[Dict[str, Any]]:
        import time

        return self.update_status(
            attribution_id,
            "converted",
            click_id=click_id or None,
            converted_at=time.time(),
        )

    def mark_granted(self, attribution_id: str) -> Optional[Dict[str, Any]]:
        import time

        return self.update_status(attribution_id, "granted", granted_at=time.time())

    @staticmethod
    def _to_dict(rec: OfferAttributionRecord) -> Dict[str, Any]:
        return {
            "attribution_id": rec.attribution_id,
            "user_id": rec.user_id,
            "offer_id": rec.offer_id,
            "provider": rec.provider,
            "campaign_id": rec.campaign_id,
            "tracking_url": rec.tracking_url,
            "click_id": rec.click_id,
            "sub1": rec.sub1,
            "sub2": rec.sub2,
            "sub3": rec.sub3,
            "status": rec.status,
            "expires_at": rec.expires_at,
            "converted_at": rec.converted_at,
            "granted_at": rec.granted_at,
            "created_at": rec.created_at,
            "updated_at": rec.updated_at,
        }


class OfferConversionRepository:
    def record(self, conv: Dict[str, Any]) -> Dict[str, Any]:
        with make_live_session() as session:
            rec = OfferConversionRecord(**conv)
            session.add(rec)
            session.commit()
            session.refresh(rec)
            return self._to_dict(rec)

    def get(self, conversion_id: str) -> Optional[Dict[str, Any]]:
        with make_live_session() as session:
            rec = session.get(OfferConversionRecord, conversion_id)
            return self._to_dict(rec) if rec else None

    def find_by_click(self, click_id: str) -> Optional[Dict[str, Any]]:
        if not click_id:
            return None
        with make_live_session() as session:
            stmt = select(OfferConversionRecord).where(
                OfferConversionRecord.click_id == click_id
            ).order_by(OfferConversionRecord.created_at.desc())
            rec = session.execute(stmt).scalars().first()
            return self._to_dict(rec) if rec else None

    @staticmethod
    def _to_dict(rec: OfferConversionRecord) -> Dict[str, Any]:
        return {
            "conversion_id": rec.conversion_id,
            "attribution_id": rec.attribution_id,
            "click_id": rec.click_id,
            "offer_id": rec.offer_id,
            "user_id": rec.user_id,
            "provider": rec.provider,
            "event_type": rec.event_type,
            "raw_payload": rec.raw_payload,
            "verified": bool(rec.verified),
            "matched": bool(rec.matched),
            "reason": rec.reason,
            "created_at": rec.created_at,
        }


class OfferEntitlementGrantRepository:
    def has_grant(self, attribution_id: str, offer_id: str) -> bool:
        with make_live_session() as session:
            stmt = select(OfferEntitlementGrantRecord).where(
                OfferEntitlementGrantRecord.attribution_id == attribution_id,
                OfferEntitlementGrantRecord.offer_id == offer_id,
            )
            return session.execute(stmt).scalars().first() is not None

    def has_grant_for_user_offer(self, user_id: str, offer_id: str) -> bool:
        with make_live_session() as session:
            stmt = select(OfferEntitlementGrantRecord).where(
                OfferEntitlementGrantRecord.user_id == user_id,
                OfferEntitlementGrantRecord.offer_id == offer_id,
            )
            return session.execute(stmt).scalars().first() is not None

    def create(self, grant: Dict[str, Any]) -> Dict[str, Any]:
        with make_live_session() as session:
            rec = OfferEntitlementGrantRecord(**grant)
            session.add(rec)
            session.commit()
            session.refresh(rec)
            return self._to_dict(rec)

    @staticmethod
    def _to_dict(rec: OfferEntitlementGrantRecord) -> Dict[str, Any]:
        return {
            "grant_id": rec.grant_id,
            "attribution_id": rec.attribution_id,
            "conversion_id": rec.conversion_id,
            "offer_id": rec.offer_id,
            "user_id": rec.user_id,
            "grant_kind": rec.grant_kind,
            "grant_ref": rec.grant_ref,
            "entitlement_ref": rec.entitlement_ref,
            "charge_id": rec.charge_id,
            "actor": rec.actor,
            "created_at": rec.created_at,
        }
