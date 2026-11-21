from __future__ import annotations

from decimal import Decimal
from typing import Mapping

from .models import Rule


def match_rule(
    commission_type: str,
    product: str,
    amount: Decimal,
    rules: tuple[Rule, ...],
) -> Rule | None:
    normalized_type = commission_type.casefold().strip()
    normalized_product = product.casefold().strip()
    for rule in rules:
        if normalized_type != rule.commission_type:
            continue
        if rule.product != "*" and normalized_product != rule.product:
            continue
        if amount <= 0 or amount < rule.minimum_commission:
            continue
        return rule
    return None


def entitlement_from_commission(row: Mapping[str, object], rule: Rule):
    from .models import Entitlement

    commission_id = str(row["commission_id"])
    return Entitlement(
        entitlement_id=f"ent:{commission_id}",
        commission_id=commission_id,
        customer_id=str(row["customer_id"]),
        customer_ref=str(row["trader_user_id"]),
        product_id=rule.product_id,
        product=str(row["product"]),
        plan=rule.plan,
        service=rule.service,
        commission_amount=format(Decimal(str(row["amount"])), "f"),
        purchase_price=format(Decimal(str(row["purchase_price"])), "f"),
        commission_type=str(row["commission_type"]),
        commission_occurred_at=str(row["occurred_at"]),
        referral_code=str(row["referral_code"]),
        tier=str(row["tier"]),
    )
