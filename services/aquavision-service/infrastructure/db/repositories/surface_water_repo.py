from datetime import date
from typing import Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session


class SurfaceWaterRepository:
    def __init__(self, session: Session):
        self._db = session

    def get_coverage(self) -> Dict:
        row = self._db.execute(
            text(
                """
                WITH latest AS (
                    SELECT max(week_start_date) AS week
                    FROM aquavision.surface_water_weekly
                ),
                latest_complete AS (
                    SELECT max(week_start_date) AS week
                    FROM aquavision.surface_water_weekly
                    WHERE week_start_date <= CURRENT_DATE - 7
                ),
                latest_row AS (
                    SELECT source_version, data_status
                    FROM aquavision.surface_water_weekly
                    WHERE week_start_date = (SELECT week FROM latest)
                    LIMIT 1
                )
                SELECT
                    (SELECT count(*)
                     FROM aquavision.surface_water_weekly) AS surface_rows,
                    (SELECT count(DISTINCT region_id)
                     FROM aquavision.surface_water_weekly) AS surface_regions,
                    (SELECT count(DISTINCT week_start_date)
                     FROM aquavision.surface_water_weekly) AS weeks,
                    (SELECT min(week_start_date)
                     FROM aquavision.surface_water_weekly) AS first_week,
                    (SELECT week FROM latest) AS last_week,
                    (SELECT week FROM latest_complete) AS last_complete_week,
                    CURRENT_DATE AS as_of_date,
                    (SELECT count(*)
                     FROM aquavision.surface_water_weekly s
                     JOIN shared.regions r ON r.id = s.region_id
                     WHERE s.week_start_date = (SELECT week FROM latest)
                       AND r.type = 'province') AS province_count,
                    (SELECT count(*)
                     FROM aquavision.surface_water_weekly s
                     JOIN shared.regions r ON r.id = s.region_id
                     WHERE s.week_start_date = (SELECT week FROM latest)
                       AND r.type = 'district') AS district_count,
                    (SELECT source_version FROM latest_row) AS source_version,
                    (SELECT data_status FROM latest_row) AS data_status
                """
            )
        ).mappings().one()
        return dict(row)

    def get_previous_week(self, latest: Optional[date]) -> Optional[date]:
        if latest is None:
            return None
        return self._db.execute(
            text(
                """
                SELECT max(week_start_date)
                FROM aquavision.surface_water_weekly
                WHERE week_start_date < :latest
                """
            ),
            {"latest": latest},
        ).scalar()

    def get_latest_regions(self, week: Optional[date] = None) -> List[Dict]:
        rows = self._db.execute(
            text(
                """
                WITH latest AS (
                    SELECT max(week_start_date) AS week
                    FROM aquavision.surface_water_weekly
                ),
                latest_wai AS (
                    SELECT max(week_start_date) AS week
                    FROM aquavision.water_indicators_weekly
                )
                SELECT
                    s.region_id,
                    r.name AS region_name,
                    r.type AS region_type,
                    r.parent_region_id,
                    p.name AS parent_region_name,
                    s.water_area_km2,
                    s.prev_water_area_km2,
                    s.change_pct,
                    s.ndwi_mean,
                    s.mndwi_mean,
                    s.cloud_pct,
                    wi.wai_score,
                    wi.severity,
                    wi.week_start_date AS wai_week
                FROM aquavision.surface_water_weekly s
                JOIN shared.regions r ON r.id = s.region_id
                LEFT JOIN shared.regions p ON p.id = r.parent_region_id
                LEFT JOIN aquavision.water_indicators_weekly wi
                    ON wi.region_id = s.region_id
                   AND wi.week_start_date = (SELECT week FROM latest_wai)
                WHERE s.week_start_date = COALESCE(:week, (SELECT week FROM latest))
                ORDER BY r.type, s.water_area_km2 DESC NULLS LAST, r.name
                """
            ),
            {"week": week},
        ).mappings().all()
        return [dict(row) for row in rows]

    def get_national_series(self) -> List[Dict]:
        rows = self._db.execute(
            text(
                """
                SELECT
                    s.week_start_date,
                    sum(s.water_area_km2) AS water_area_km2,
                    avg(s.cloud_pct) AS avg_cloud_pct
                FROM aquavision.surface_water_weekly s
                JOIN shared.regions r ON r.id = s.region_id
                WHERE r.type = 'province'
                GROUP BY s.week_start_date
                ORDER BY s.week_start_date
                """
            )
        ).mappings().all()
        return [dict(row) for row in rows]

    def get_wai_context(self) -> Optional[Dict]:
        row = self._db.execute(
            text(
                """
                WITH latest AS (
                    SELECT max(week_start_date) AS week
                    FROM aquavision.water_indicators_weekly
                )
                SELECT
                    week_start_date,
                    count(*) AS regions,
                    avg(wai_score) AS avg_wai,
                    count(*) FILTER (WHERE severity = 'Critical') AS critical,
                    count(*) FILTER (WHERE severity = 'Severe') AS severe,
                    count(*) FILTER (WHERE severity = 'Stressed') AS stressed,
                    count(*) FILTER (WHERE severity = 'Moderate') AS moderate,
                    count(*) FILTER (WHERE severity = 'Normal') AS normal,
                    max(data_source_version) AS source_version,
                    max(wai_model_version) AS model_version
                FROM aquavision.water_indicators_weekly
                WHERE week_start_date = (SELECT week FROM latest)
                GROUP BY week_start_date
                """
            )
        ).mappings().first()
        return dict(row) if row else None
