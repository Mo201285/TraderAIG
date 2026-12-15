"""Utility-credit ledger (internal-economy design, adopted 2026-12-16).

Double-entry, named reasons, non-transferable, no sale/redemption/
yield, behind TRADERAIG_UTILITY_CREDITS (default off, no activation).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.utility_credits import (  # noqa: E402
    UtilityCreditError, UtilityCreditsLedger, credits_enabled_by_env)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import UtilityCreditEntryDB  # noqa: E402

NOW = 1767225600.0  # 2026-01-01T00:00:00Z
DAY = 86400.0


@pytest.fixture()
def session():
    s = bind_test_session()
    s.query(UtilityCreditEntryDB).delete()
    s.commit()
    yield s
    s.query(UtilityCreditEntryDB).delete()
    s.commit()
    s.close()


@pytest.fixture()
def ledger(session):
    return UtilityCreditsLedger(session, enabled=True)


def _grant(ledger, user="u1", amount=100, days=30, **kw):
    return ledger.grant(
        user, amount, reason="plan_quota_grant",
        expires_at=NOW + days * DAY, actor="system", now=NOW, **kw)


def test_flag_defaults_off_and_mutations_refuse(session, monkeypatch):
    monkeypatch.delenv("TRADERAIG_UTILITY_CREDITS", raising=False)
    assert credits_enabled_by_env() is False
    off = UtilityCreditsLedger(session)  # env-driven: off
    assert off.enabled is False
    with pytest.raises(UtilityCreditError) as exc:
        _grant(off)
    assert exc.value.code == "utility_credits_disabled"
    with pytest.raises(UtilityCreditError) as exc:
        off.consume("u1", 1, service_code="lab_run", now=NOW)
    assert exc.value.code == "utility_credits_disabled"
    assert off.balance("u1", now=NOW)["granted_credits"] == 0


def test_grant_is_double_entry_with_named_reason(ledger):
    txn = _grant(ledger)
    legs = txn["legs"]
    assert len(legs) == 2
    debit = next(leg for leg in legs if leg["direction"] == "debit")
    credit = next(leg for leg in legs if leg["direction"] == "credit")
    assert debit["account_key"] == "system:deferred_service_revenue"
    assert credit["account_key"] == "user:u1:granted"
    assert debit["amount_credits"] == credit["amount_credits"] == 100
    assert {leg["reason"] for leg in legs} == {"plan_quota_grant"}
    assert ledger.verify_double_entry() == {
        "transactions": 1, "broken": [], "balanced": True}
    assert ledger.balance("u1", now=NOW)["granted_credits"] == 100
    assert ledger.deferred_service_liability(now=NOW) == 100


def test_promotional_grant_requires_decision_and_cap(ledger):
    with pytest.raises(UtilityCreditError) as exc:
        ledger.grant("u1", 50, reason="promotional_grant",
                     expires_at=NOW + DAY, now=NOW)
    assert exc.value.code == "promotional_decision_required"
    with pytest.raises(UtilityCreditError) as exc:
        ledger.grant("u1", 50, reason="promotional_grant",
                     expires_at=NOW + DAY, now=NOW,
                     decision_ref="gov-2026-12-16", decision_cap=40)
    assert exc.value.code == "promotional_cap_exceeded"
    txn = ledger.grant("u1", 40, reason="promotional_grant",
                       expires_at=NOW + DAY, now=NOW,
                       decision_ref="gov-2026-12-16", decision_cap=40)
    debit = next(leg for leg in txn["legs"]
                 if leg["direction"] == "debit")
    assert debit["account_key"] == "system:promotional_expense"
    assert debit["reference"] == "gov-2026-12-16"


def test_grant_validation(ledger):
    with pytest.raises(UtilityCreditError) as exc:
        _grant(ledger, amount=0)
    assert exc.value.code == "invalid_credit_amount"
    with pytest.raises(UtilityCreditError) as exc:
        _grant(ledger, amount=True)
    assert exc.value.code == "invalid_credit_amount"
    with pytest.raises(UtilityCreditError) as exc:
        ledger.grant("u1", 10, reason="purchase",
                     expires_at=NOW + DAY, now=NOW)
    assert exc.value.code == "unknown_credit_reason"
    with pytest.raises(UtilityCreditError) as exc:
        ledger.grant("u1", 10, reason="plan_quota_grant",
                     expires_at=NOW - DAY, now=NOW)
    assert exc.value.code == "grant_expiry_required"


def test_consume_fifo_by_expiry_and_insufficient_refuses(ledger):
    _grant(ledger, amount=30, days=60)
    _grant(ledger, amount=50, days=10)  # expires sooner: drawn first
    txn = ledger.consume("u1", 60, service_code="lab_run_extra",
                         now=NOW)
    debit = next(leg for leg in txn["legs"]
                 if leg["direction"] == "debit")
    assert [a["amount_credits"] for a in debit["allocations"]] == [50, 10]
    assert debit["reference"] == "lab_run_extra"
    assert ledger.balance("u1", now=NOW)["granted_credits"] == 20
    with pytest.raises(UtilityCreditError) as exc:
        ledger.consume("u1", 21, service_code="lab_run_extra", now=NOW)
    assert exc.value.code == "insufficient_credits"
    with pytest.raises(UtilityCreditError) as exc:
        ledger.consume("u1", 1, service_code="", now=NOW)
    assert exc.value.code == "service_code_required"
    assert ledger.verify_double_entry()["balanced"] is True


def test_expired_lots_never_spendable_and_expire_due_posts(ledger):
    _grant(ledger, amount=70, days=10)
    _grant(ledger, amount=30, days=90)
    later = NOW + 11 * DAY
    bal = ledger.balance("u1", now=later)
    assert bal["granted_credits"] == 30
    assert bal["expired_unposted_credits"] == 70
    with pytest.raises(UtilityCreditError) as exc:
        ledger.consume("u1", 31, service_code="report", now=later)
    assert exc.value.code == "insufficient_credits"
    posted = ledger.expire_due(now=later)
    assert len(posted) == 1
    assert posted[0]["reason"] == "granted_expiry"
    assert posted[0]["amount_credits"] == 70
    assert ledger.expire_due(now=later) == []  # idempotent
    bal = ledger.balance("u1", now=later)
    assert bal["granted_credits"] == 30
    assert bal["expired_unposted_credits"] == 0
    assert ledger.deferred_service_liability(now=later) == 30


def test_idempotent_posting(ledger):
    first = _grant(ledger, idempotency_key="quota:u1:2026-01")
    again = _grant(ledger, idempotency_key="quota:u1:2026-01")
    assert again["transaction_id"] == first["transaction_id"]
    assert again["already_posted"] is True
    assert ledger.balance("u1", now=NOW)["granted_credits"] == 100
    spend = ledger.consume("u1", 10, service_code="report",
                           idempotency_key="spend:1", now=NOW)
    spend_again = ledger.consume("u1", 10, service_code="report",
                                 idempotency_key="spend:1", now=NOW)
    assert spend_again["transaction_id"] == spend["transaction_id"]
    assert ledger.balance("u1", now=NOW)["granted_credits"] == 90


def test_balances_are_per_user_never_combined(ledger):
    _grant(ledger, user="u1", amount=100)
    _grant(ledger, user="u2", amount=5)
    ledger.consume("u1", 100, service_code="report", now=NOW)
    assert ledger.balance("u1", now=NOW)["granted_credits"] == 0
    assert ledger.balance("u2", now=NOW)["granted_credits"] == 5
    assert [leg["user_id"] for leg in ledger.statement("u2")] == ["u2"]


def test_transfer_redemption_and_sale_refuse_by_name(ledger):
    _grant(ledger)
    with pytest.raises(UtilityCreditError) as exc:
        ledger.transfer("u1", "u2", 10)
    assert exc.value.code == "credits_non_transferable"
    with pytest.raises(UtilityCreditError) as exc:
        ledger.redeem("u1", 10)
    assert exc.value.code == "credits_not_redeemable"
    with pytest.raises(UtilityCreditError) as exc:
        ledger.purchase("u1", 10)
    assert exc.value.code == "credit_sale_not_enabled"
    bal = ledger.balance("u1", now=NOW)
    assert bal["transferable"] is False
    assert bal["redeemable"] is False
    assert bal["granted_credits"] == 100
