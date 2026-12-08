-- 018: retire aquavision.asset_operational_notes (superseded by 017 water_asset_notes).
-- It references shared.assets, whose ids do not match aquavision.water_assets,
-- so notes written there could attach to the wrong asset. No code reads or
-- writes it any more. Kept (not dropped) to preserve its historical rows;
-- drop it once those are confirmed unneeded.
COMMENT ON TABLE aquavision.asset_operational_notes IS
  'DEPRECATED (018): superseded by aquavision.water_asset_notes; not used by the application.';
