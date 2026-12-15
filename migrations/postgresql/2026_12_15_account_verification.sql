-- Declared MT5 identity-verification state (MT5 entry unification step 2).
-- Additive: existing rows keep '{}' (legacy/unknown), never retroactively
-- verified or blocked. New registrations write verified/stored_unverified.
ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS verification_json TEXT NOT NULL DEFAULT '{}';
