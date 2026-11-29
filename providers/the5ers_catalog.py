"""Curated public catalog of The5ers contest products.

This is a product-selection reference, not a live offer feed or proof that
a contest was joined, a credential was issued, or an account is eligible
for MT5. Round terms remain in the sourced challenge-policy registry, and
a contest account is monitoring-only until the Phase C gates are met.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional

PROVIDER_NAME = "The5ers"
CATALOG_REVIEWED_AT = "2026-11-27"

CONTESTS_SOURCE_URL = "https://the5ers.com/trading-competition/"
MARKET_MASTERS_SOURCE_URL = "https://lp.the5ers.com/market-masters/"


@dataclass(frozen=True)
class The5ersContestType:
    id: str
    group: str
    label_en: str
    label_ar: str
    availability: str
    mt5_compatibility: str
    fee_model_en: str
    fee_model_ar: str
    selection_enabled: bool
    source_url: str

    @property
    def program_type(self) -> str:
        return "tournament"


ACCOUNT_TYPES = (
    The5ersContestType(
        "top100_weekly", "Weekly contests",
        "Top 100 Weekly · free entry",
        "أفضل 100 أسبوعياً · دخول مجاني",
        "available", "mt5",
        "Free; $10,000 MT5 demo account; weekly prizes for the top 100",
        "مجاني؛ حساب تجريبي MT5 بقيمة 10,000 دولار؛ جوائز أسبوعية لأفضل 100",
        True, CONTESTS_SOURCE_URL,
    ),
    The5ersContestType(
        "market_masters_2026", "Special contests",
        "Market Masters 2026 · registration closed",
        "ماسترز السوق 2026 · التسجيل مغلق",
        "unavailable", "mt5",
        "Free; registration closed; contest Nov 30 – Dec 7, 2026",
        "مجاني؛ التسجيل مغلق؛ المسابقة 30 نوفمبر – 7 ديسمبر 2026",
        False, MARKET_MASTERS_SOURCE_URL,
    ),
    The5ersContestType(
        "torneo_fundsaction", "Special contests",
        "III Torneo FundsAction · FundsAction traders only",
        "بطولة FundsAction الثالثة · لمتداولي FundsAction فقط",
        "restricted", "mt5",
        "Free; restricted to FundsAction traders; 4-hour tournament",
        "مجاني؛ مقتصر على متداولي FundsAction؛ بطولة 4 ساعات",
        False, CONTESTS_SOURCE_URL,
    ),
)

_BY_ID = {item.id: item for item in ACCOUNT_TYPES}


def is_the5ers_provider(value: str) -> bool:
    normalized = "".join(
        char for char in str(value or "").casefold() if char.isalnum())
    return normalized in {
        "the5ers",
        "the5ersltd",
    }


def find_account_type(type_id: str) -> Optional[The5ersContestType]:
    return _BY_ID.get(str(type_id or "").strip())


def public_catalog() -> dict[str, object]:
    return {
        "ok": True,
        "provider": PROVIDER_NAME,
        "reviewed_at": CATALOG_REVIEWED_AT,
        "reference_scope": "curated_public_product_catalog",
        "account_types": [
            {**asdict(item), "program_type": item.program_type}
            for item in ACCOUNT_TYPES
        ],
        "sources": [
            CONTESTS_SOURCE_URL,
            MARKET_MASTERS_SOURCE_URL,
        ],
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }
