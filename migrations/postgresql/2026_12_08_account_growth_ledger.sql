-- Per-account growth ledger (integration-design step 4, 2026-12-08):
-- one durable row per (account, UTC day): equity, realised and
-- unrealised P&L, trips, profit factor, drawdown against the equity
-- peak, and progress toward that account's growth target (500% = 6x
-- the declared start equity, milestones +50/+100/+200/+350/+500%).
-- A field the evidence does not establish is NULL, never a guessed
-- zero; the three design fields with no counter yet (independent
-- signals, feed health, evaluator coverage) stay NULL until wired.
--
-- Deploy-time step: apply to live PostgreSQL at deploy. The ORM
-- model (persistence/models.py AccountGrowthLedgerDB) is the source
-- of truth; create_all covers SQLite/tests.
CREATE TABLE IF NOT EXISTS account_growth_ledger (
    account_id VARCHAR(64) NOT NULL,
    day VARCHAR(10) NOT NULL,
    start_equity FLOAT,
    equity_start FLOAT,
    equity_end FLOAT,
    equity_peak FLOAT,
    realised_pnl_day FLOAT,
    unrealised_pnl_day FLOAT,
    trips INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0,
    breakevens INTEGER NOT NULL DEFAULT 0,
    profit_factor FLOAT,
    trailing_dd_pct FLOAT,
    static_dd_pct FLOAT,
    trailing_dd_budget_pct FLOAT NOT NULL DEFAULT 10.0,
    target_ratio FLOAT NOT NULL DEFAULT 6.0,
    target_progress_pct FLOAT,
    milestone_reached VARCHAR(16),
    milestone_next VARCHAR(16),
    independent_signals INTEGER,
    feed_health_pct FLOAT,
    evaluator_coverage_pct FLOAT,
    per_strategy_json TEXT NOT NULL DEFAULT '{}',
    unknown_json TEXT NOT NULL DEFAULT '[]',
    source VARCHAR(64) NOT NULL DEFAULT 'growth_ledger',
    computed_at FLOAT NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, day)
);
CREATE INDEX IF NOT EXISTS ix_account_growth_ledger_day
    ON account_growth_ledger (day);
