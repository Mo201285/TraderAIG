-- Add the descriptive ForTraders product label to existing account rows.
-- Safe to apply more than once; existing accounts receive an empty label.
ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS provider_product_type VARCHAR(64) NOT NULL DEFAULT '';
