-- Management proof-of-fire events (integration-design step 3, 2026-12-08):
-- every management path counts its fires, reviewed daily. One row per
-- (position, action, kind): an opportunity is the manager first seeing
-- the condition hold, a fire is the action executing (or observed done
-- after a restart), an observation is a measurement note (a position
-- with no time-stop configured -- the Dec-5 shape).
--
-- Stop-loss hits are NOT recorded here: they are derived at read time
-- from the deals table's own close reason (below), so no second write
-- path can disagree with the venue about why a deal closed.
CREATE TABLE IF NOT EXISTS management_proof_events (
    event_id VARCHAR(64) PRIMARY KEY,
    account_id VARCHAR(64) NOT NULL DEFAULT '',
    symbol VARCHAR(32) NOT NULL DEFAULT '',
    strategy_id VARCHAR(128),
    position_id VARCHAR(64) NOT NULL,
    action VARCHAR(32) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    recorded_at FLOAT NOT NULL DEFAULT 0,
    detail_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_management_proof_events_account
    ON management_proof_events (account_id);
CREATE INDEX IF NOT EXISTS idx_management_proof_events_position
    ON management_proof_events (position_id);
CREATE INDEX IF NOT EXISTS idx_management_proof_events_action
    ON management_proof_events (action);
CREATE INDEX IF NOT EXISTS idx_management_proof_events_recorded
    ON management_proof_events (recorded_at);

-- Venue close reason on deals (step 3, stop-loss-hit counter): the MT5
-- deal's own reason code -- sl (2), so (4), tp (3), expert (0),
-- manual (1), rollover (5), vmargins (6), split (7). Nullable: deals
-- ingested before this change have no reason recorded, and inventing
-- one would misclassify a historical close. The reader reports those
-- exits as "unknown reason", never as a hit or a non-hit.
ALTER TABLE deals ADD COLUMN IF NOT EXISTS close_reason VARCHAR(16);
CREATE INDEX IF NOT EXISTS idx_deals_close_reason ON deals (close_reason);
