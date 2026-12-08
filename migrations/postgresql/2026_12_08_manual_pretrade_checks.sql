-- Manual pre-trade check records (integration-design step 8, 2026-12-08):
-- one durable row per check run -- the recorded step before a manual
-- entry. Every run writes one row, pass or fail, so the loop can
-- answer "was the check done? when? with what verdict?" -- the
-- question the Dec 7 manual XAUUSD trade (3 lots, no SL, uncleared
-- symbol, -$1,611) could never answer. The recommendation itself is
-- snapshotted in recommendation_json; the numbers the verdict was
-- made on live in guard_values_json.
--
-- Deploy-time step: apply to live PostgreSQL at deploy. The ORM
-- model (persistence/models.py ManualPretradeCheckDB) is the source
-- of truth; create_all covers SQLite/tests.
CREATE TABLE IF NOT EXISTS manual_pretrade_checks (
    check_id VARCHAR(64) NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    profile_name VARCHAR(128) NOT NULL,
    venue VARCHAR(64) NOT NULL,
    server VARCHAR(128) NOT NULL,
    symbol VARCHAR(32) NOT NULL,
    strategy_id VARCHAR(128) NOT NULL,
    direction VARCHAR(16) NOT NULL,
    recommendation_key VARCHAR(128),
    verdict VARCHAR(8) NOT NULL,
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    reasons_json TEXT NOT NULL DEFAULT '[]',
    guard_values_json TEXT NOT NULL DEFAULT '{}',
    unknowns_json TEXT NOT NULL DEFAULT '[]',
    recommendation_json TEXT NOT NULL DEFAULT '{}',
    checked_at FLOAT NOT NULL DEFAULT 0,
    source VARCHAR(64) NOT NULL DEFAULT 'manual_pretrade_check',
    PRIMARY KEY (check_id)
);
CREATE INDEX IF NOT EXISTS ix_manual_pretrade_checks_account
    ON manual_pretrade_checks (account_id, checked_at DESC);
CREATE INDEX IF NOT EXISTS ix_manual_pretrade_checks_day
    ON manual_pretrade_checks (checked_at);
