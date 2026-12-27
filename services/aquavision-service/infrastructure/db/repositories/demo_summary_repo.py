from sqlalchemy import text
from sqlalchemy.orm import Session


class DemoSummaryRepository:
    def __init__(self, session: Session):
        self._db = session

    def get_summary(self) -> dict:
        row = self._db.execute(
            text(
                """
                SELECT
                    (SELECT count(*)
                     FROM aquavision.water_indicators_weekly) AS weekly_rows,
                    (SELECT count(DISTINCT week_start_date)
                     FROM aquavision.water_indicators_weekly) AS weeks_covered,
                    (SELECT max(week_start_date)
                     FROM aquavision.water_indicators_weekly) AS latest_week,
                    (SELECT count(*)
                     FROM aquavision.water_indicators_weekly
                     WHERE week_start_date = (
                         SELECT max(week_start_date)
                         FROM aquavision.water_indicators_weekly
                     )) AS regions_current,
                    (SELECT count(*)
                     FROM aquavision.water_assets
                     WHERE is_active) AS active_assets,
                    (SELECT count(*)
                     FROM aquavision.model_versions) AS model_versions,
                    (SELECT min(target_week_start_date)
                     FROM aquavision.water_predictions_weekly) AS forecast_period_start,
                    (SELECT max(target_week_start_date)
                     FROM aquavision.water_predictions_weekly) AS forecast_period_end,
                    (SELECT count(*)
                     FROM aquavision.water_asset_forecasts) AS live_forecast_rows,
                    (SELECT count(*)
                     FROM aquavision.validation_reports) AS validation_reports,
                    (SELECT count(*)
                     FROM aquavision.model_versions
                     WHERE status = 'PRODUCTION') AS models_in_production,
                    (SELECT count(*)
                     FROM aquavision.model_versions
                     WHERE status = 'SHADOW') AS models_in_shadow,
                    (SELECT max(approved_at)::date
                     FROM aquavision.model_versions
                     WHERE status = 'PRODUCTION') AS latest_production_signed,
                    (SELECT count(*)
                     FROM aquavision.water_alerts
                     WHERE status NOT IN ('Resolved', 'RESOLVED')) AS alerts_open,
                    (SELECT count(*)
                     FROM aquavision.water_alerts
                     WHERE status = 'Escalated') AS alerts_escalated,
                    (SELECT count(*)
                     FROM aquavision.water_alerts
                     WHERE status = 'New') AS alerts_new,
                    (SELECT count(*)
                     FROM aquavision.water_alerts
                     WHERE status IN ('Resolved', 'RESOLVED')) AS alerts_resolved,
                    (SELECT count(*)
                     FROM aquavision.water_alerts) AS alerts_total,
                    (SELECT count(*)
                     FROM shared.roles) AS roles,
                    (SELECT count(*)
                     FROM aquavision.pipeline_runs
                     WHERE pipeline_type = 'IRSA' AND status = 'SUCCESS') AS irsa_runs_success,
                    (SELECT count(*)
                     FROM aquavision.pipeline_runs
                     WHERE pipeline_type = 'ML' AND status = 'SUCCESS') AS ml_runs_success,
                    (SELECT count(*)
                     FROM aquavision.water_indicators_weekly
                     WHERE surface_water_area_km2 IS NOT NULL) AS surface_water_rows,
                    (SELECT round(avg(i.surface_water_change_pct)::numeric, 2)
                     FROM aquavision.water_indicators_weekly i
                     JOIN shared.regions r ON r.id = i.region_id
                     WHERE r.name = 'Punjab'
                       AND i.week_start_date = (
                           SELECT max(week_start_date)
                           FROM aquavision.water_indicators_weekly
                       )) AS punjab_change_pct,
                    (SELECT round(avg(i.surface_water_change_pct)::numeric, 2)
                     FROM aquavision.water_indicators_weekly i
                     JOIN shared.regions r ON r.id = i.region_id
                     WHERE r.name = 'Sindh'
                       AND i.week_start_date = (
                           SELECT max(week_start_date)
                           FROM aquavision.water_indicators_weekly
                       )) AS sindh_change_pct
                """
            )
        ).mappings().one()
        from ml.forecast_ledger import SCORED, SERIES, verify

        scored = sum(r["status"] == SCORED for s in SERIES for r in verify(self._db, s))
        return {**row, "scored_predictions": scored}
