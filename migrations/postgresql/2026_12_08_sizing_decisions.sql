-- Sizing decisions (integration-design step 9, 2026-12-08):
-- one durable row per sizing decision -- the recorded size
-- behind every trade the loop sizes, sized or refused, so the
-- ledger (step 4) and the step-8 check can verify a size after
-- the fact. `mode` is "measure" (compute + record, do not apply
-- -- the only mode step 9 uses) or "live". `nominal_cap_exceeded`
-- flags that the risk-sized lots exceed the profile's 6% nominal
-- cap read notionally; the cap is computed and recorded, not
-- enforced as a clamp (the step-9 build note).
--
-- Deploy-time step: apply to live PostgreSQL at deploy. The ORM
-- model (persistence/models.py SizingDecisionDB) is the source
-- of truth; create_all covers SQLite/tests.
CREATE TABLE IF NOT EXISTS sizing_decisions (
    sizing_id VARCHAR(64) NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    day VARCHAR(10) NOT NULL,
    symbol VARCHAR(32) NOT NULL,
    strategy_id VARCHAR(128) NOT NULL,
    mode VARCHAR(16) NOT NULL,
    verdict VARCHAR(8) NOT NULL,
    lots FLOAT NOT NULL DEFAULT 0.0,
    risk_usd FLOAT NOT NULL DEFAULT 0.0,
    risk_multiplier FLOAT,
    trailing_dd_pct FLOAT,
    target_risk_usd FLOAT,
    nominal_cap_lots FLOAT,
    nominal_cap_exceeded BOOLEAN NOT NULL DEFAULT FALSE,
    equity FLOAT,
    equity_peak FLOAT,
    sl_distance_usd_per_lot FLOAT,
    price FLOAT,
    contract_size FLOAT,
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    reasons_json TEXT NOT NULL DEFAULT '[]',
    guard_values_json TEXT NOT NULL DEFAULT '{}',
    unknowns_json TEXT NOT NULL DEFAULT '[]',
    decided_at FLOAT NOT NULL DEFAULT 0,
    source VARCHAR(64) NOT NULL DEFAULT 'position_sizing',
    PRIMARY KEY (sizing_id)
);
CREATE INDEX IF NOT EXISTS ix_sizing_decisions_account
    ON sizing_decisions (account_id, decided_at DESC);
CREATE INDEX IF NOT EXISTS ix_sizing_decisions_day
    ON sizing_decisions (decided_at);
