ALTER TABLE research_queue_items
    ADD COLUMN IF NOT EXISTS origin_ref VARCHAR(256);

CREATE UNIQUE INDEX IF NOT EXISTS uq_research_queue_origin_ref
    ON research_queue_items (origin_ref);
