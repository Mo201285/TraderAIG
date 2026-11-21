from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from .models import Commission, ParsedPage


class ParseError(ValueError):
    """Raised when visible affiliate data does not meet the known contract."""


_HEADER_ALIASES = {
    "customer_id": {"customerid", "clientid", "customer number", "customernumber"},
    "commission_type": {"commissiontype", "type"},
    "amount": {"amount", "commissionamount", "commissionearned", "commissionvalue"},
    "purchase_price": {"purchaseprice", "saleprice", "orderprice", "price"},
    "product": {"product", "productname", "item"},
    "occurred_at": {"date", "commissiondate", "createdat", "transactiondate", "datetime"},
    "source_id": {"commissionid", "transactionid", "orderid"},
    "referral_code": {"referralcode", "affiliatecode"},
    "tier": {"tier", "commissiontier"},
}
_REQUIRED = {
    "customer_id",
    "commission_type",
    "amount",
    "purchase_price",
    "product",
    "occurred_at",
}
_NUMBER = re.compile(r"-?\d[\d.,]*")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_STAT_NUMBER = re.compile(r"((?:[$€£¥]\s*)?-?\d[\d.,]*)")
_WALLET_TERMS = ("wallet", "balance", "commission", "earned", "pending", "paid")
_REFERRAL_TERMS = ("referral",)


def _header_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _field_map(headers: Sequence[object]) -> dict[str, int]:
    normalized = [_header_key(value) for value in headers]
    result: dict[str, int] = {}
    for field, aliases in _HEADER_ALIASES.items():
        candidates = {_header_key(alias) for alias in aliases}
        for index, label in enumerate(normalized):
            if label in candidates:
                result[field] = index
                break
    missing = _REQUIRED - result.keys()
    if missing:
        raise ParseError("Visible commission table is missing required columns")
    return result


def _cell(row: Mapping[str, object] | Sequence[object], headers: Sequence[object], index: int) -> str:
    if isinstance(row, Mapping):
        value = row.get(str(headers[index]), "")
    else:
        value = row[index] if index < len(row) else ""
    return str(value).strip()


def parse_amount(value: object) -> Decimal:
    raw = str(value).strip()
    first_digit = re.search(r"\d", raw)
    prefix = raw[: first_digit.start()] if first_digit else raw
    negative = (raw.startswith("(") and raw.endswith(")")) or "-" in prefix
    normalized = re.sub(
        r"[$€£¥]|USD|EUR|GBP|CHF|CAD|AUD|JPY",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    number = normalized.replace("(", "").replace(")", "").replace(" ", "")
    if not _NUMBER.fullmatch(number):
        raise ParseError("Commission amount or purchase price is not numeric")
    if "," in number and "." in number:
        decimal_sep = "," if number.rfind(",") > number.rfind(".") else "."
        thousands_sep = "." if decimal_sep == "," else ","
        number = number.replace(thousands_sep, "").replace(decimal_sep, ".")
    elif "," in number:
        tail = number.rsplit(",", 1)[1]
        number = number.replace(",", "." if len(tail) != 3 else "")
    elif number.count(".") > 1:
        whole, fraction = number.rsplit(".", 1)
        number = whole.replace(".", "") + "." + fraction
    try:
        amount = Decimal(number)
    except InvalidOperation as exc:
        raise ParseError("Commission amount or purchase price is not numeric") from exc
    if not amount.is_finite():
        raise ParseError("Commission amount or purchase price is not numeric")
    return -abs(amount) if negative else abs(amount)


def _date(value: str) -> str:
    raw = value.strip()
    parsed: datetime | None = None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        for pattern in ("%d/%m/%Y", "%Y-%m-%d", "%m/%d/%Y"):
            try:
                parsed = datetime.combine(datetime.strptime(raw, pattern).date(), time.min)
                break
            except ValueError:
                continue
    if parsed is None:
        raise ParseError("Commission date is not recognized")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def _identifier(value: str, field: str) -> str:
    cleaned = value.strip()
    if not _SAFE_ID.fullmatch(cleaned) or "@" in cleaned:
        raise ParseError(f"Visible {field} is not a safe identifier")
    return cleaned


def _short_text(value: str, field: str) -> str:
    cleaned = " ".join(value.split())
    if not cleaned or len(cleaned) > 250 or "@" in cleaned:
        raise ParseError(f"Visible {field} is invalid")
    return cleaned


def _stats(raw: object, terms: tuple[str, ...]) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, str] = {}
    for label, value in raw.items():
        source_label = str(label)
        if "@" in source_label:
            continue
        normalized_label = re.sub(r"[^a-z0-9]", "", source_label.casefold())
        matching_terms = [term for term in terms if term in normalized_label]
        if not matching_terms:
            continue
        if "referral" in matching_terms:
            safe_label = "referral_count" if any(
                marker in normalized_label for marker in ("count", "customer", "referred")
            ) else "referral"
        elif "commission" in matching_terms:
            suffix = next(
                (term for term in ("pending", "paid", "earned") if term in normalized_label),
                "total",
            )
            safe_label = f"commission_{suffix}"
        elif "wallet" in matching_terms or "balance" in matching_terms:
            safe_label = "wallet_balance"
        else:
            safe_label = matching_terms[0]
        text = " ".join(str(value).split())
        if not text or "@" in text or len(text) > 80:
            continue
        number = _STAT_NUMBER.search(text)
        if not number:
            continue
        result[safe_label] = number.group(1).strip()
    return result


def _stable_commission_id(
    source_id: str,
    customer_id: str,
    commission_type: str,
    product: str,
    occurred_at: str,
) -> str:
    if source_id:
        identity: object = ["source", customer_id, source_id]
    else:
        identity = [
            customer_id,
            commission_type,
            product.casefold(),
            occurred_at,
        ]
    canonical = json.dumps(identity, ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return "ftc_" + digest[:44]  # Fits the webhook's 48-character limit.


def parse_visible_page(raw: Mapping[str, Any]) -> ParsedPage:
    headers = raw.get("headers")
    rows = raw.get("rows")
    if not isinstance(headers, list) or not isinstance(rows, list):
        raise ParseError("Visible commission table could not be read")
    indices = _field_map(headers)
    commissions: list[Commission] = []
    for row in rows:
        if not isinstance(row, (Mapping, list, tuple)):
            raise ParseError("Visible commission row has an unexpected shape")
        if isinstance(row, (list, tuple)) and len(row) < len(_REQUIRED):
            raise ParseError("Visible commission row is incomplete")
        customer_id = _identifier(_cell(row, headers, indices["customer_id"]), "customer ID")
        commission_type = _short_text(
            _cell(row, headers, indices["commission_type"]), "commission type"
        ).casefold()
        amount = parse_amount(_cell(row, headers, indices["amount"]))
        purchase_price = parse_amount(_cell(row, headers, indices["purchase_price"]))
        product = _short_text(_cell(row, headers, indices["product"]), "product")
        occurred_at = _date(_cell(row, headers, indices["occurred_at"]))
        source_id = ""
        if "source_id" in indices:
            source_id_value = _cell(row, headers, indices["source_id"])
            if source_id_value:
                source_id = _identifier(source_id_value, "commission ID")
        referral_code = ""
        if "referral_code" in indices:
            referral_code = _cell(row, headers, indices["referral_code"])[:128]
            if "@" in referral_code:
                referral_code = ""
        tier = ""
        if "tier" in indices:
            tier = _cell(row, headers, indices["tier"])[:80]
            if "@" in tier:
                tier = ""
        commission_id = _stable_commission_id(
            source_id, customer_id, commission_type, product, occurred_at
        )
        commissions.append(
            Commission(
                commission_id=commission_id,
                customer_id=customer_id,
                commission_type=commission_type,
                amount=amount,
                purchase_price=purchase_price,
                product=product,
                occurred_at=occurred_at,
                referral_code=referral_code,
                tier=tier,
                source_id=source_id,
            )
        )
    wallet = _stats(raw.get("wallet"), _WALLET_TERMS)
    referrals = _stats(raw.get("referrals"), _REFERRAL_TERMS)
    next_url = raw.get("next_url")
    if next_url is not None and not isinstance(next_url, str):
        raise ParseError("Visible pagination link is invalid")
    return ParsedPage(tuple(commissions), wallet, referrals, next_url)
