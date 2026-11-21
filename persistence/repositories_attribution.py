"""Repositories for provider-offer attribution, conversions, and grants."""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .db import make_live_session
from .models_attribution import (
    OfferAttributionRecord,
    OfferConversionRecord,
    OfferEntitlementGrantRecord,
    ForTradersAffiliateClickDailyRecord,
    ForTradersAffiliateEntitlementRecord,
    ReferralEmailConsentRecord,
    ReferralEmailOutboxRecord,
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
            stmt = (
                select(OfferAttributionRecord, ReferralEmailConsentRecord)
                .outerjoin(
                    ReferralEmailConsentRecord,
                    ReferralEmailConsentRecord.attribution_id
                    == OfferAttributionRecord.attribution_id,
                )
                .where(OfferAttributionRecord.user_id == user_id)
                .order_by(OfferAttributionRecord.created_at.desc())
            )
            result = []
            for attribution, consent in session.execute(stmt).all():
                row = self._to_dict(attribution)
                row["reminder_opt_in"] = bool(
                    consent and consent.enabled)
                row["reminder_consented_at"] = (
                    float(consent.consented_at or 0.0) if consent else 0.0)
                row["reminder_revoked_at"] = (
                    float(consent.revoked_at or 0.0) if consent else 0.0)
                result.append(row)
            return result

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


class ReferralEmailRepository:
    """Durable consent and queue-only messages; this repository never sends mail."""

    def cancel_reminder(
            self, attribution_id: str, now: Optional[float] = None) -> bool:
        moment = time.time() if now is None else float(now)
        with make_live_session() as session:
            result = session.execute(
                update(ReferralEmailOutboxRecord)
                .where(
                    ReferralEmailOutboxRecord.event_key
                    == f"referral-reminder:{attribution_id}",
                    ReferralEmailOutboxRecord.message_type
                    == "referral_reminder",
                    ReferralEmailOutboxRecord.status == "queued",
                )
                .values(
                    status="cancelled",
                    recipient="",
                    payload_json="{}",
                    updated_at=moment,
                )
            )
            session.commit()
            return result.rowcount == 1

    def set_reminder_consent(
            self, *, attribution_id: str, user_id: str, provider_id: str,
            enabled: bool, recipient: str, send_after: float,
            payload: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
        moment = time.time() if now is None else float(now)
        with make_live_session() as session:
            attribution = session.get(OfferAttributionRecord, attribution_id)
            if not attribution or attribution.user_id != user_id:
                return {"ok": False, "reason": "attribution_not_found"}
            if enabled and attribution.status != "pending":
                return {"ok": False, "reason": "referral_not_remindable"}

            dialect = session.get_bind().dialect.name
            consent_values = {
                "attribution_id": attribution_id,
                "user_id": user_id,
                "provider_id": provider_id,
                "enabled": enabled,
                "consented_at": moment if enabled else 0.0,
                "revoked_at": 0.0 if enabled else moment,
                "updated_at": moment,
            }
            if dialect == "sqlite":
                insert = sqlite_insert(ReferralEmailConsentRecord)
            elif dialect == "postgresql":
                insert = postgresql_insert(ReferralEmailConsentRecord)
            else:
                raise RuntimeError(
                    f"unsupported referral email store dialect: {dialect}")
            statement = insert.values(**consent_values)
            consent_updates = {
                key: value for key, value in consent_values.items()
                if key not in {"attribution_id", "consented_at"}
            }
            if enabled:
                consent_updates["consented_at"] = moment
            statement = statement.on_conflict_do_update(
                index_elements=["attribution_id"],
                set_=consent_updates,
            )
            session.execute(statement)

            event_key = f"referral-reminder:{attribution_id}"
            outbox_values = {
                "message_id": uuid.uuid4().hex,
                "event_key": event_key,
                "message_type": "referral_reminder",
                "user_id": user_id,
                "recipient": recipient,
                "attribution_id": attribution_id,
                "provider_id": provider_id,
                "status": "queued",
                "send_after": float(send_after),
                "payload_json": json.dumps(
                    payload, ensure_ascii=False, sort_keys=True),
                "created_at": moment,
                "updated_at": moment,
            }
            if enabled:
                if dialect == "sqlite":
                    outbox_insert = sqlite_insert(ReferralEmailOutboxRecord)
                else:
                    outbox_insert = postgresql_insert(
                        ReferralEmailOutboxRecord)
                statement = outbox_insert.values(**outbox_values)
                statement = statement.on_conflict_do_update(
                    index_elements=["event_key", "message_type"],
                    set_={
                        "recipient": outbox_values["recipient"],
                        "status": "queued",
                        "send_after": outbox_values["send_after"],
                        "payload_json": outbox_values["payload_json"],
                        "updated_at": moment,
                    },
                    where=ReferralEmailOutboxRecord.status.in_(
                        ("queued", "cancelled")),
                )
                session.execute(statement)
            else:
                session.execute(
                    update(ReferralEmailOutboxRecord)
                    .where(
                        ReferralEmailOutboxRecord.event_key == event_key,
                        ReferralEmailOutboxRecord.message_type
                        == "referral_reminder",
                        ReferralEmailOutboxRecord.status == "queued",
                    )
                    .values(
                        status="cancelled",
                        recipient="",
                        payload_json="{}",
                        updated_at=moment,
                    )
                )

            session.commit()
            consent = session.get(
                ReferralEmailConsentRecord, attribution_id)
            outbox = session.execute(
                select(ReferralEmailOutboxRecord).where(
                    ReferralEmailOutboxRecord.event_key == event_key,
                    ReferralEmailOutboxRecord.message_type
                    == "referral_reminder",
                )
            ).scalars().first()
            return {
                "ok": True,
                "enabled": bool(consent and consent.enabled),
                "consented_at": float(consent.consented_at or 0.0),
                "revoked_at": float(consent.revoked_at or 0.0),
                "outbox_status": outbox.status if outbox else "",
                "send_after": float(outbox.send_after or 0.0) if outbox else 0.0,
            }

    def enqueue(
            self, *, event_key: str, message_type: str, user_id: str,
            recipient: str, provider_id: str, payload: Dict[str, Any],
            attribution_id: str = "", send_after: Optional[float] = None,
            now: Optional[float] = None) -> Dict[str, Any]:
        moment = time.time() if now is None else float(now)
        values = {
            "message_id": uuid.uuid4().hex,
            "event_key": event_key,
            "message_type": message_type,
            "user_id": user_id,
            "recipient": recipient,
            "attribution_id": attribution_id,
            "provider_id": provider_id,
            "status": "queued",
            "send_after": moment if send_after is None else float(send_after),
            "payload_json": json.dumps(
                payload, ensure_ascii=False, sort_keys=True),
            "created_at": moment,
            "updated_at": moment,
        }
        with make_live_session() as session:
            dialect = session.get_bind().dialect.name
            if dialect == "sqlite":
                insert = sqlite_insert(ReferralEmailOutboxRecord)
            elif dialect == "postgresql":
                insert = postgresql_insert(ReferralEmailOutboxRecord)
            else:
                raise RuntimeError(
                    f"unsupported referral email store dialect: {dialect}")
            statement = insert.values(**values).on_conflict_do_nothing(
                index_elements=["event_key", "message_type"])
            result = session.execute(statement)
            session.commit()
            record = session.execute(
                select(ReferralEmailOutboxRecord).where(
                    ReferralEmailOutboxRecord.event_key == event_key,
                    ReferralEmailOutboxRecord.message_type == message_type,
                )
            ).scalars().one()
            return {
                **self._to_dict(record),
                "created": result.rowcount == 1,
            }

    def get_by_event(
            self, event_key: str, message_type: str) -> Optional[Dict[str, Any]]:
        with make_live_session() as session:
            record = session.execute(
                select(ReferralEmailOutboxRecord).where(
                    ReferralEmailOutboxRecord.event_key == event_key,
                    ReferralEmailOutboxRecord.message_type == message_type,
                )
            ).scalars().first()
            return self._to_dict(record) if record else None

    @staticmethod
    def _to_dict(record: ReferralEmailOutboxRecord) -> Dict[str, Any]:
        return {
            "message_id": record.message_id,
            "event_key": record.event_key,
            "message_type": record.message_type,
            "user_id": record.user_id,
            "recipient": record.recipient,
            "attribution_id": record.attribution_id,
            "provider_id": record.provider_id,
            "status": record.status,
            "send_after": float(record.send_after or 0.0),
            "payload": json.loads(record.payload_json or "{}"),
            "created_at": float(record.created_at or 0.0),
            "updated_at": float(record.updated_at or 0.0),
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


class ForTradersAffiliateClickRepository:
    """Keep only daily aggregate redirect counts; no visitor identifiers."""

    def record_redirect(self, provider_id: str, timestamp: float) -> None:
        from datetime import datetime, timezone

        click_date = datetime.fromtimestamp(
            timestamp, timezone.utc).date().isoformat()
        values = {
            "provider_id": provider_id,
            "click_date": click_date,
            "redirect_requests": 1,
            "last_redirect_at": timestamp,
        }
        with make_live_session() as session:
            dialect = session.get_bind().dialect.name
            if dialect == "sqlite":
                insert = sqlite_insert(ForTradersAffiliateClickDailyRecord)
            elif dialect == "postgresql":
                insert = postgresql_insert(ForTradersAffiliateClickDailyRecord)
            else:
                raise RuntimeError(
                    f"unsupported affiliate click store dialect: {dialect}")
            statement = insert.values(**values)
            statement = statement.on_conflict_do_update(
                index_elements=[
                    ForTradersAffiliateClickDailyRecord.provider_id,
                    ForTradersAffiliateClickDailyRecord.click_date,
                ],
                set_={
                    "redirect_requests": (
                        ForTradersAffiliateClickDailyRecord.redirect_requests
                        + 1
                    ),
                    "last_redirect_at": statement.excluded.last_redirect_at,
                },
            )
            session.execute(statement)
            session.commit()

    def summary(self, provider_id: str) -> Dict[str, Any]:
        with make_live_session() as session:
            row = session.execute(
                select(
                    func.coalesce(
                        func.sum(
                            ForTradersAffiliateClickDailyRecord.redirect_requests),
                        0,
                    ),
                    func.max(
                        ForTradersAffiliateClickDailyRecord.last_redirect_at),
                ).where(
                    ForTradersAffiliateClickDailyRecord.provider_id
                    == provider_id
                )
            ).one()
            return {
                "redirect_requests": int(row[0] or 0),
                "last_redirect_at": (
                    float(row[1]) if row[1] is not None else None),
            }


class ForTradersAffiliateEntitlementRepository:
    """Durable, idempotent ledger for signed ForTraders commission grants."""

    def reserve(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with make_live_session() as session:
            dialect = session.get_bind().dialect.name
            if dialect == "sqlite":
                insert = sqlite_insert(ForTradersAffiliateEntitlementRecord)
            elif dialect == "postgresql":
                insert = postgresql_insert(ForTradersAffiliateEntitlementRecord)
            else:
                raise RuntimeError(
                    f"unsupported affiliate entitlement store dialect: {dialect}")
            result = session.execute(
                insert.values(**values).on_conflict_do_nothing())
            session.commit()

            record = session.execute(
                select(ForTradersAffiliateEntitlementRecord).where(
                    ForTradersAffiliateEntitlementRecord.commission_id
                    == values["commission_id"])
            ).scalars().first()
            conflict = "commission"
            if record is None:
                record = session.execute(
                    select(ForTradersAffiliateEntitlementRecord).where(
                        ForTradersAffiliateEntitlementRecord.product_id
                        == values["product_id"],
                        ForTradersAffiliateEntitlementRecord.commission_type
                        == values["commission_type"],
                        or_(
                            ForTradersAffiliateEntitlementRecord.customer_id
                            == values["customer_id"],
                            ForTradersAffiliateEntitlementRecord.user_id
                            == values["user_id"],
                        ),
                    )
                ).scalars().first()
                conflict = "customer_product"
            if record is None:
                raise RuntimeError(
                    "affiliate entitlement reservation did not persist")
            return {
                "created": result.rowcount == 1,
                "conflict": "" if result.rowcount == 1 else conflict,
                "record": self._to_dict(record),
            }

    def get_by_commission_id(
            self, commission_id: str) -> Optional[Dict[str, Any]]:
        with make_live_session() as session:
            record = session.execute(
                select(ForTradersAffiliateEntitlementRecord).where(
                    ForTradersAffiliateEntitlementRecord.commission_id
                    == commission_id)
            ).scalars().first()
            return self._to_dict(record) if record else None

    def update_status(self, entitlement_id: str, status: str, *,
                      charge_id: str = "", expires_at: float = 0.0,
                      error_detail: str = "") -> Optional[Dict[str, Any]]:
        from datetime import datetime, timezone

        with make_live_session() as session:
            session.execute(
                update(ForTradersAffiliateEntitlementRecord)
                .where(
                    ForTradersAffiliateEntitlementRecord.entitlement_id
                    == entitlement_id)
                .values(
                    status=status,
                    charge_id=charge_id,
                    expires_at=float(expires_at),
                    error_detail=error_detail,
                    updated_at=datetime.now(timezone.utc).isoformat(),
                )
            )
            session.commit()
            record = session.get(
                ForTradersAffiliateEntitlementRecord, entitlement_id)
            return self._to_dict(record) if record else None

    @staticmethod
    def _to_dict(
            record: ForTradersAffiliateEntitlementRecord) -> Dict[str, Any]:
        return {
            "entitlement_id": record.entitlement_id,
            "commission_id": record.commission_id,
            "customer_id": record.customer_id,
            "user_id": record.user_id,
            "product_id": record.product_id,
            "fortraders_product": record.fortraders_product,
            "commission_type": record.commission_type,
            "commission_amount": record.commission_amount,
            "purchase_price": record.purchase_price,
            "commission_occurred_at": record.commission_occurred_at,
            "plan": record.plan,
            "service": record.service,
            "payload_hash": record.payload_hash,
            "charge_id": record.charge_id,
            "status": record.status,
            "expires_at": record.expires_at,
            "error_detail": record.error_detail,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }
