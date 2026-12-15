-- Utility-credit ledger (internal-economy design, adopted 2026-12-16).
-- Additive: one double-entry table only. Credits are non-transferable,
-- not redeemable, carry no price column and no yield; sale is a later
-- gated phase and is not represented here. The ledger ships behind
-- TRADERAIG_UTILITY_CREDITS (default off, no user activation).
CREATE TABLE IF NOT EXISTS utility_credit_entries (
    entry_id VARCHAR(64) PRIMARY KEY,
    transaction_id VARCHAR(64) NOT NULL,
    account_key VARCHAR(160) NOT NULL,
    user_id VARCHAR(64) NOT NULL DEFAULT '',
    direction VARCHAR(8) NOT NULL,
    amount_credits INTEGER NOT NULL,
    reason VARCHAR(64) NOT NULL,
    bucket VARCHAR(16) NOT NULL DEFAULT 'granted',
    lot_id VARCHAR(64) NOT NULL DEFAULT '',
    expires_at FLOAT,
    idempotency_key VARCHAR(128) UNIQUE,
    actor VARCHAR(64) NOT NULL DEFAULT '',
    reference TEXT NOT NULL DEFAULT '',
    allocations_json TEXT NOT NULL DEFAULT '[]',
    created_at FLOAT NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS ix_utility_credit_entries_transaction_id
    ON utility_credit_entries (transaction_id);
CREATE INDEX IF NOT EXISTS ix_utility_credit_entries_account_key
    ON utility_credit_entries (account_key);
CREATE INDEX IF NOT EXISTS ix_utility_credit_entries_user_id
    ON utility_credit_entries (user_id);
CREATE INDEX IF NOT EXISTS ix_utility_credit_entries_reason
    ON utility_credit_entries (reason);
