CREATE TABLE IF NOT EXISTS referral_email_consents (
    attribution_id VARCHAR(64) PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    provider_id VARCHAR(32) NOT NULL DEFAULT '',
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    consented_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    revoked_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    updated_at DOUBLE PRECISION NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_referral_email_consents_user_id
    ON referral_email_consents (user_id);

CREATE TABLE IF NOT EXISTS referral_email_outbox (
    message_id VARCHAR(64) PRIMARY KEY,
    event_key VARCHAR(160) NOT NULL,
    message_type VARCHAR(32) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    recipient VARCHAR(255) NOT NULL,
    attribution_id VARCHAR(64) NOT NULL DEFAULT '',
    provider_id VARCHAR(32) NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'queued',
    send_after DOUBLE PRECISION NOT NULL,
    payload_json TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    CONSTRAINT uq_referral_email_outbox_event_type
        UNIQUE (event_key, message_type)
);

CREATE INDEX IF NOT EXISTS ix_referral_email_outbox_event_key
    ON referral_email_outbox (event_key);
CREATE INDEX IF NOT EXISTS ix_referral_email_outbox_message_type
    ON referral_email_outbox (message_type);
CREATE INDEX IF NOT EXISTS ix_referral_email_outbox_user_id
    ON referral_email_outbox (user_id);
CREATE INDEX IF NOT EXISTS ix_referral_email_outbox_attribution_id
    ON referral_email_outbox (attribution_id);
CREATE INDEX IF NOT EXISTS ix_referral_email_outbox_status
    ON referral_email_outbox (status);
