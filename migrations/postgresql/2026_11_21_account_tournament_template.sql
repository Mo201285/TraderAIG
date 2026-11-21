-- Persist the selected, versioned onboarding template without implying
-- event enrollment, event rules, a baseline, or trading authorization.
ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS tournament_template_id VARCHAR(96) NOT NULL DEFAULT '';
