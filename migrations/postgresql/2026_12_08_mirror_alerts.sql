-- Mirror alert register (chart-alerts design §1/§10; step (b), 2026-12-08):
-- each alert event the evaluator issues gains its own permanent row
-- keyed by alert_id. The record is the recommendation as issued
-- (status open); its evaluation bars live in mirror_alert_windows,
-- never here. The outcome job (step (c)) moves the status from open.
--
-- Deploy-time step: apply to live PostgreSQL at deploy. The ORM model
-- (persistence/models.py MirrorAlertDB) is the source of truth;
-- create_all covers SQLite/tests.
--
-- Retention: NEVER pruned — the register is permanent (design §10.1).
-- A finished alert's record is evidence and stays.
CREATE TABLE IF NOT EXISTS mirror_alerts (
    alert_id VARCHAR(128) PRIMARY KEY,
    venue VARCHAR(32) NOT NULL DEFAULT '',
    symbol VARCHAR(16) NOT NULL DEFAULT '',
    timeframe VARCHAR(8) NOT NULL DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'open',
    account VARCHAR(64) NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    content_hash VARCHAR(64) NOT NULL DEFAULT '',
    collected_at DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    received_at DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    source VARCHAR(32) NOT NULL DEFAULT 'device',
    published_by VARCHAR(64) NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_mirror_alerts_status
    ON mirror_alerts (status, received_at DESC);
CREATE INDEX IF NOT EXISTS ix_mirror_alerts_venue
    ON mirror_alerts (venue, symbol, timeframe);
