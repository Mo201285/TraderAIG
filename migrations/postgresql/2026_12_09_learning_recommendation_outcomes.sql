-- Chart-alerts step (e), 2026-12-09: `recommendation_outcome` evidence
-- in the shared learning core (design §7/§8e).
--
-- One durable row per (account, strategy, day): settled chart-alert
-- outcomes, chart-measured in R, aggregated per strategy per day --
-- alerts settled, entered, won / lost / expired / indeterminate,
-- realised R, win rate, EV in R. This is recommendation evidence,
-- not money: it never enters the growth ledger (step 4) or the
-- proof-of-fire counters (step 3), and it never promotes, demotes,
-- revokes or clears a strategy -- the weekly verdict reads it and
-- governance alone decides. Alerts carry no regime label, so there
-- is no regime column and no regime in the key; `unknown_json`
-- always carries "regime", "independent_signals" and
-- "sample_adequate" (alerts are not certified as independent
-- signals, and adequacy is never claimed from an alert count -- same
-- rule as the core's trip counts). The day is the UTC day of the
-- outcome's `decided_at`: the day the outcome was measured, like
-- round trips counted by `closed_at`.
--
-- Deploy-time step: apply to live PostgreSQL at deploy. The ORM
-- model (persistence/models.py LearningRecommendationOutcomeDB) is
-- the source of truth; create_all covers SQLite/tests.
CREATE TABLE IF NOT EXISTS learning_recommendation_outcomes (
    account_id VARCHAR(64) NOT NULL,
    strategy_id VARCHAR(128) NOT NULL,
    day VARCHAR(10) NOT NULL,
    venue VARCHAR(32) NOT NULL DEFAULT '',
    alerts_settled INTEGER NOT NULL DEFAULT 0,
    alerts_entered INTEGER NOT NULL DEFAULT 0,
    won INTEGER NOT NULL DEFAULT 0,
    lost INTEGER NOT NULL DEFAULT 0,
    expired_open INTEGER NOT NULL DEFAULT 0,
    expired_untouched INTEGER NOT NULL DEFAULT 0,
    indeterminate INTEGER NOT NULL DEFAULT 0,
    realised_r FLOAT NOT NULL DEFAULT 0,
    unrealised_r FLOAT NOT NULL DEFAULT 0,
    total_r FLOAT NOT NULL DEFAULT 0,
    gross_win_r FLOAT NOT NULL DEFAULT 0,
    gross_loss_r FLOAT NOT NULL DEFAULT 0,
    profit_factor_r FLOAT,
    win_rate FLOAT,
    ev_per_entered_r FLOAT,
    entry_rate FLOAT,
    symbols_json TEXT NOT NULL DEFAULT '[]',
    alert_ids_json TEXT NOT NULL DEFAULT '[]',
    unknown_json TEXT NOT NULL DEFAULT '[]',
    source VARCHAR(64) NOT NULL DEFAULT 'recommendation_outcome',
    computed_at FLOAT NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, strategy_id, day)
);
CREATE INDEX IF NOT EXISTS ix_learning_recommendation_outcomes_day
    ON learning_recommendation_outcomes (day);
CREATE INDEX IF NOT EXISTS ix_learning_recommendation_outcomes_strategy
    ON learning_recommendation_outcomes (strategy_id, day);
