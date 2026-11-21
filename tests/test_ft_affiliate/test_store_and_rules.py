from decimal import Decimal

from ft_affiliate.models import Rule
from ft_affiliate.parser import parse_visible_page
from ft_affiliate.rules import match_rule
from ft_affiliate.store import AffiliateStore


def _commission(kind="first", amount="12.50", customer="1042"):
    page = {
        "headers": [
            "Customer ID",
            "Commission Type",
            "Amount",
            "Purchase Price",
            "Product",
            "Date",
        ],
        "rows": [[customer, kind, amount, "250.00", "Challenge Basic", "2026-10-28"]],
    }
    return parse_visible_page(page).commissions[0]


def test_collection_upserts_commissions_and_claims_are_local_and_idempotent(tmp_path):
    store = AffiliateStore(tmp_path / "ft.sqlite3")
    commission = _commission()
    snapshot_a, count_a = store.record_collection(
        [parse_visible_page({"headers": [
            "Customer ID", "Commission Type", "Amount", "Purchase Price", "Product", "Date"
        ], "rows": [["1042", "first", "12.50", "250.00", "Challenge Basic", "2026-10-28"]]})]
    )
    store.record_collection([parse_visible_page({
        "headers": [
            "Customer ID", "Commission Type", "Amount", "Purchase Price", "Product", "Date"
        ],
        "rows": [["1042", "first", "13.00", "250.00", "Challenge Basic", "2026-10-28"]],
    })])
    assert count_a == 1
    assert snapshot_a.startswith("fts_")
    rows = store.claimed_commissions()
    assert rows == []
    store.claim_customer("1042", "trader-user-7")
    rows = store.claimed_commissions()
    assert len(rows) == 1
    assert rows[0]["commission_id"] == commission.commission_id
    assert rows[0]["amount"] == "13.00"
    assert rows[0]["trader_user_id"] == "trader-user-7"


def test_only_positive_first_commission_matches_default_rule():
    rule = Rule(
        name="first-purchase",
        commission_type="first",
        product="*",
        product_id="challenge_basic",
        minimum_commission=Decimal("0.01"),
    )
    assert match_rule("first", "Challenge Basic", Decimal("1"), (rule,)) is rule
    assert match_rule("first", "Challenge Basic", Decimal("0"), (rule,)) is None
    assert match_rule("sub-affiliate", "Challenge Basic", Decimal("20"), (rule,)) is None
    assert match_rule("first", "Challenge Basic", Decimal("-1"), (rule,)) is None
