-- 017_water_asset_notes.sql
-- Operator logbook for water assets.
--
-- aquavision.asset_operational_notes references shared.assets, whose ids do
-- NOT line up with aquavision.water_assets (e.g. shared id 4 = Sukkur, water
-- id 4 = Kalabagh; water ids 9-11 have no shared row). Notes written from the
-- Water Operations Console therefore get their own table keyed to the water
-- asset the operator actually selected. Additive only; nothing is dropped.

CREATE TABLE IF NOT EXISTS aquavision.water_asset_notes (
    id                 BIGSERIAL PRIMARY KEY,
    asset_id           BIGINT NOT NULL REFERENCES aquavision.water_assets(id),
    note               TEXT NOT NULL CHECK (char_length(btrim(note)) BETWEEN 1 AND 2000),
    created_by_user_id BIGINT NOT NULL REFERENCES shared.users(id),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_water_asset_notes_asset_time
    ON aquavision.water_asset_notes (asset_id, created_at DESC);

COMMENT ON TABLE aquavision.water_asset_notes IS
    'Operator logbook entries per water asset (Water Operations Console).';
