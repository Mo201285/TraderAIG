"""Curated public catalog of ForTraders account products.

This is a product-selection reference, not a live offer feed or proof that an
account was purchased, enrolled, paid for, or is eligible for MT5. Event terms
remain in the sourced challenge-policy registry.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional

PROVIDER_NAME = "For Traders"
CATALOG_REVIEWED_AT = "2026-11-13"

ACCOUNT_TYPES_SOURCE_URL = (
    "https://help.fortraders.com/en/collections/14318524-our-accounts"
)
ACCOUNT_COMPARISON_SOURCE_URL = (
    "https://help.fortraders.com/en/articles/15208251-account-types-comparison"
)
PLATFORMS_SOURCE_URL = (
    "https://help.fortraders.com/en/articles/8075336-what-platforms-can-i-"
    "choose-for-trading"
)
TOURNAMENT_SOURCE_URL = (
    "https://help.fortraders.com/en/articles/10066978-tournaments-for-traders"
)
LEGACY_ACCOUNTS_SOURCE_URL = (
    "https://help.fortraders.com/en/collections/19658580-accounts-purchased-"
    "before-june-8-2026"
)


@dataclass(frozen=True)
class ForTradersAccountType:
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
        if self.group == "Tournaments":
            return "tournament"
        if "instant" in self.id:
            return "funded"
        return "challenge"


_FOREX_SOURCE = ACCOUNT_TYPES_SOURCE_URL
_LEGACY_SOURCE = LEGACY_ACCOUNTS_SOURCE_URL

ACCOUNT_TYPES = (
    ForTradersAccountType(
        "forex_pay_after_pass", "Forex",
        "PAY AFTER PASS · 1-step",
        "الدفع بعد اجتياز التقييم · مرحلة واحدة",
        "available", "mt5_outside_us",
        "Paid: entry fee, then activation after passing",
        "مدفوع: رسوم دخول ثم تفعيل بعد الاجتياز",
        True, "https://help.fortraders.com/en/articles/15359294-pay-after-pass-account-forex",
    ),
    ForTradersAccountType(
        "forex_fast_1_step", "Forex",
        "FAST · 1-step",
        "FAST · مرحلة واحدة",
        "available", "mt5_outside_us",
        "Paid purchase; current price is set by ForTraders",
        "شراء مدفوع؛ السعر الحالي تحدده ForTraders",
        True, "https://help.fortraders.com/en/articles/15360683-fast-account-forex",
    ),
    ForTradersAccountType(
        "forex_fast_static_1_step", "Forex",
        "FAST STATIC · 1-step",
        "FAST STATIC · مرحلة واحدة",
        "available", "mt5_outside_us",
        "Paid purchase; current price is set by ForTraders",
        "شراء مدفوع؛ السعر الحالي تحدده ForTraders",
        True, "https://help.fortraders.com/en/articles/15376206-fast-static-account-forex",
    ),
    ForTradersAccountType(
        "forex_classic_2_step", "Forex",
        "CLASSIC · 2-step",
        "CLASSIC · مرحلتان",
        "available", "mt5_outside_us",
        "Paid purchase; current price is set by ForTraders",
        "شراء مدفوع؛ السعر الحالي تحدده ForTraders",
        True, "https://help.fortraders.com/en/articles/15378600-classic-account-forex",
    ),
    ForTradersAccountType(
        "forex_strike_3_step", "Forex",
        "STRIKE · 3-step · unavailable for purchase",
        "STRIKE · 3 مراحل · غير متاح للشراء",
        "unavailable", "mt5_outside_us",
        "Not currently available for purchase",
        "غير متاح حاليًا للشراء",
        False, "https://help.fortraders.com/en/articles/15378828-strike-account-forex",
    ),
    ForTradersAccountType(
        "forex_instant", "Forex",
        "INSTANT · no evaluation",
        "INSTANT · بلا تقييم",
        "available", "mt5_outside_us",
        "Paid purchase; current price is set by ForTraders",
        "شراء مدفوع؛ السعر الحالي تحدده ForTraders",
        True, "https://help.fortraders.com/en/articles/15379105-instant-account-forex",
    ),
    ForTradersAccountType(
        "forex_instant_pro", "Forex",
        "INSTANT PRO · no evaluation",
        "INSTANT PRO · بلا تقييم",
        "available", "mt5_outside_us",
        "Paid purchase; current price is set by ForTraders",
        "شراء مدفوع؛ السعر الحالي تحدده ForTraders",
        True, "https://help.fortraders.com/en/articles/15379390-instant-pro-account-forex",
    ),
    ForTradersAccountType(
        "tournament_free_entry", "Tournaments",
        "Tournament · free entry (event-specific)",
        "مسابقة · دخول مجاني (حسب الفعالية)",
        "event_specific", "event_specific",
        "Free only when the selected event states so",
        "مجاني فقط إذا نصّت الفعالية المحددة على ذلك",
        True, TOURNAMENT_SOURCE_URL,
    ),
    ForTradersAccountType(
        "tournament_paid_entry", "Tournaments",
        "Tournament · one-time paid entry (event-specific)",
        "مسابقة · رسوم دخول لمرة واحدة (حسب الفعالية)",
        "event_specific", "event_specific",
        "One-time fee only when the selected event states so",
        "رسوم لمرة واحدة فقط إذا نصّت الفعالية المحددة على ذلك",
        True, TOURNAMENT_SOURCE_URL,
    ),
    ForTradersAccountType(
        "perps_fast_1_step", "24/7 Trading",
        "FAST · 1-step · platform not confirmed for MT5",
        "FAST · مرحلة واحدة · توافق MT5 غير مؤكد",
        "available", "unconfirmed",
        "Paid product; see current ForTraders offer",
        "منتج مدفوع؛ راجع العرض الحالي لدى ForTraders",
        False, "https://help.fortraders.com/en/articles/18315918-fast-account-24-7-trading",
    ),
    ForTradersAccountType(
        "crypto_fast", "Crypto",
        "FAST · not available for purchase",
        "FAST · غير متاح للشراء",
        "unavailable", "unconfirmed",
        "Not currently available for purchase",
        "غير متاح حاليًا للشراء",
        False, "https://help.fortraders.com/en/articles/15379636-fast-account-crypto",
    ),
    ForTradersAccountType(
        "crypto_fast_pro", "Crypto",
        "FAST PRO · not available for purchase",
        "FAST PRO · غير متاح للشراء",
        "unavailable", "unconfirmed",
        "Not currently available for purchase",
        "غير متاح حاليًا للشراء",
        False, "https://help.fortraders.com/en/articles/12292638-fast-pro-account-crypto",
    ),
    ForTradersAccountType(
        "crypto_instant", "Crypto",
        "INSTANT · not available for purchase",
        "INSTANT · غير متاح للشراء",
        "unavailable", "unconfirmed",
        "Not currently available for purchase",
        "غير متاح حاليًا للشراء",
        False, "https://help.fortraders.com/en/articles/11737088-instant-account-crypto",
    ),
    ForTradersAccountType(
        "futures_fast_1_step", "Futures",
        "FAST · 1-step · For Traders X, not MT5",
        "FAST · مرحلة واحدة · For Traders X وليس MT5",
        "available", "not_mt5",
        "Paid product; see current ForTraders offer",
        "منتج مدفوع؛ راجع العرض الحالي لدى ForTraders",
        False, "https://help.fortraders.com/en/articles/11927530-fast-account-futures",
    ),
    ForTradersAccountType(
        "futures_instant", "Futures",
        "INSTANT · For Traders X, not MT5",
        "INSTANT · For Traders X وليس MT5",
        "available", "not_mt5",
        "Paid product; see current ForTraders offer",
        "منتج مدفوع؛ راجع العرض الحالي لدى ForTraders",
        False, "https://help.fortraders.com/en/articles/12115321-instant-account-futures",
    ),
    ForTradersAccountType(
        "futures_fast_pro_1_step", "Futures",
        "FAST PRO · 1-step · For Traders X, not MT5",
        "FAST PRO · مرحلة واحدة · For Traders X وليس MT5",
        "available", "not_mt5",
        "Paid product; see current ForTraders offer",
        "منتج مدفوع؛ راجع العرض الحالي لدى ForTraders",
        False, "https://help.fortraders.com/en/articles/14470847-fast-pro-account-futures",
    ),
    ForTradersAccountType(
        "legacy_forex_fast_1_step", "Legacy accounts",
        "Legacy Forex FAST · purchased before 2026-06-08",
        "FAST Forex قديم · شراء قبل 2026-06-08",
        "legacy_existing_accounts", "mt5_outside_us",
        "Original purchase terms; not a current offer",
        "شروط الشراء الأصلية؛ ليس عرضًا حاليًا",
        True, "https://help.fortraders.com/en/articles/13459470-fast-account-forex",
    ),
    ForTradersAccountType(
        "legacy_forex_fast_static_1_step", "Legacy accounts",
        "Legacy Forex FAST STATIC · purchased before 2026-06-08",
        "FAST STATIC Forex قديم · شراء قبل 2026-06-08",
        "legacy_existing_accounts", "mt5_outside_us",
        "Original purchase terms; not a current offer",
        "شروط الشراء الأصلية؛ ليس عرضًا حاليًا",
        True, "https://help.fortraders.com/en/articles/12009861-fast-static-account-forex",
    ),
    ForTradersAccountType(
        "legacy_forex_classic_2_step", "Legacy accounts",
        "Legacy Forex CLASSIC · purchased before 2026-06-08",
        "CLASSIC Forex قديم · شراء قبل 2026-06-08",
        "legacy_existing_accounts", "mt5_outside_us",
        "Original purchase terms; not a current offer",
        "شروط الشراء الأصلية؛ ليس عرضًا حاليًا",
        True, "https://help.fortraders.com/en/articles/10401739-classic-account-forex",
    ),
    ForTradersAccountType(
        "legacy_forex_strike_3_step", "Legacy accounts",
        "Legacy Forex STRIKE · purchased before 2026-06-08",
        "STRIKE Forex قديم · شراء قبل 2026-06-08",
        "legacy_existing_accounts", "mt5_outside_us",
        "Original purchase terms; not a current offer",
        "شروط الشراء الأصلية؛ ليس عرضًا حاليًا",
        True, "https://help.fortraders.com/en/articles/11401568-strike-account-forex",
    ),
    ForTradersAccountType(
        "legacy_forex_instant", "Legacy accounts",
        "Legacy Forex INSTANT · purchased before 2026-06-08",
        "INSTANT Forex قديم · شراء قبل 2026-06-08",
        "legacy_existing_accounts", "mt5_outside_us",
        "Original purchase terms; not a current offer",
        "شروط الشراء الأصلية؛ ليس عرضًا حاليًا",
        True, "https://help.fortraders.com/en/articles/14635307-new-instant-account-forex",
    ),
    ForTradersAccountType(
        "legacy_forex_instant_pro", "Legacy accounts",
        "Legacy Forex INSTANT PRO · purchased before 2026-06-08",
        "INSTANT PRO Forex قديم · شراء قبل 2026-06-08",
        "legacy_existing_accounts", "mt5_outside_us",
        "Original purchase terms; not a current offer",
        "شروط الشراء الأصلية؛ ليس عرضًا حاليًا",
        True, "https://help.fortraders.com/en/articles/11830305-instant-pro-account-forex",
    ),
)

_BY_ID = {item.id: item for item in ACCOUNT_TYPES}


def is_fortraders_provider(value: str) -> bool:
    normalized = "".join(
        char for char in str(value or "").casefold() if char.isalnum())
    return normalized in {
        "fortraders",
        "fortradersltd",
        "fttrading",
        "fttradingltd",
    }


def find_account_type(type_id: str) -> Optional[ForTradersAccountType]:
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
            ACCOUNT_TYPES_SOURCE_URL,
            ACCOUNT_COMPARISON_SOURCE_URL,
            PLATFORMS_SOURCE_URL,
            TOURNAMENT_SOURCE_URL,
            LEGACY_ACCOUNTS_SOURCE_URL,
        ],
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }
