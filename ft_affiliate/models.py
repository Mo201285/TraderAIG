from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class Commission:
    commission_id: str
    customer_id: str
    commission_type: str
    amount: Decimal
    purchase_price: Decimal
    product: str
    occurred_at: str
    referral_code: str = ""
    tier: str = ""
    source_id: str = ""

    def as_record(self) -> dict[str, Any]:
        return {
            "commission_id": self.commission_id,
            "customer_id": self.customer_id,
            "commission_type": self.commission_type,
            "amount": format(self.amount, "f"),
            "purchase_price": format(self.purchase_price, "f"),
            "product": self.product,
            "occurred_at": self.occurred_at,
            "referral_code": self.referral_code,
            "tier": self.tier,
            "source_id": self.source_id,
        }


@dataclass(frozen=True)
class ParsedPage:
    commissions: tuple[Commission, ...]
    wallet: dict[str, str]
    referrals: dict[str, str]
    next_url: str | None = None


@dataclass(frozen=True)
class Rule:
    name: str
    commission_type: str
    product: str
    product_id: str
    plan: str = ""
    service: str = ""
    minimum_commission: Decimal = Decimal("0")


@dataclass(frozen=True)
class Entitlement:
    entitlement_id: str
    commission_id: str
    customer_id: str
    customer_ref: str
    product_id: str
    product: str
    plan: str
    service: str
    commission_amount: str
    purchase_price: str
    commission_type: str
    commission_occurred_at: str
    referral_code: str
    tier: str

    def payload(self) -> dict[str, str]:
        return {
            "event": "affiliate.entitlement",
            "entitlement_id": self.entitlement_id,
            "commission_id": self.commission_id,
            "customer_id": self.customer_id,
            "customer_ref": self.customer_ref,
            "product_id": self.product_id,
            "product": self.product,
            "plan": self.plan,
            "service": self.service,
            "commission_amount": self.commission_amount,
            "purchase_price": self.purchase_price,
            "commission_type": self.commission_type,
            "commission_occurred_at": self.commission_occurred_at,
            "referral_code": self.referral_code,
            "tier": self.tier,
        }
