-- Evaluator chain runs + recommendations (integration-design step 10,
-- 2026-12-08): one durable row per evaluator-chain run and one per
-- issued recommendation (keyed by alert_id). Every run writes one row,
-- recommendations or not, so the loop can answer "what did the
-- evaluator see, what did it refuse, and why?" -- the question the
-- Dec 7 manual XAUUSD trade (no cleared strategy, no evaluator in
-- the loop, -$1,611) could never answer. The full trade data lives
-- in evaluator_recommendations (entry range, SL/TP, lots, risk,
-- commission, net EV, reason, invalidation, bar window) so the
-- step-8 check, the chart layer, and the outcome job never need a
-- later re-derivation. The outcome (won/lost/expired/indeterminate)
-- is measured from the chart by chart-alerts step (c), not stored
-- here.
--
-- Deploy-time step: apply to live PostgreSQL at deploy. The ORM
-- models (persistence/models.py EvaluatorRunDB /
-- EvaluatorRecommendationDB) are the source of truth; create_all
-- covers SQLite/tests.
CREATE TABLE IF NOT EXISTS evaluator_runs (
    run_id VARCHAR(64) NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    profile_name VARCHAR(128) NOT NULL,
    venue VARCHAR(64) NOT NULL,
    server VARCHAR(128) NOT NULL,
    mode VARCHAR(16) NOT NULL,
    verdict VARCHAR(16) NOT NULL,
    cleared_seen INTEGER NOT NULL DEFAULT 0,
    recommendations_count INTEGER NOT NULL DEFAULT 0,
    evaluated_count INTEGER NOT NULL DEFAULT 0,
    global_refusal VARCHAR(512),
    global_refusal_code VARCHAR(64),
    notes_json TEXT NOT NULL DEFAULT '[]',
    evaluated_json TEXT NOT NULL DEFAULT '[]',
    alert_events_json TEXT NOT NULL DEFAULT '[]',
    generated_at FLOAT NOT NULL DEFAULT 0,
    source VARCHAR(64) NOT NULL DEFAULT 'evaluator_chain',
    PRIMARY KEY (run_id)
);
CREATE INDEX IF NOT EXISTS ix_evaluator_runs_account
    ON evaluator_runs (account_id, generated_at DESC);
CREATE INDEX IF NOT EXISTS ix_evaluator_runs_day
    ON evaluator_runs (generated_at);
CREATE TABLE IF NOT EXISTS evaluator_recommendations (
    alert_id VARCHAR(128) NOT NULL,
    run_id VARCHAR(64) NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    venue VARCHAR(64) NOT NULL,
    server VARCHAR(128) NOT NULL,
    strategy_id VARCHAR(128) NOT NULL,
    symbol VARCHAR(32) NOT NULL,
    direction VARCHAR(16) NOT NULL,
    entry FLOAT NOT NULL,
    entry_range_json TEXT NOT NULL DEFAULT '[]',
    entry_bar_time VARCHAR(64) NOT NULL,
    expires_at VARCHAR(64) NOT NULL,
    stop_loss FLOAT NOT NULL,
    sl_distance FLOAT NOT NULL,
    sl_distance_usd_per_lot FLOAT NOT NULL,
    risk_usd FLOAT NOT NULL,
    risk_pct_equity FLOAT NOT NULL,
    take_profit_1 FLOAT,
    take_profit_2 FLOAT,
    lots FLOAT NOT NULL,
    volume_min FLOAT NOT NULL,
    volume_max FLOAT NOT NULL,
    volume_step FLOAT NOT NULL,
    competition_max_lots FLOAT,
    commission_usd FLOAT NOT NULL,
    net_ev_usd FLOAT NOT NULL,
    reason_json TEXT NOT NULL DEFAULT '{}',
    invalidation VARCHAR(512),
    condition TEXT,
    issued_at VARCHAR(64) NOT NULL,
    bar_window_ref_json TEXT NOT NULL DEFAULT '{}',
    source VARCHAR(64) NOT NULL DEFAULT 'evaluator_chain',
    PRIMARY KEY (alert_id)
);
CREATE INDEX IF NOT EXISTS ix_evaluator_recommendations_run
    ON evaluator_recommendations (run_id, issued_at DESC);
CREATE INDEX IF NOT EXISTS ix_evaluator_recommendations_account
    ON evaluator_recommendations (account_id, issued_at DESC);
