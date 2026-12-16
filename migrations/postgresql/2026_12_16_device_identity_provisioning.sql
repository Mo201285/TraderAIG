-- Device identity provisioning (design adopted 2026-12-16).
-- Additive: owner register + sync queue + audit only. Identity is
-- defined in the cloud and provisioned on the device by an
-- explicit step before linking; governance stays on the device.
-- No credential, live-consent or clearance column exists here by
-- design. Ships behind TRADERAIG_DEVICE_IDENTITY_PROVISIONING
-- (default off, no activation, no invitation).
CREATE TABLE IF NOT EXISTS device_owners (
    owner_id VARCHAR(64) PRIMARY KEY,
    cloud_identity_id VARCHAR(128) NOT NULL UNIQUE,
    alias VARCHAR(128) NOT NULL DEFAULT '',
    plan VARCHAR(32) NOT NULL DEFAULT '',
    plan_status VARCHAR(32) NOT NULL DEFAULT '',
    risk_template_json TEXT NOT NULL DEFAULT '{}',
    account_cap INTEGER,
    state VARCHAR(32) NOT NULL DEFAULT 'provisioned',
    generation INTEGER NOT NULL DEFAULT 1,
    consent_ref VARCHAR(128) NOT NULL DEFAULT '',
    invite_ref VARCHAR(128) NOT NULL DEFAULT '',
    last_sync_ref VARCHAR(128) NOT NULL DEFAULT '',
    last_sync_at FLOAT NOT NULL DEFAULT 0.0,
    created_at FLOAT NOT NULL DEFAULT 0.0,
    updated_at FLOAT NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS ix_device_owners_cloud_identity_id
    ON device_owners (cloud_identity_id);
CREATE INDEX IF NOT EXISTS ix_device_owners_state
    ON device_owners (state);
CREATE TABLE IF NOT EXISTS device_identity_sync_requests (
    request_id VARCHAR(128) PRIMARY KEY,
    kind VARCHAR(32) NOT NULL,
    cloud_identity_id VARCHAR(128) NOT NULL,
    alias VARCHAR(128) NOT NULL DEFAULT '',
    plan VARCHAR(32) NOT NULL DEFAULT '',
    plan_status VARCHAR(32) NOT NULL DEFAULT '',
    account_cap INTEGER,
    consent_given BOOLEAN NOT NULL DEFAULT FALSE,
    consent_ref VARCHAR(128) NOT NULL DEFAULT '',
    identity_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    invite_ref VARCHAR(128) NOT NULL DEFAULT '',
    accounts_detached BOOLEAN NOT NULL DEFAULT FALSE,
    reason TEXT NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    outcome_code VARCHAR(64) NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    requested_at FLOAT NOT NULL DEFAULT 0.0,
    resolved_at FLOAT
);
CREATE INDEX IF NOT EXISTS ix_device_identity_sync_kind
    ON device_identity_sync_requests (kind);
CREATE INDEX IF NOT EXISTS ix_device_identity_sync_identity
    ON device_identity_sync_requests (cloud_identity_id);
CREATE INDEX IF NOT EXISTS ix_device_identity_sync_status
    ON device_identity_sync_requests (status);
CREATE TABLE IF NOT EXISTS device_identity_audit (
    audit_id VARCHAR(64) PRIMARY KEY,
    cloud_identity_id VARCHAR(128) NOT NULL,
    owner_id VARCHAR(64) NOT NULL DEFAULT '',
    event VARCHAR(48) NOT NULL,
    outcome_code VARCHAR(64) NOT NULL DEFAULT '',
    request_ref VARCHAR(128) NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at FLOAT NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS ix_device_identity_audit_identity
    ON device_identity_audit (cloud_identity_id);
CREATE INDEX IF NOT EXISTS ix_device_identity_audit_owner
    ON device_identity_audit (owner_id);
CREATE INDEX IF NOT EXISTS ix_device_identity_audit_event
    ON device_identity_audit (event);
CREATE INDEX IF NOT EXISTS ix_device_identity_audit_request
    ON device_identity_audit (request_ref);
