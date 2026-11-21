from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .config import Config
from .delivery import WebhookClient
from .models import Entitlement
from .rules import entitlement_from_commission, match_rule
from .store import AffiliateStore


@dataclass(frozen=True)
class ProvisionResult:
    eligible: int
    created: int
    attempted: int
    delivered: int
    failed: int
    skipped: int


def collect_and_store(config: Config, store: AffiliateStore) -> tuple[str, int]:
    from .browser import collect_visible_pages

    pages = collect_visible_pages(config)
    return store.record_collection(pages)


def _eligible(store: AffiliateStore, config: Config) -> tuple[list[Entitlement], int]:
    entitlements: list[Entitlement] = []
    skipped = 0
    for row in store.claimed_commissions():
        rule = match_rule(
            str(row["commission_type"]),
            str(row["product"]),
            Decimal(str(row["amount"])),
            config.rules,
        )
        if rule is None:
            skipped += 1
            continue
        entitlements.append(entitlement_from_commission(row, rule))
    return entitlements, skipped


def provision(
    config: Config,
    store: AffiliateStore,
    *,
    apply: bool = False,
    force_dry_run: bool = False,
    client: WebhookClient | None = None,
) -> ProvisionResult:
    eligible, skipped = _eligible(store, config)
    if not apply or force_dry_run:
        return ProvisionResult(len(eligible), 0, 0, 0, 0, skipped)

    created = sum(1 for entitlement in eligible if store.create_entitlement(entitlement))
    if not config.enabled or config.dry_run:
        return ProvisionResult(len(eligible), created, 0, 0, 0, skipped)

    store.recover_stuck()
    delivery = client or WebhookClient(config)
    due = store.claim_due(config.max_attempts)
    delivered = 0
    failed = 0
    for row in due:
        entitlement_id = str(row["entitlement_id"])
        attempts = int(row["attempts"])
        try:
            delivery.send(store.entitlement_from_row(row))
        except Exception as exc:
            error = str(exc) if exc.__class__.__name__ == "DeliveryError" else "delivery_error"
            store.mark_failed(
                entitlement_id,
                attempts,
                config.max_attempts,
                error,
            )
            failed += 1
        else:
            store.mark_delivered(entitlement_id)
            delivered += 1
    return ProvisionResult(len(eligible), created, len(due), delivered, failed, skipped)
