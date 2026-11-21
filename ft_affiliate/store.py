from __future__ import annotations

import json
import hashlib
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from .models import Entitlement, ParsedPage


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: datetime | None = None) -> str:
    current = value or _utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).isoformat(timespec="seconds")


class AffiliateStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with closing(sqlite3.connect(self.path, timeout=30)) as connection, connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA busy_timeout = 30000")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    collected_at TEXT NOT NULL,
                    wallet_json TEXT NOT NULL,
                    referrals_json TEXT NOT NULL,
                    page_count INTEGER NOT NULL,
                    commission_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS commissions (
                    commission_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    commission_type TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    purchase_price TEXT NOT NULL,
                    product TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    referral_code TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL REFERENCES snapshots(snapshot_id)
                );
                CREATE TABLE IF NOT EXISTS referred_customers (
                    customer_id TEXT PRIMARY KEY,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS claims (
                    customer_id TEXT PRIMARY KEY,
                    trader_user_id TEXT NOT NULL,
                    claimed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS entitlement_queue (
                    entitlement_id TEXT PRIMARY KEY,
                    commission_id TEXT NOT NULL UNIQUE REFERENCES commissions(commission_id),
                    customer_id TEXT NOT NULL,
                    customer_ref TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    product TEXT NOT NULL,
                    plan TEXT NOT NULL,
                    service TEXT NOT NULL,
                    commission_amount TEXT NOT NULL,
                    purchase_price TEXT NOT NULL,
                    commission_type TEXT NOT NULL,
                    commission_occurred_at TEXT NOT NULL,
                    referral_code TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TEXT,
                    last_attempt_at TEXT,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_commissions_customer
                    ON commissions(customer_id);
                CREATE INDEX IF NOT EXISTS idx_entitlement_delivery
                    ON entitlement_queue(status, next_attempt_at);
                """
            )

    def record_collection(self, pages: Iterable[ParsedPage]) -> tuple[str, int]:
        page_list = list(pages)
        commissions = [row for page in page_list for row in page.commissions]
        wallet: dict[str, str] = {}
        referrals: dict[str, str] = {}
        for page in page_list:
            wallet.update(page.wallet)
            referrals.update(page.referrals)
        collected_at = _utc_now().isoformat(timespec="microseconds")
        snapshot_hash = hashlib.sha256(
            (collected_at + str(len(commissions))).encode("utf-8")
        ).hexdigest()
        snapshot_id = f"fts_{snapshot_hash}"
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO snapshots
                   (snapshot_id, collected_at, wallet_json, referrals_json,
                    page_count, commission_count)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    snapshot_id,
                    collected_at,
                    json.dumps(wallet, sort_keys=True, separators=(",", ":")),
                    json.dumps(referrals, sort_keys=True, separators=(",", ":")),
                    len(page_list),
                    len(commissions),
                ),
            )
            for commission in commissions:
                connection.execute(
                    """INSERT INTO commissions (
                           commission_id, customer_id, commission_type, amount, purchase_price,
                           product, occurred_at, referral_code, tier, source_id, first_seen_at,
                           last_seen_at, snapshot_id
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(commission_id) DO UPDATE SET
                           customer_id = excluded.customer_id,
                           commission_type = excluded.commission_type,
                           amount = excluded.amount,
                           purchase_price = excluded.purchase_price,
                           product = excluded.product,
                           occurred_at = excluded.occurred_at,
                           referral_code = excluded.referral_code,
                           tier = excluded.tier,
                           source_id = excluded.source_id,
                           last_seen_at = excluded.last_seen_at,
                           snapshot_id = excluded.snapshot_id""",
                    (
                        commission.commission_id,
                        commission.customer_id,
                        commission.commission_type,
                        format(commission.amount, "f"),
                        format(commission.purchase_price, "f"),
                        commission.product,
                        commission.occurred_at,
                        commission.referral_code,
                        commission.tier,
                        commission.source_id,
                        collected_at,
                        collected_at,
                        snapshot_id,
                    ),
                )
            for commission in commissions:
                connection.execute(
                    """INSERT INTO referred_customers (customer_id, first_seen_at, last_seen_at)
                       VALUES (?, ?, ?)
                       ON CONFLICT(customer_id) DO UPDATE SET last_seen_at = excluded.last_seen_at""",
                    (commission.customer_id, collected_at, collected_at),
                )
        return snapshot_id, len(commissions)

    def claim_customer(self, customer_id: str, trader_user_id: str) -> None:
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", customer_id)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}", trader_user_id)
        ):
            raise ValueError("Claim values must be local identifiers")
        now = _timestamp()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO claims (customer_id, trader_user_id, claimed_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(customer_id) DO UPDATE SET
                       trader_user_id = excluded.trader_user_id,
                       claimed_at = excluded.claimed_at""",
                (customer_id, trader_user_id, now),
            )
            connection.execute(
                """UPDATE entitlement_queue SET customer_ref = ?, updated_at = ?
                   WHERE customer_id = ? AND status IN ('pending', 'dead')""",
                (trader_user_id, now, customer_id),
            )

    def claimed_commissions(self) -> list[sqlite3.Row]:
        with closing(self._connect()) as connection, connection:
            return list(
                connection.execute(
                    """SELECT c.*, cl.trader_user_id
                       FROM commissions AS c
                       JOIN claims AS cl ON cl.customer_id = c.customer_id
                       ORDER BY c.occurred_at, c.commission_id"""
                )
            )

    def create_entitlement(self, entitlement: Entitlement) -> bool:
        now = _timestamp()
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """INSERT OR IGNORE INTO entitlement_queue (
                       entitlement_id, commission_id, customer_id, customer_ref, product_id,
                       product, plan, service, commission_amount, purchase_price,
                       commission_type, commission_occurred_at, referral_code, tier,
                       status, attempts, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?)""",
                (
                    entitlement.entitlement_id,
                    entitlement.commission_id,
                    entitlement.customer_id,
                    entitlement.customer_ref,
                    entitlement.product_id,
                    entitlement.product,
                    entitlement.plan,
                    entitlement.service,
                    entitlement.commission_amount,
                    entitlement.purchase_price,
                    entitlement.commission_type,
                    entitlement.commission_occurred_at,
                    entitlement.referral_code,
                    entitlement.tier,
                    now,
                    now,
                ),
            )
            return cursor.rowcount == 1

    def queue_counts(self) -> dict[str, int]:
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM entitlement_queue GROUP BY status"
            )
            return {row["status"]: int(row["count"]) for row in rows}

    def recover_stuck(self, now: datetime | None = None) -> int:
        current = now or _utc_now()
        cutoff = _timestamp(current - timedelta(minutes=10))
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """UPDATE entitlement_queue
                   SET status = 'pending', updated_at = ?, next_attempt_at = NULL
                   WHERE status = 'provisioning' AND updated_at < ?""",
                (_timestamp(current), cutoff),
            )
            return cursor.rowcount

    def claim_due(self, max_attempts: int, now: datetime | None = None) -> list[sqlite3.Row]:
        current = now or _utc_now()
        current_text = _timestamp(current)
        with closing(self._connect()) as connection, connection:
            candidates = list(
                connection.execute(
                    """SELECT entitlement_id FROM entitlement_queue
                       WHERE status = 'pending' AND attempts < ?
                         AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
                       ORDER BY created_at, entitlement_id""",
                    (max_attempts, current_text),
                )
            )
            reserved: list[sqlite3.Row] = []
            for row in candidates:
                cursor = connection.execute(
                    """UPDATE entitlement_queue
                       SET status = 'provisioning', attempts = attempts + 1,
                           last_attempt_at = ?, updated_at = ?
                       WHERE entitlement_id = ? AND status = 'pending' AND attempts < ?""",
                    (current_text, current_text, row["entitlement_id"], max_attempts),
                )
                if cursor.rowcount == 1:
                    reserved.append(
                        connection.execute(
                            "SELECT * FROM entitlement_queue WHERE entitlement_id = ?",
                            (row["entitlement_id"],),
                        ).fetchone()
                    )
            connection.execute(
                """UPDATE entitlement_queue
                   SET status = 'dead', updated_at = ?, last_error = 'max_attempts'
                   WHERE status = 'pending' AND attempts >= ?""",
                (current_text, max_attempts),
            )
            return reserved

    def mark_delivered(self, entitlement_id: str) -> None:
        now = _timestamp()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """UPDATE entitlement_queue
                   SET status = 'delivered', updated_at = ?, next_attempt_at = NULL,
                       last_error = ''
                   WHERE entitlement_id = ? AND status = 'provisioning'""",
                (now, entitlement_id),
            )

    def mark_failed(
        self,
        entitlement_id: str,
        attempts: int,
        max_attempts: int,
        error_code: str,
        now: datetime | None = None,
    ) -> None:
        current = now or _utc_now()
        terminal = attempts >= max_attempts
        delay = min(60 * (2 ** max(0, attempts - 1)), 3600)
        next_time = None if terminal else _timestamp(current + timedelta(seconds=delay))
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """UPDATE entitlement_queue
                   SET status = ?, updated_at = ?, next_attempt_at = ?,
                       last_error = ?
                   WHERE entitlement_id = ? AND status = 'provisioning'""",
                (
                    "dead" if terminal else "pending",
                    _timestamp(current),
                    next_time,
                    error_code[:80],
                    entitlement_id,
                ),
            )

    @staticmethod
    def entitlement_from_row(row: sqlite3.Row) -> Entitlement:
        return Entitlement(
            entitlement_id=row["entitlement_id"],
            commission_id=row["commission_id"],
            customer_id=row["customer_id"],
            customer_ref=row["customer_ref"],
            product_id=row["product_id"],
            product=row["product"],
            plan=row["plan"],
            service=row["service"],
            commission_amount=row["commission_amount"],
            purchase_price=row["purchase_price"],
            commission_type=row["commission_type"],
            commission_occurred_at=row["commission_occurred_at"],
            referral_code=row["referral_code"],
            tier=row["tier"],
        )
