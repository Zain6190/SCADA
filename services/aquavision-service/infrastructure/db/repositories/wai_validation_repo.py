from datetime import date
from typing import Iterable, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session


class WaiValidationRepository:
    def __init__(self, session: Session):
        self._db = session

    def get_wai_thresholds(self) -> dict[str, float]:
        rows = self._db.execute(
            text(
                """
                SELECT threshold_name, value
                FROM aquavision.water_thresholds
                WHERE threshold_name LIKE 'wai_%'
                """
            )
        ).mappings()
        return {row["threshold_name"]: float(row["value"]) for row in rows}

    def latest_week(self) -> Optional[date]:
        return self._db.execute(
            text("SELECT max(week_start_date) FROM aquavision.water_indicators_weekly")
        ).scalar()

    def latest_complete_week(self) -> Optional[date]:
        return self._db.execute(
            text(
                """
                SELECT max(week_start_date)
                FROM aquavision.water_indicators_weekly
                WHERE quality_status = 'VALID' AND is_complete_period IS TRUE
                """
            )
        ).scalar()

    def list_weeks(self, limit: int = 12) -> List[date]:
        return list(
            self._db.execute(
                text(
                    """
                    SELECT DISTINCT week_start_date
                    FROM aquavision.water_indicators_weekly
                    ORDER BY week_start_date DESC
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
            ).scalars()
        )

    def list_rows_for_weeks(self, weeks: Iterable[date]) -> List[dict]:
        weeks = list(weeks)
        if not weeks:
            return []
        stmt = text(
            """
            SELECT i.region_id, r.name AS region_name, i.week_start_date,
                   i.wai_score, i.severity, i.quality_status, i.is_complete_period,
                   i.rainfall_mm_30day, i.rainfall_anomaly, i.et_mm_8day, i.et_anomaly,
                   i.sm_rootzone, i.sm_surface, i.surface_water_area_km2,
                   i.surface_water_change_pct, i.data_source_version,
                   i.wai_model_version, i.data_provider, i.source_observed_at,
                   i.last_validated_at, i.source_snapshot_sha256,
                   i.source_snapshot_mtime
            FROM aquavision.water_indicators_weekly i
            LEFT JOIN shared.regions r ON r.id = i.region_id
            WHERE i.week_start_date IN :weeks
            ORDER BY i.week_start_date, r.name NULLS LAST, i.region_id
            """
        ).bindparams(bindparam("weeks", expanding=True))
        return list(self._db.execute(stmt, {"weeks": weeks}).mappings())

    def list_predictions(self) -> List[dict]:
        return list(
            self._db.execute(
                text(
                    """
                    SELECT p.id, p.region_id, r.name AS region_name,
                           p.target_week_start_date, p.model_version,
                           p.predicted_severity, p.predicted_wai_score, p.confidence,
                           p.lower_bound, p.upper_bound, p.actual_value, p.error,
                           p.validated_at,
                           i.wai_score AS joined_actual,
                           i.severity AS actual_severity,
                           i.quality_status AS actual_quality,
                           i.is_complete_period AS actual_complete,
                           i.week_start_date AS actual_week
                    FROM aquavision.water_predictions_weekly p
                    LEFT JOIN shared.regions r ON r.id = p.region_id
                    LEFT JOIN aquavision.water_indicators_weekly i
                      ON i.region_id = p.region_id
                     AND i.week_start_date = p.target_week_start_date
                    ORDER BY p.target_week_start_date DESC, p.region_id
                    """
                )
            ).mappings()
        )
