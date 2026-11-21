from decimal import Decimal

import pytest

from ft_affiliate.parser import ParseError, parse_amount, parse_visible_page


HEADERS = [
    "Customer ID",
    "Commission Type",
    "Amount",
    "Purchase Price",
    "Product",
    "Date",
]


def _page(amount="$12.50", commission_type=" First "):
    return {
        "headers": HEADERS,
        "rows": [["1042", commission_type, amount, "$250.00", "Challenge Basic", "2026-10-28"]],
        "wallet": {"Wallet balance": "$88.00", "Referral count": "4"},
        "referrals": {"Referral count": "4"},
    }


def test_normalizes_visible_row_and_stable_id_ignores_mutable_amount():
    first = parse_visible_page(_page("$12.50"))
    changed = parse_visible_page(_page("$13.00"))
    changed_price = _page("$13.00")
    changed_price["rows"][0][3] = "$275.00"
    changed_price_id = parse_visible_page(changed_price).commissions[0].commission_id

    assert first.commissions[0].amount == Decimal("12.50")
    assert first.commissions[0].commission_type == "first"
    assert first.commissions[0].occurred_at == "2026-10-28T00:00:00+00:00"
    assert first.commissions[0].commission_id == changed.commissions[0].commission_id
    assert first.commissions[0].commission_id == changed_price_id
    assert first.commissions[0].commission_id.startswith("ftc_")
    assert len(first.commissions[0].commission_id) <= 48
    assert first.wallet == {"wallet_balance": "$88.00"}
    assert first.referrals == {"referral_count": "4"}


def test_normalizes_money_and_rejects_unrecognized_headers_or_bad_data():
    assert parse_amount("(€1.234,56)") == Decimal("-1234.56")
    assert parse_amount("-$2.30") == Decimal("-2.30")
    assert parse_amount("$1,250.00") == Decimal("1250.00")
    with pytest.raises(ParseError, match="missing required columns"):
        parse_visible_page({"headers": ["Customer", "Product"], "rows": []})
    broken = _page()
    broken["rows"] = [["customer@example.com", "first", "1", "250", "Challenge", "2026-10-28"]]
    with pytest.raises(ParseError, match="safe identifier"):
        parse_visible_page(broken)


def test_optional_source_identifier_is_preferred_for_stable_id():
    page = {
        "headers": HEADERS + ["Transaction ID"],
        "rows": [
            ["1042", "first", "12.50", "250.00", "Challenge", "2026-10-28", "order-17"]
        ],
    }
    one = parse_visible_page(page).commissions[0]
    page["rows"][0][2] = "15.00"
    two = parse_visible_page(page).commissions[0]
    assert one.commission_id == two.commission_id
    assert one.source_id == "order-17"
