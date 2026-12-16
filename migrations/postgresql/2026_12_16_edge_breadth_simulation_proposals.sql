-- Edge-breadth lab wiring (adopted 2026-12-16). Additive: one
-- simulation-proposal register table only. Breadth cells measured
-- by the real lab cycle (M15/H1, net of costs) that meet the
-- pre-registered floor persist as proposals for the live-stream
-- simulation gate -- propose-only. A row promotes nothing, opens
-- no clearance, and changes no risk limit; December-protected
-- symbols never appear here. Ships behind TRADERAIG_EDGE_BREADTH
-- (default off, no activation).
CREATE TABLE IF NOT EXISTS edge_breadth_simulation_proposals (
    proposal_id VARCHAR(64) PRIMARY KEY,
    evidence_key VARCHAR(64) NOT NULL UNIQUE,
    cell_id VARCHAR(255) NOT NULL,
    family VARCHAR(128) NOT NULL DEFAULT '',
    symbol VARCHAR(64) NOT NULL DEFAULT '',
    timeframe VARCHAR(16) NOT NULL DEFAULT '',
    strategy_id VARCHAR(128) NOT NULL DEFAULT '',
    trades INTEGER NOT NULL DEFAULT 0,
    ev_r FLOAT NOT NULL DEFAULT 0.0,
    pf FLOAT NOT NULL DEFAULT 0.0,
    status VARCHAR(32) NOT NULL DEFAULT 'proposed_for_simulation',
    next_gate VARCHAR(64) NOT NULL DEFAULT 'live_stream_simulation',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    created_at FLOAT NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS ix_edge_breadth_sim_proposals_evidence_key
    ON edge_breadth_simulation_proposals (evidence_key);
CREATE INDEX IF NOT EXISTS ix_edge_breadth_sim_proposals_cell_id
    ON edge_breadth_simulation_proposals (cell_id);
CREATE INDEX IF NOT EXISTS ix_edge_breadth_sim_proposals_symbol
    ON edge_breadth_simulation_proposals (symbol);
CREATE INDEX IF NOT EXISTS ix_edge_breadth_sim_proposals_strategy_id
    ON edge_breadth_simulation_proposals (strategy_id);
CREATE INDEX IF NOT EXISTS ix_edge_breadth_sim_proposals_status
    ON edge_breadth_simulation_proposals (status);
