-- Shared learning core (integration-design step 5, 2026-12-08):
-- one durable evidence row per (account, strategy, regime, day) and
-- one durable lesson row per lesson id. The core aggregates the
-- step 1-4 stores (veto rows, proof-of-fire counters, growth ledger
-- rows, exit deals, round trips) into per-strategy per-regime live
-- evidence, and records the daily review / weekly verdict lessons
-- in the sprint-ledger shape. Propose-only: the core never promotes
-- or demotes a strategy and never changes a threshold, cap, guard
-- or management rule -- lessons carry status "proposed" until
-- governance records a verdict.
--
-- A field the evidence does not establish is NULL, never a guessed
-- zero; the four design fields with no counter yet (independent
-- signals, feed health, evaluator coverage, R-multiple EV) stay
-- NULL until wired. `regime` "" means no label was supplied that
-- day (the core never invents one); `bar_source` is "cloud" today
-- (verified 2026-12-06) and "venue" after step 6.
--
-- Deploy-time step: apply to live PostgreSQL at deploy. The ORM
-- models (persistence/models.py LearningEvidenceDB /
-- LearningLessonDB) are the source of truth; create_all covers
-- SQLite/tests.
CREATE TABLE IF NOT EXISTS learning_evidence (
    account_id VARCHAR(64) NOT NULL,
    strategy_id VARCHAR(128) NOT NULL,
    regime VARCHAR(64) NOT NULL DEFAULT '',
    day VARCHAR(10) NOT NULL,
    bar_source VARCHAR(16) NOT NULL DEFAULT 'cloud',
    trips INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0,
    breakevens INTEGER NOT NULL DEFAULT 0,
    net_pnl FLOAT NOT NULL DEFAULT 0,
    gross_win FLOAT NOT NULL DEFAULT 0,
    gross_loss FLOAT NOT NULL DEFAULT 0,
    profit_factor FLOAT,
    ev_per_trip_usd FLOAT,
    ev_per_trip_r FLOAT,
    independent_signals INTEGER,
    vetoes_total INTEGER NOT NULL DEFAULT 0,
    vetoes_by_reason_json TEXT NOT NULL DEFAULT '{}',
    tp2_opportunities INTEGER NOT NULL DEFAULT 0,
    tp2_fires INTEGER NOT NULL DEFAULT 0,
    tp2_missed INTEGER NOT NULL DEFAULT 0,
    tp2_fire_rate FLOAT,
    time_stop_opportunities INTEGER NOT NULL DEFAULT 0,
    time_stop_fires INTEGER NOT NULL DEFAULT 0,
    time_stop_missed INTEGER NOT NULL DEFAULT 0,
    time_stop_fire_rate FLOAT,
    breakeven_opportunities INTEGER NOT NULL DEFAULT 0,
    breakeven_fires INTEGER NOT NULL DEFAULT 0,
    breakeven_missed INTEGER NOT NULL DEFAULT 0,
    breakeven_fire_rate FLOAT,
    stop_hits INTEGER NOT NULL DEFAULT 0,
    stop_hits_after_tp2 INTEGER NOT NULL DEFAULT 0,
    stop_hits_after_breakeven INTEGER NOT NULL DEFAULT 0,
    stop_hits_after_time_stop INTEGER NOT NULL DEFAULT 0,
    stop_hits_nothing_fired INTEGER NOT NULL DEFAULT 0,
    stop_hit_rate FLOAT,
    unknown_reason_exits INTEGER NOT NULL DEFAULT 0,
    equity_end FLOAT,
    trailing_dd_pct FLOAT,
    target_progress_pct FLOAT,
    feed_health_pct FLOAT,
    evaluator_coverage_pct FLOAT,
    symbols_json TEXT NOT NULL DEFAULT '[]',
    unknown_json TEXT NOT NULL DEFAULT '[]',
    source VARCHAR(64) NOT NULL DEFAULT 'learning_core',
    computed_at FLOAT NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, strategy_id, regime, day)
);
CREATE INDEX IF NOT EXISTS ix_learning_evidence_day
    ON learning_evidence (day);
CREATE INDEX IF NOT EXISTS ix_learning_evidence_strategy
    ON learning_evidence (strategy_id, day);

CREATE TABLE IF NOT EXISTS learning_lessons (
    lesson_id VARCHAR(64) NOT NULL,
    day VARCHAR(10) NOT NULL,
    account_id VARCHAR(64) NOT NULL DEFAULT '',
    strategy_id VARCHAR(128),
    regime VARCHAR(64),
    statement TEXT NOT NULL DEFAULT '',
    evidence_refs_json TEXT NOT NULL DEFAULT '{}',
    what_changed TEXT,
    pending_decision TEXT,
    owner VARCHAR(64) NOT NULL DEFAULT '',
    review_by VARCHAR(10),
    status VARCHAR(16) NOT NULL DEFAULT 'proposed',
    source VARCHAR(32) NOT NULL DEFAULT 'daily_review',
    decided_by VARCHAR(64),
    decided_at FLOAT,
    recorded_at FLOAT NOT NULL DEFAULT 0,
    PRIMARY KEY (lesson_id)
);
CREATE INDEX IF NOT EXISTS ix_learning_lessons_day
    ON learning_lessons (day);
CREATE INDEX IF NOT EXISTS ix_learning_lessons_status
    ON learning_lessons (status);
CREATE INDEX IF NOT EXISTS ix_learning_lessons_strategy
    ON learning_lessons (strategy_id);
