-- Every flow forecast the dashboard shows, one per asset, horizon and day.
-- Append-only: a forecast that could be edited later proves nothing.
CREATE TABLE IF NOT EXISTS aquavision.forecast_ledger (
    id                BIGSERIAL PRIMARY KEY,
    asset_id          BIGINT NOT NULL REFERENCES aquavision.water_assets(id),
    horizon_days      INTEGER NOT NULL CHECK (horizon_days > 0),
    issued_on         DATE NOT NULL,              -- day in Pakistan
    issued_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    target_date       DATE NOT NULL,
    target_field      TEXT NOT NULL CHECK (target_field IN ('flow', 'outflow')),
    method            TEXT NOT NULL,
    model_version     TEXT NOT NULL,
    predicted_cusecs  DOUBLE PRECISION NOT NULL,
    lower_cusecs      DOUBLE PRECISION,
    upper_cusecs      DOUBLE PRECISION,
    baseline_cusecs   DOUBLE PRECISION NOT NULL,  -- last official reading known when issued
    input_observed_on DATE NOT NULL,
    CHECK (target_date = issued_on + horizon_days),
    UNIQUE (asset_id, horizon_days, issued_on)
);

CREATE OR REPLACE FUNCTION aquavision.forecast_ledger_is_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'forecast_ledger is append-only: % refused', TG_OP;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger
                   WHERE tgname = 'forecast_ledger_no_change'
                     AND tgrelid = 'aquavision.forecast_ledger'::regclass) THEN
        CREATE TRIGGER forecast_ledger_no_change
            BEFORE UPDATE OR DELETE OR TRUNCATE ON aquavision.forecast_ledger
            FOR EACH STATEMENT EXECUTE FUNCTION aquavision.forecast_ledger_is_append_only();
    END IF;
END $$;
