"""Signed delivery of ForTraders commission-backed service entitlements."""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from core.secrets_vault import vault, webhook_slot
from governance.identity import identity
from governance.products import get_product, products
from persistence.repositories_accounts import ExternalProviderRepository
from persistence.repositories_attribution import (
    ForTradersAffiliateEntitlementRepository,
)
from providers.webhooks import DEFAULT_MAX_SKEW_SECONDS, verify_signature

EVENT_NAME = "affiliate.entitlement"
MAX_CLOCK_SKEW_SECONDS = DEFAULT_MAX_SKEW_SECONDS
_COMMISSION_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,48}$")
_DELIVERY_LOCK = threading.RLock()


class ForTradersAffiliateEntitlementService:
    """Verify a local collector's delivery and grant only catalogued products."""

    def __init__(
        self,
        provider_repo: Optional[ExternalProviderRepository] = None,
        entitlement_repo: Optional[
            ForTradersAffiliateEntitlementRepository] = None,
        vault_obj: Any = None,
        now_fn: Any = None,
    ) -> None:
        self._providers = provider_repo or ExternalProviderRepository()
        self._entitlements = (
            entitlement_repo or ForTradersAffiliateEntitlementRepository())
        self._vault = vault_obj or vault
        self._now_fn = now_fn or time.time

    def deliver(
        self,
        *,
        body: bytes,
        signature: str,
        timestamp: Optional[int],
        event_name: str,
        idempotency_key: str,
    ) -> Tuple[int, Dict[str, Any]]:
        with _DELIVERY_LOCK:
            return self._deliver(
                body=body,
                signature=signature,
                timestamp=timestamp,
                event_name=event_name,
                idempotency_key=idempotency_key,
            )

    def _deliver(
        self,
        *,
        body: bytes,
        signature: str,
        timestamp: Optional[int],
        event_name: str,
        idempotency_key: str,
    ) -> Tuple[int, Dict[str, Any]]:
        provider = self._providers.get("fortraders")
        if not provider or provider.get("status") != "active":
            return self._reject(401, "unknown_provider")
        try:
            secret = self._vault.resolve(webhook_slot("fortraders"))
        except (TypeError, ValueError):
            secret = ""
        if not secret:
            return self._reject(401, "no_signing_secret")
        if timestamp is None:
            return self._reject(401, "missing_timestamp")
        reason = verify_signature(
            secret, timestamp=timestamp, body=body, signature=signature,
            max_skew_seconds=MAX_CLOCK_SKEW_SECONDS, now=self._now_fn())
        if reason:
            return self._reject(401, reason)
        if event_name != EVENT_NAME:
            return self._reject(400, "unknown_event")
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._reject(400, "invalid_body")
        if not isinstance(payload, dict):
            return self._reject(400, "invalid_body")

        validation = self._validate_payload(payload, provider, idempotency_key)
        if "reason" in validation:
            return self._reject(400, validation["reason"])
        normalized = validation
        payload_hash = hashlib.sha256(body).hexdigest()
        charge_id = f"ft_affiliate:{normalized['commission_id']}"
        try:
            reservation = self._entitlements.reserve({
                **normalized,
                "payload_hash": payload_hash,
                "charge_id": charge_id,
                "status": "pending",
                "expires_at": 0.0,
                "error_detail": "",
            })
        except Exception:
            return self._reject(503, "entitlement_store_unavailable")

        record = reservation["record"]
        if reservation["conflict"] == "customer_product":
            if record["status"] != "granted":
                return self._reject(
                    409, "first_purchase_reward_not_granted")
            return 200, {
                "ok": True,
                "status": "duplicate",
                "reason": "first_purchase_reward_already_issued",
                "entitlement_id": record["entitlement_id"],
                "is_authorisation": False,
            }
        if record["payload_hash"] != payload_hash:
            return self._reject(409, "commission_payload_conflict")
        if record["status"] == "granted":
            return 200, {
                "ok": True,
                "status": "duplicate",
                "entitlement_id": record["entitlement_id"],
                "expires_at": record["expires_at"],
                "notification": self._queue_congratulation(normalized),
                "is_authorisation": False,
            }
        if record["status"] == "rejected":
            return self._reject(409, record["error_detail"] or "commission_rejected")

        current = products.get(normalized["user_id"], normalized["product_id"])
        if current and current.charge_id == charge_id:
            try:
                updated = self._entitlements.update_status(
                    record["entitlement_id"], "granted",
                    charge_id=charge_id, expires_at=current.expires_at)
            except Exception:
                return self._reject(503, "entitlement_store_unavailable")
            return 200, {
                "ok": True,
                "status": "granted",
                "entitlement_id": record["entitlement_id"],
                "expires_at": (updated or {}).get(
                    "expires_at", current.expires_at),
                "notification": self._queue_congratulation(normalized),
                "is_authorisation": False,
            }
        if current and current.is_effective():
            try:
                self._entitlements.update_status(
                    record["entitlement_id"], "rejected",
                    error_detail="product_already_active")
            except Exception:
                return self._reject(503, "entitlement_store_unavailable")
            return self._reject(409, "product_already_active")

        try:
            granted = products.grant(
                normalized["user_id"], normalized["product_id"],
                charge_id=charge_id,
                actor="fortraders_affiliate",
                price_usd=0.0,
                note=f"ForTraders first-purchase commission {normalized['commission_id']}",
                source_event_key=(
                    f"ft_affiliate:{normalized['commission_id']}"),
            )
            updated = self._entitlements.update_status(
                record["entitlement_id"], "granted",
                charge_id=charge_id, expires_at=granted.expires_at)
        except ValueError as exc:
            try:
                self._entitlements.update_status(
                    record["entitlement_id"], "failed",
                    error_detail=str(exc)[:500])
            except Exception:
                return self._reject(503, "entitlement_store_unavailable")
            return self._reject(400, "invalid_user_or_product")
        except Exception:
            try:
                self._entitlements.update_status(
                    record["entitlement_id"], "failed",
                    error_detail="product_grant_failed")
            except Exception:
                return self._reject(503, "entitlement_store_unavailable")
            return self._reject(503, "product_grant_failed")
        if updated is None:
            return self._reject(503, "entitlement_store_unavailable")
        return 200, {
            "ok": True,
            "status": "granted",
            "entitlement_id": record["entitlement_id"],
            "product_id": normalized["product_id"],
            "expires_at": granted.expires_at,
            "notification": self._queue_congratulation(normalized),
            "is_authorisation": False,
        }

    @staticmethod
    def _queue_congratulation(payload: Dict[str, Any]) -> Dict[str, Any]:
        from governance.attribution.email import queue_congratulation

        product = get_product(str(payload["product_id"]))
        if product is None:
            return {"queued": False, "reason": "product_unavailable"}
        return queue_congratulation(
            event_key=f"fortraders-commission:{payload['commission_id']}",
            user_id=str(payload["user_id"]),
            provider_id="fortraders",
            provider_name="ForTraders",
            product_id=product.product_id,
            product_name=product.name,
            duration_days=product.duration_days,
        )

    def _validate_payload(
        self,
        payload: Dict[str, Any],
        provider: Dict[str, Any],
        idempotency_key: str,
    ) -> Dict[str, Any]:
        commission_id = str(payload.get("commission_id") or "").strip()
        if not _COMMISSION_ID_RE.fullmatch(commission_id):
            return {"reason": "invalid_commission_id"}
        entitlement_id = f"ent:{commission_id}"
        if payload.get("entitlement_id") != entitlement_id:
            return {"reason": "invalid_entitlement_id"}
        if idempotency_key != entitlement_id:
            return {"reason": "invalid_idempotency_key"}
        if payload.get("event") != EVENT_NAME:
            return {"reason": "invalid_event"}
        if payload.get("commission_type") != "first":
            return {"reason": "commission_type_not_eligible"}
        referral_code = str(payload.get("referral_code") or "").strip()
        if referral_code != str(provider.get("affiliate_code") or ""):
            return {"reason": "referral_code_mismatch"}

        customer_id = str(payload.get("customer_id") or "").strip()
        user_id = str(payload.get("customer_ref") or "").strip()
        if not customer_id or len(customer_id) > 128:
            return {"reason": "invalid_customer_id"}
        if not user_id or len(user_id) > 64 or identity.get_user(user_id) is None:
            return {"reason": "unknown_customer_ref"}

        product_id = str(payload.get("product_id") or "").strip().lower()
        product = get_product(product_id)
        if product is None or product.grants_trade_permission:
            return {"reason": "invalid_product"}
        commission_amount = self._positive_number(payload.get("commission_amount"))
        purchase_price = self._positive_number(payload.get("purchase_price"))
        occurred_at = self._commission_timestamp(
            payload.get("commission_occurred_at"))
        if commission_amount is None or purchase_price is None:
            return {"reason": "invalid_commission_amount"}
        if occurred_at is None:
            return {"reason": "invalid_commission_timestamp"}

        return {
            "entitlement_id": entitlement_id,
            "commission_id": commission_id,
            "customer_id": customer_id,
            "user_id": user_id,
            "product_id": product_id,
            "fortraders_product": str(payload.get("product") or "")[:255],
            "commission_type": "first",
            "commission_amount": commission_amount,
            "purchase_price": purchase_price,
            "commission_occurred_at": occurred_at,
            "plan": str(payload.get("plan") or "")[:64],
            "service": str(payload.get("service") or "")[:64],
        }

    @staticmethod
    def _positive_number(value: Any) -> Optional[float]:
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) and number > 0 else None

    @staticmethod
    def _commission_timestamp(value: Any) -> Optional[float]:
        if not isinstance(value, str) or not value.strip():
            return None
        try:
            parsed = datetime.fromisoformat(
                value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        timestamp = parsed.timestamp()
        return timestamp if math.isfinite(timestamp) and timestamp > 0 else None

    @staticmethod
    def _reject(status_code: int, reason: str) -> Tuple[int, Dict[str, Any]]:
        return status_code, {
            "ok": False,
            "status": "rejected",
            "reason": reason,
            "is_authorisation": False,
        }
