"""Utility-credit ledger: double-entry, behind a flag, no sale.

Internal-economy design (adopted 2026-12-16, design §2/§4/§6):
utility credits are a prepaid service balance inside the platform.
This build is the ledger only, behind ``TRADERAIG_UTILITY_CREDITS``
(default off, no user activation, no route, no UI):

* every movement is a double-entry transaction -- one debit leg, one
  credit leg, equal integer amounts, a named reason -- so the
  deferred service liability is auditable like the truth chain;
* credits are non-transferable between users, not redeemable for
  cash, carry no market price and no yield; the refusals are named
  (``credits_non_transferable`` / ``credits_not_redeemable`` /
  ``credit_sale_not_enabled``) rather than absent-by-accident;
* the only sources are grants: plan quota and promotional grants.
  A promotional grant requires a recorded decision reference and the
  cap that decision declared -- no silent grants, no invented cap;
* granted credits expire at the expiry declared on the grant;
  consumption draws FIFO by earliest expiry, and ``expire_due``
  posts the expiry of whatever an expired lot still holds;
* credits buy services only. Nothing here touches risk limits,
  governance, live consent, clearance, or execution priority --
  those are not for sale (design §3).

Sale (a purchased bucket) is a later gated phase: there is no price
column, no payment path, and ``purchase`` refuses by name until a
separate decision builds it. Balances are per user, never combined
across users; the only aggregate is the platform's deferred service
liability, which is a liability figure, not a user total.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from persistence.models import UtilityCreditEntryDB

__all__ = [
    "ENV_FLAG",
    "REASONS",
    "UtilityCreditError",
    "UtilityCreditsLedger",
    "credits_enabled_by_env",
]

ENV_FLAG = "TRADERAIG_UTILITY_CREDITS"

# Named reasons: the closed vocabulary every leg must carry.
REASON_PLAN_QUOTA_GRANT = "plan_quota_grant"
REASON_PROMOTIONAL_GRANT = "promotional_grant"
REASON_SERVICE_CONSUMPTION = "service_consumption"
REASON_GRANTED_EXPIRY = "granted_expiry"
REASONS = (
    REASON_PLAN_QUOTA_GRANT,
    REASON_PROMOTIONAL_GRANT,
    REASON_SERVICE_CONSUMPTION,
    REASON_GRANTED_EXPIRY,
)
_GRANT_REASONS = (REASON_PLAN_QUOTA_GRANT, REASON_PROMOTIONAL_GRANT)

# Contra accounts (the system side of every transaction).
ACCT_DEFERRED_SERVICE_REVENUE = "system:deferred_service_revenue"
ACCT_PROMOTIONAL_EXPENSE = "system:promotional_expense"
ACCT_SERVICE_CONSUMPTION = "system:service_consumption"
ACCT_EXPIRY_RELEASE = "system:expiry_release"


def credits_enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0").strip().lower() in (
        "1", "true", "yes", "on")


class UtilityCreditError(RuntimeError):
    """Named refusal: ``code`` is the machine-readable reason."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _user_account(user_id: str) -> str:
    return f"user:{user_id}:granted"


def _valid_amount(amount: Any) -> int:
    if isinstance(amount, bool) or not isinstance(amount, int) \
            or amount <= 0:
        raise UtilityCreditError(
            "invalid_credit_amount",
            "credits move in positive whole units only")
    return amount


class UtilityCreditsLedger:
    """Double-entry utility-credit ledger over one DB session.

    ``enabled=None`` reads the env flag (default off). Tests pass
    ``enabled=True`` explicitly; production callers must not -- the
    flag is the activation decision, and it is not taken yet.
    """

    def __init__(self, session: Session,
                 enabled: Optional[bool] = None) -> None:
        self._session = session
        self._enabled = credits_enabled_by_env() \
            if enabled is None else bool(enabled)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise UtilityCreditError(
                "utility_credits_disabled",
                "utility credits are behind a flag and not activated")

    # -- posting ----------------------------------------------------

    def _existing(self, idempotency_key: str) -> Optional[Dict[str, Any]]:
        if not idempotency_key:
            return None
        row = self._session.execute(
            select(UtilityCreditEntryDB).where(
                UtilityCreditEntryDB.idempotency_key
                == idempotency_key)).scalars().first()
        if row is None:
            return None
        return self._transaction(row.transaction_id, already_posted=True)

    def _transaction(self, transaction_id: str,
                     already_posted: bool = False) -> Dict[str, Any]:
        rows = self._session.execute(
            select(UtilityCreditEntryDB).where(
                UtilityCreditEntryDB.transaction_id == transaction_id)
        ).scalars().all()
        legs = [self._leg(r) for r in rows]
        first = legs[0] if legs else {}
        return {
            "transaction_id": transaction_id,
            "reason": first.get("reason", ""),
            "amount_credits": first.get("amount_credits", 0),
            "user_id": next((leg["user_id"] for leg in legs
                             if leg["user_id"]), ""),
            "legs": legs,
            "already_posted": already_posted,
        }

    @staticmethod
    def _leg(row: UtilityCreditEntryDB) -> Dict[str, Any]:
        return {
            "entry_id": row.entry_id,
            "transaction_id": row.transaction_id,
            "account_key": row.account_key,
            "user_id": row.user_id,
            "direction": row.direction,
            "amount_credits": row.amount_credits,
            "reason": row.reason,
            "bucket": row.bucket,
            "lot_id": row.lot_id,
            "expires_at": row.expires_at,
            "actor": row.actor,
            "reference": row.reference,
            "allocations": json.loads(row.allocations_json or "[]"),
            "created_at": row.created_at,
        }

    def _post(self, *, reason: str, amount: int, user_id: str,
              debit_account: str, credit_account: str, actor: str,
              reference: str, idempotency_key: str, now: float,
              lot_id: str = "", expires_at: Optional[float] = None,
              allocations: Optional[List[Dict[str, Any]]] = None,
              ) -> Dict[str, Any]:
        existing = self._existing(idempotency_key)
        if existing is not None:
            return existing
        transaction_id = uuid.uuid4().hex
        common = dict(
            transaction_id=transaction_id,
            amount_credits=amount,
            reason=reason,
            bucket="granted",
            lot_id=lot_id,
            expires_at=expires_at,
            actor=str(actor or ""),
            reference=str(reference or ""),
            allocations_json=json.dumps(allocations or []),
            created_at=float(now),
        )
        self._session.add(UtilityCreditEntryDB(
            entry_id=uuid.uuid4().hex,
            account_key=debit_account,
            user_id=user_id if debit_account.startswith("user:") else "",
            direction="debit",
            idempotency_key=idempotency_key or None,
            **common))
        self._session.add(UtilityCreditEntryDB(
            entry_id=uuid.uuid4().hex,
            account_key=credit_account,
            user_id=user_id if credit_account.startswith("user:") else "",
            direction="credit",
            idempotency_key=None,
            **common))
        self._session.commit()
        return self._transaction(transaction_id)

    # -- grants -----------------------------------------------------

    def grant(self, user_id: str, amount: int, *, reason: str,
              expires_at: float, actor: str = "",
              decision_ref: str = "", decision_cap: Optional[int] = None,
              idempotency_key: str = "",
              now: Optional[float] = None) -> Dict[str, Any]:
        """Grant credits into a user's granted bucket as a new lot.

        Granted credits always carry a declared expiry (design §4).
        A promotional grant additionally requires the recorded
        decision reference and the cap that decision declared.
        """
        self._require_enabled()
        amount = _valid_amount(amount)
        if not str(user_id or "").strip():
            raise UtilityCreditError("credit_user_required")
        if reason not in _GRANT_REASONS:
            raise UtilityCreditError(
                "unknown_credit_reason", f"not a grant reason: {reason}")
        now = time.time() if now is None else float(now)
        if expires_at is None or float(expires_at) <= now:
            raise UtilityCreditError(
                "grant_expiry_required",
                "granted credits expire at a declared future time")
        if reason == REASON_PROMOTIONAL_GRANT:
            if not str(decision_ref or "").strip():
                raise UtilityCreditError(
                    "promotional_decision_required",
                    "no silent promotional grants")
            if decision_cap is None or amount > int(decision_cap):
                raise UtilityCreditError(
                    "promotional_cap_exceeded",
                    "grant exceeds the cap its decision declared")
            contra = ACCT_PROMOTIONAL_EXPENSE
            reference = str(decision_ref)
        else:
            contra = ACCT_DEFERRED_SERVICE_REVENUE
            reference = str(decision_ref or "")
        lot_id = uuid.uuid4().hex
        return self._post(
            reason=reason, amount=amount, user_id=str(user_id),
            debit_account=contra,
            credit_account=_user_account(str(user_id)),
            actor=actor, reference=reference,
            idempotency_key=idempotency_key, now=now,
            lot_id=lot_id, expires_at=float(expires_at))

    # -- lots / balance ----------------------------------------------

    def _lots(self, user_id: str) -> List[Dict[str, Any]]:
        """Grant lots with remaining amounts, earliest expiry first."""
        rows = self._session.execute(
            select(UtilityCreditEntryDB).where(
                UtilityCreditEntryDB.user_id == str(user_id))
            .order_by(UtilityCreditEntryDB.created_at.asc())
        ).scalars().all()
        lots: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            if row.reason in _GRANT_REASONS \
                    and row.direction == "credit":
                lots[row.lot_id] = {
                    "lot_id": row.lot_id,
                    "granted": row.amount_credits,
                    "remaining": row.amount_credits,
                    "expires_at": row.expires_at,
                    "reason": row.reason,
                }
            elif row.reason in (REASON_SERVICE_CONSUMPTION,
                                REASON_GRANTED_EXPIRY) \
                    and row.direction == "debit":
                for alloc in json.loads(row.allocations_json or "[]"):
                    lot = lots.get(str(alloc.get("lot_id") or ""))
                    if lot is not None:
                        lot["remaining"] -= int(
                            alloc.get("amount_credits") or 0)
        return sorted(
            lots.values(),
            key=lambda lot: (lot["expires_at"] is None,
                             lot["expires_at"] or 0.0))

    def balance(self, user_id: str,
                now: Optional[float] = None) -> Dict[str, Any]:
        """Spendable granted balance; expired lots never count, even
        before ``expire_due`` posts their expiry."""
        now = time.time() if now is None else float(now)
        lots = self._lots(user_id)
        spendable = sum(
            lot["remaining"] for lot in lots
            if lot["remaining"] > 0
            and (lot["expires_at"] is None or lot["expires_at"] > now))
        expired_unposted = sum(
            lot["remaining"] for lot in lots
            if lot["remaining"] > 0
            and lot["expires_at"] is not None
            and lot["expires_at"] <= now)
        return {
            "user_id": str(user_id),
            "enabled": self._enabled,
            "granted_credits": spendable,
            "expired_unposted_credits": expired_unposted,
            "transferable": False,
            "redeemable": False,
        }

    # -- consumption / expiry ----------------------------------------

    def consume(self, user_id: str, amount: int, *, service_code: str,
                actor: str = "", idempotency_key: str = "",
                now: Optional[float] = None) -> Dict[str, Any]:
        """Spend credits on a named service, FIFO by earliest expiry."""
        self._require_enabled()
        amount = _valid_amount(amount)
        if not str(service_code or "").strip():
            raise UtilityCreditError(
                "service_code_required",
                "consumption names the service it bought")
        existing = self._existing(idempotency_key)
        if existing is not None:
            return existing
        now = time.time() if now is None else float(now)
        allocations: List[Dict[str, Any]] = []
        left = amount
        for lot in self._lots(user_id):
            if left <= 0:
                break
            if lot["remaining"] <= 0:
                continue
            if lot["expires_at"] is not None \
                    and lot["expires_at"] <= now:
                continue
            take = min(left, lot["remaining"])
            allocations.append(
                {"lot_id": lot["lot_id"], "amount_credits": take})
            left -= take
        if left > 0:
            raise UtilityCreditError(
                "insufficient_credits",
                f"balance short by {left} credits")
        return self._post(
            reason=REASON_SERVICE_CONSUMPTION, amount=amount,
            user_id=str(user_id),
            debit_account=_user_account(str(user_id)),
            credit_account=ACCT_SERVICE_CONSUMPTION,
            actor=actor, reference=str(service_code),
            idempotency_key=idempotency_key, now=now,
            allocations=allocations)

    def expire_due(self, now: Optional[float] = None,
                   actor: str = "system") -> List[Dict[str, Any]]:
        """Post expiry for every expired lot still holding credits.

        Idempotent per lot: a second run finds nothing left to expire.
        """
        self._require_enabled()
        now = time.time() if now is None else float(now)
        user_ids = [row[0] for row in self._session.execute(
            select(UtilityCreditEntryDB.user_id).where(
                UtilityCreditEntryDB.user_id != "").distinct()).all()]
        posted = []
        for user_id in user_ids:
            for lot in self._lots(user_id):
                if lot["remaining"] <= 0 \
                        or lot["expires_at"] is None \
                        or lot["expires_at"] > now:
                    continue
                posted.append(self._post(
                    reason=REASON_GRANTED_EXPIRY,
                    amount=lot["remaining"], user_id=user_id,
                    debit_account=_user_account(user_id),
                    credit_account=ACCT_EXPIRY_RELEASE,
                    actor=actor, reference=lot["lot_id"],
                    idempotency_key=f"expiry:{lot['lot_id']}",
                    now=now, lot_id=lot["lot_id"],
                    expires_at=lot["expires_at"],
                    allocations=[{"lot_id": lot["lot_id"],
                                  "amount_credits": lot["remaining"]}]))
        return posted

    # -- reads --------------------------------------------------------

    def statement(self, user_id: str, limit: int = 100,
                  ) -> List[Dict[str, Any]]:
        rows = self._session.execute(
            select(UtilityCreditEntryDB).where(
                UtilityCreditEntryDB.user_id == str(user_id))
            .order_by(UtilityCreditEntryDB.created_at.asc())
            .limit(int(limit))).scalars().all()
        return [self._leg(r) for r in rows]

    def deferred_service_liability(self,
                                   now: Optional[float] = None) -> int:
        """Platform-wide outstanding granted credits (a liability
        figure for internal reporting, never a per-user total)."""
        now = time.time() if now is None else float(now)
        user_ids = [row[0] for row in self._session.execute(
            select(UtilityCreditEntryDB.user_id).where(
                UtilityCreditEntryDB.user_id != "").distinct()).all()]
        return sum(self.balance(uid, now=now)["granted_credits"]
                   for uid in user_ids)

    def verify_double_entry(self) -> Dict[str, Any]:
        """Every transaction: exactly one debit, one credit, equal."""
        rows = self._session.execute(
            select(UtilityCreditEntryDB)).scalars().all()
        by_txn: Dict[str, List[UtilityCreditEntryDB]] = {}
        for row in rows:
            by_txn.setdefault(row.transaction_id, []).append(row)
        broken = []
        for txn_id, legs in by_txn.items():
            debits = [leg for leg in legs if leg.direction == "debit"]
            credits = [leg for leg in legs if leg.direction == "credit"]
            if len(debits) != 1 or len(credits) != 1 \
                    or debits[0].amount_credits \
                    != credits[0].amount_credits:
                broken.append(txn_id)
        return {"transactions": len(by_txn), "broken": broken,
                "balanced": not broken}

    # -- named refusals (design §2/§5/§6) -----------------------------

    def transfer(self, from_user: str, to_user: str,
                 amount: int) -> Dict[str, Any]:
        raise UtilityCreditError(
            "credits_non_transferable",
            "utility credits never move between users")

    def redeem(self, user_id: str, amount: int) -> Dict[str, Any]:
        raise UtilityCreditError(
            "credits_not_redeemable",
            "utility credits are not redeemable for cash")

    def purchase(self, user_id: str, amount: int) -> Dict[str, Any]:
        raise UtilityCreditError(
            "credit_sale_not_enabled",
            "sale is a later gated phase, not built")
