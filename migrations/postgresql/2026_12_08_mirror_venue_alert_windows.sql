-- Mirror venue-candles extension + alert bar windows
-- (chart-alerts design §2; step (a), 2026-12-08):
-- the venue-candles stream key grows from (symbol, timeframe) to
-- (venue, symbol, timeframe), and each alert's evaluation bar window
-- gains its own permanent store keyed by alert_id.
--
-- The mirror tables were created by SQLAlchemy create_all (no earlier
-- migration mentions them); create_all creates missing tables but
-- never adds a column, so the venue column needs this ALTER. The new
-- table would also be created by create_all; it is written here so
-- the deploy carries the whole step in one place.
--
-- Deploy-time step: apply to live PostgreSQL at deploy. The ORM
-- models (persistence/models.py MirrorVenueCandlesDB /
-- MirrorAlertWindowDB) are the source of truth; create_all covers
-- SQLite/tests.
--
-- Retention differs by design: venue-candles rows are pruned to the
-- newest 288 per (venue, symbol, timeframe) by the repository; alert
-- windows are NEVER pruned — a finished alert's window is evidence
-- and stays (register retention, design §10.1).
ALTER TABLE mirror_venue_candles
    ADD COLUMN IF NOT EXISTS venue VARCHAR(32) NOT NULL DEFAULT 'mt5';

CREATE TABLE IF NOT EXISTS mirror_alert_windows (
    alert_id VARCHAR(128) PRIMARY KEY,
    venue VARCHAR(32) NOT NULL DEFAULT '',
    symbol VARCHAR(16) NOT NULL DEFAULT '',
    timeframe VARCHAR(8) NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    window_start DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    window_end DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    content_hash VARCHAR(64) NOT NULL DEFAULT '',
    collected_at DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    received_at DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    source VARCHAR(32) NOT NULL DEFAULT 'device',
    published_by VARCHAR(64) NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_mirror_alert_windows_symbol
    ON mirror_alert_windows (symbol, timeframe);
CREATE INDEX IF NOT EXISTS ix_mirror_alert_windows_venue
    ON mirror_alert_windows (venue, symbol, timeframe);
