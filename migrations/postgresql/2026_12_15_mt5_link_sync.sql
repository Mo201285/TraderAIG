-- Cloud -> device MT5 link-sync queue (entry unification step 5).
-- Additive: a new queue table only. The password is never a column
-- here; it lives in the cloud secrets vault until the device
-- confirms, then the cloud copy is erased (design §8/§11).
CREATE TABLE IF NOT EXISTS mt5_link_sync_requests (
    request_id VARCHAR(64) PRIMARY KEY,
    account_id VARCHAR(64) NOT NULL,
    owner_user_id VARCHAR(64) NOT NULL DEFAULT '',
    owner_email VARCHAR(255) NOT NULL DEFAULT '',
    venue_login VARCHAR(64) NOT NULL DEFAULT '',
    venue_server VARCHAR(128) NOT NULL DEFAULT '',
    account_type VARCHAR(32) NOT NULL DEFAULT '',
    program VARCHAR(128) NOT NULL DEFAULT '',
    provider VARCHAR(128) NOT NULL DEFAULT '',
    plan VARCHAR(32) NOT NULL DEFAULT '',
    effective_from VARCHAR(64) NOT NULL DEFAULT '',
    effective_until VARCHAR(64) NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    reason TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    device_account_id VARCHAR(64) NOT NULL DEFAULT '',
    credential_erased BOOLEAN NOT NULL DEFAULT FALSE,
    requested_at FLOAT NOT NULL DEFAULT 0.0,
    resolved_at FLOAT,
    resolved_by VARCHAR(64) NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_mt5_link_sync_requests_account_id
    ON mt5_link_sync_requests (account_id);
CREATE INDEX IF NOT EXISTS ix_mt5_link_sync_requests_status
    ON mt5_link_sync_requests (status);
