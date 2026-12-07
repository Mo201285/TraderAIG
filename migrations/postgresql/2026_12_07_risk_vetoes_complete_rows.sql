-- Complete veto rows (veto-row fix, 2026-12-07): every refusal writes a row
-- naming its strategy, account, symbol, signal, proposed size, reason code,
-- and the guard values at decision time. All columns are nullable: a row
-- written before the fix has no strategy to name, and inventing one would
-- attribute a historical refusal to a strategy it never touched.
ALTER TABLE risk_vetoes
    ADD COLUMN IF NOT EXISTS strategy_id VARCHAR(128),
    ADD COLUMN IF NOT EXISTS strategy_stage VARCHAR(32),
    ADD COLUMN IF NOT EXISTS account_id VARCHAR(64),
    ADD COLUMN IF NOT EXISTS symbol VARCHAR(32),
    ADD COLUMN IF NOT EXISTS thesis_id VARCHAR(64),
    ADD COLUMN IF NOT EXISTS reason_code VARCHAR(64),
    ADD COLUMN IF NOT EXISTS proposed_size FLOAT,
    ADD COLUMN IF NOT EXISTS guard_values_json TEXT DEFAULT '{}';

CREATE INDEX IF NOT EXISTS idx_risk_vetoes_strategy_id ON risk_vetoes (strategy_id);
CREATE INDEX IF NOT EXISTS idx_risk_vetoes_account_id ON risk_vetoes (account_id);
CREATE INDEX IF NOT EXISTS idx_risk_vetoes_symbol ON risk_vetoes (symbol);
CREATE INDEX IF NOT EXISTS idx_risk_vetoes_reason_code ON risk_vetoes (reason_code);
