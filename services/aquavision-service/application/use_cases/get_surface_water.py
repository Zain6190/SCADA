from typing import List, Optional

from application.dtos import (
    SurfaceWaterCoverage,
    SurfaceWaterPartialWeek,
    SurfaceWaterPoint,
    SurfaceWaterRegionRow,
    SurfaceWaterResponse,
    SurfaceWaterWaiContext,
)
from infrastructure.db.repositories.surface_water_repo import SurfaceWaterRepository


class GetSurfaceWaterUseCase:
    def __init__(self, repo: SurfaceWaterRepository):
        self._repo = repo

    def execute(self) -> SurfaceWaterResponse:
        coverage = SurfaceWaterCoverage(**self._repo.get_coverage())
        observed = coverage.last_week
        latest = coverage.last_complete_week or observed
        coverage.is_partial_week = bool(
            observed and latest and observed > latest
        )
        previous = self._repo.get_previous_week(latest)

        rows = self._repo.get_latest_regions(latest)
        provinces = [
            SurfaceWaterRegionRow(**row)
            for row in rows
            if row["region_type"] == "province"
        ]
        districts = [
            SurfaceWaterRegionRow(**row)
            for row in rows
            if row["region_type"] == "district"
        ]

        areas = [
            row.water_area_km2 for row in provinces if row.water_area_km2 is not None
        ]
        prev_areas = [
            row.prev_water_area_km2
            for row in provinces
            if row.prev_water_area_km2 is not None
        ]
        area = sum(areas) if areas else None
        prev_area = sum(prev_areas) if prev_areas else None
        change_pct = self._change_pct(area, prev_area)

        series: List[SurfaceWaterPoint] = []
        prior = None
        for point in self._repo.get_national_series():
            point_area = point["water_area_km2"]
            series.append(
                SurfaceWaterPoint(
                    week_start_date=point["week_start_date"],
                    water_area_km2=point_area,
                    change_pct=self._change_pct(point_area, prior),
                    avg_cloud_pct=point["avg_cloud_pct"],
                )
            )
            prior = point_area

        partial_week = None
        if coverage.is_partial_week and observed:
            point = next(
                (p for p in series if p.week_start_date == observed),
                None,
            )
            if point:
                observed_days = 0
                if coverage.as_of_date:
                    observed_days = max(
                        1,
                        min(7, (coverage.as_of_date - observed).days + 1),
                    )
                partial_week = SurfaceWaterPartialWeek(
                    week_start_date=point.week_start_date,
                    water_area_km2=point.water_area_km2,
                    change_pct=point.change_pct,
                    avg_cloud_pct=point.avg_cloud_pct,
                    observed_days=observed_days,
                )

        wai = self._repo.get_wai_context()
        wai_context = SurfaceWaterWaiContext(**wai) if wai else SurfaceWaterWaiContext()

        return SurfaceWaterResponse(
            latest_week=latest,
            latest_observed_week=observed,
            previous_week=previous,
            surface_water_area_km2=area,
            surface_water_change_pct=change_pct,
            partial_week=partial_week,
            coverage=coverage,
            provinces=provinces,
            districts=districts,
            series=series,
            wai_context=wai_context,
        )

    @staticmethod
    def _change_pct(current: Optional[float], previous: Optional[float]) -> Optional[float]:
        if current is None or previous in (None, 0):
            return None
        return (current - previous) / previous * 100
