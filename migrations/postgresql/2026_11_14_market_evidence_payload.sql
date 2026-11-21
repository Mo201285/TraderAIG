ALTER TABLE evidence_items
    ADD COLUMN IF NOT EXISTS market_data_json TEXT NOT NULL DEFAULT '{}';
