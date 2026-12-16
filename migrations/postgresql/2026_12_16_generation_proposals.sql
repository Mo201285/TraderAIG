-- Generation sync with per-execution learning (design phase 4,
-- adopted 2026-12-16). Additive: one proposal-register table only.
-- Scorecard evidence triggers a generation proposal; a row runs no
-- lab cycle, writes no registry entry, promotes nothing, opens no
-- clearance, and changes no risk limit. Ships behind
-- TRADERAIG_GENERATION_SYNC (default off, no activation).
CREATE TABLE IF NOT EXISTS generation_proposals (
    proposal_id VARCHAR(64) PRIMARY KEY,
    evidence_key VARCHAR(64) NOT NULL UNIQUE,
    family_key VARCHAR(255) NOT NULL,
    account_id VARCHAR(64) NOT NULL,
    strategy_id VARCHAR(128) NOT NULL DEFAULT '',
    symbol VARCHAR(64) NOT NULL DEFAULT '',
    triggers_json TEXT NOT NULL DEFAULT '[]',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    status VARCHAR(32) NOT NULL DEFAULT 'proposed',
    compute_cap_variants INTEGER NOT NULL DEFAULT 40,
    created_at FLOAT NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS ix_generation_proposals_evidence_key
    ON generation_proposals (evidence_key);
CREATE INDEX IF NOT EXISTS ix_generation_proposals_family_key
    ON generation_proposals (family_key);
CREATE INDEX IF NOT EXISTS ix_generation_proposals_account_id
    ON generation_proposals (account_id);
CREATE INDEX IF NOT EXISTS ix_generation_proposals_strategy_id
    ON generation_proposals (strategy_id);
CREATE INDEX IF NOT EXISTS ix_generation_proposals_status
    ON generation_proposals (status);
