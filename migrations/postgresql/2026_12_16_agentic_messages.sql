-- Agentic AI shadow phase (design adopted 2026-12-16).
-- Additive: one shadow audit-register table only. Six teams with
-- written bounded authority record documented messages/tasks here;
-- nothing trades, governs, grants consent, opens a clearance,
-- promotes, publishes, or promises a return. Ships behind
-- TRADERAIG_AGENTIC_TEAM (default off, no activation).
CREATE TABLE IF NOT EXISTS agentic_messages (
    message_id VARCHAR(64) PRIMARY KEY,
    message_ref VARCHAR(255) NOT NULL DEFAULT '',
    team_id VARCHAR(32) NOT NULL,
    kind VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'proposed',
    goal VARCHAR(255) NOT NULL DEFAULT '',
    account_id VARCHAR(64) NOT NULL DEFAULT '',
    evidence_ref VARCHAR(255) NOT NULL,
    requested_action VARCHAR(64) NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    mode VARCHAR(32) NOT NULL DEFAULT 'shadow',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at FLOAT NOT NULL DEFAULT 0.0,
    CONSTRAINT uq_agentic_message_team_ref
        UNIQUE (team_id, message_ref)
);
CREATE INDEX IF NOT EXISTS ix_agentic_messages_team_id
    ON agentic_messages (team_id);
CREATE INDEX IF NOT EXISTS ix_agentic_messages_kind
    ON agentic_messages (kind);
CREATE INDEX IF NOT EXISTS ix_agentic_messages_status
    ON agentic_messages (status);
CREATE INDEX IF NOT EXISTS ix_agentic_messages_account_id
    ON agentic_messages (account_id);
