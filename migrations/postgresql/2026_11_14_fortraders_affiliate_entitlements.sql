-- Minimise stored partner data: retain commission facts needed for audit and
-- the Customer ID -> TraderAIG user mapping, but never store page HTML/cookies.
CREATE TABLE IF NOT EXISTS fortraders_affiliate_entitlements (
    entitlement_id VARCHAR(64) PRIMARY KEY,
    commission_id VARCHAR(64) NOT NULL,
    customer_id VARCHAR(128) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    fortraders_product VARCHAR(255) NOT NULL DEFAULT '',
    commission_type VARCHAR(24) NOT NULL DEFAULT '',
    commission_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    purchase_price DOUBLE PRECISION NOT NULL DEFAULT 0,
    commission_occurred_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    plan VARCHAR(64) NOT NULL DEFAULT '',
    service VARCHAR(64) NOT NULL DEFAULT '',
    payload_hash VARCHAR(64) NOT NULL DEFAULT '',
    charge_id VARCHAR(64) NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    expires_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    error_detail TEXT NOT NULL DEFAULT '',
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL,
    CONSTRAINT uq_ft_affiliate_entitlement_commission UNIQUE (commission_id),
    CONSTRAINT uq_ft_affiliate_customer_product_kind
        UNIQUE (customer_id, product_id, commission_type),
    CONSTRAINT uq_ft_affiliate_user_product_kind
        UNIQUE (user_id, product_id, commission_type)
);

CREATE INDEX IF NOT EXISTS ix_fortraders_affiliate_entitlements_customer_id
    ON fortraders_affiliate_entitlements (customer_id);
CREATE INDEX IF NOT EXISTS ix_fortraders_affiliate_entitlements_user_id
    ON fortraders_affiliate_entitlements (user_id);
CREATE INDEX IF NOT EXISTS ix_fortraders_affiliate_entitlements_product_id
    ON fortraders_affiliate_entitlements (product_id);
CREATE INDEX IF NOT EXISTS ix_fortraders_affiliate_entitlements_status
    ON fortraders_affiliate_entitlements (status);
