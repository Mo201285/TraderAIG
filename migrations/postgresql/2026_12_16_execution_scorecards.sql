-- Per-execution learning phase 1 (design adopted 2026-12-16).
-- Additive: one evaluation-register table only. Scorecards read the
-- truth chain and write here, never the strategy registry; alerts
-- are visibility only and nothing here changes parameters, stages,
-- clearances, or risk limits. Ships behind
-- TRADERAIG_PER_EXECUTION_LEARNING (default off, no activation).
CREATE TABLE IF NOT EXISTS execution_scorecards (
    scorecard_id VARCHAR(64) PRIMARY KEY,
    account_id VARCHAR(64) NOT NULL,
    trade_ref VARCHAR(255) NOT NULL,
    strategy_id VARCHAR(128) NOT NULL DEFAULT '',
    symbol VARCHAR(64) NOT NULL DEFAULT '',
    mode VARCHAR(32) NOT NULL DEFAULT 'monitor_only',
    stages_json TEXT NOT NULL DEFAULT '{}',
    alerts_json TEXT NOT NULL DEFAULT '[]',
    deviations_json TEXT NOT NULL DEFAULT '[]',
    unmeasurable_json TEXT NOT NULL DEFAULT '[]',
    created_at FLOAT NOT NULL DEFAULT 0.0,
    CONSTRAINT uq_execution_scorecard_account_trade
        UNIQUE (account_id, trade_ref)
);
CREATE INDEX IF NOT EXISTS ix_execution_scorecards_account_id
    ON execution_scorecards (account_id);
CREATE INDEX IF NOT EXISTS ix_execution_scorecards_trade_ref
    ON execution_scorecards (trade_ref);
CREATE INDEX IF NOT EXISTS ix_execution_scorecards_strategy_id
    ON execution_scorecards (strategy_id);
