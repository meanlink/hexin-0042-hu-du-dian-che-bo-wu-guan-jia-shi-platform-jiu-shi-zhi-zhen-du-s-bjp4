-- Blind-card lifecycle for the re-issue / supplementary-measurement rules.
--
-- The original schema allowed only one card per fit (blind_cards.analysis_id UNIQUE)
-- and only three card states. The calibrated workflow now needs:
--   * several cards against the SAME usable fit (a failed blind check may reuse the
--     original fit and receive two fresh, never-used speeds);
--   * an 'invalid' state for unsubmitted cards killed by a later successful sweep;
--   * archival timestamps for late observations submitted against such cards.

ALTER TABLE blind_cards DROP CONSTRAINT IF EXISTS blind_cards_analysis_id_key;
ALTER TABLE blind_cards DROP CONSTRAINT IF EXISTS blind_cards_state_check;
ALTER TABLE blind_cards DROP CONSTRAINT IF EXISTS blind_cards_check;

-- Drop any remaining auto-generated check constraints so the state lifecycle is
-- defined exactly once below (keeps the migration safe on either snapshot).
DO $$
DECLARE
    constraint_name text;
BEGIN
    FOR constraint_name IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'blind_cards'::regclass
          AND contype = 'c'
    LOOP
        EXECUTE format('ALTER TABLE blind_cards DROP CONSTRAINT %I', constraint_name);
    END LOOP;
END $$;

ALTER TABLE blind_cards
    ADD CONSTRAINT blind_cards_state_check
        CHECK (state IN ('issued', 'failed', 'passed', 'invalid')),
    ADD CONSTRAINT blind_cards_decided_check
        CHECK ((state = 'issued') = (decided_at IS NULL)),
    ADD COLUMN IF NOT EXISTS invalidated_at timestamptz,
    ADD COLUMN IF NOT EXISTS archived_at timestamptz;

-- Session/fit-scoped lookups for the open-card retry and the current-fit issuance check.
CREATE INDEX IF NOT EXISTS blind_cards_analysis_state_idx
    ON blind_cards (analysis_id, state);
