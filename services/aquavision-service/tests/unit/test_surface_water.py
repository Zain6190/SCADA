import unittest
from datetime import date

from application.use_cases.get_surface_water import GetSurfaceWaterUseCase


class FakeSurfaceWaterRepository:
    def __init__(
        self,
        coverage=None,
        previous=None,
        rows=None,
        series=None,
        wai=None,
    ):
        self.coverage = coverage or {
            "surface_rows": 0,
            "surface_regions": 0,
            "weeks": 0,
            "first_week": None,
            "last_week": None,
            "province_count": 0,
            "district_count": 0,
            "source_version": None,
            "data_status": None,
        }
        self.previous = previous
        self.rows = rows or []
        self.series = series or []
        self.wai = wai
        self.requested_region_week = None

    def get_coverage(self):
        return self.coverage

    def get_previous_week(self, latest):
        return self.previous

    def get_latest_regions(self, week=None):
        self.requested_region_week = week
        return self.rows

    def get_national_series(self):
        return self.series

    def get_wai_context(self):
        return self.wai


class TestGetSurfaceWaterUseCase(unittest.TestCase):
    def test_national_area_uses_provinces_only(self):
        repo = FakeSurfaceWaterRepository(
            coverage={
                "surface_rows": 3,
                "surface_regions": 3,
                "weeks": 2,
                "first_week": date(2026, 11, 23),
                "last_week": date(2026, 11, 30),
                "province_count": 2,
                "district_count": 1,
                "source_version": "S2-SR-HARMONIZED-2026.8",
                "data_status": "processed",
            },
            previous=date(2026, 11, 23),
            rows=[
                {
                    "region_id": 1,
                    "region_name": "Punjab",
                    "region_type": "province",
                    "water_area_km2": 200.0,
                    "prev_water_area_km2": 250.0,
                },
                {
                    "region_id": 2,
                    "region_name": "Sindh",
                    "region_type": "province",
                    "water_area_km2": 100.0,
                    "prev_water_area_km2": 150.0,
                },
                {
                    "region_id": 3,
                    "region_name": "Lahore",
                    "region_type": "district",
                    "parent_region_id": 1,
                    "parent_region_name": "Punjab",
                    "water_area_km2": 999.0,
                    "prev_water_area_km2": 1000.0,
                },
            ],
            series=[
                {"week_start_date": date(2026, 11, 23), "water_area_km2": 400.0, "avg_cloud_pct": 12.0},
                {"week_start_date": date(2026, 11, 30), "water_area_km2": 300.0, "avg_cloud_pct": 10.0},
            ],
            wai={
                "week_start_date": date(2026, 12, 1),
                "regions": 21,
                "avg_wai": 61.05,
                "critical": 0,
                "severe": 3,
                "stressed": 5,
                "moderate": 7,
                "normal": 6,
                "source_version": "GEE-CHIRPS/ERA5-JRC-2026.8",
                "model_version": "composite-v1.0",
            },
        )

        result = GetSurfaceWaterUseCase(repo).execute()

        self.assertEqual(result.latest_week, date(2026, 11, 30))
        self.assertEqual(result.previous_week, date(2026, 11, 23))
        self.assertEqual(result.surface_water_area_km2, 300.0)
        self.assertAlmostEqual(result.surface_water_change_pct, -25.0)
        self.assertEqual(len(result.provinces), 2)
        self.assertEqual(len(result.districts), 1)
        self.assertEqual(result.coverage.province_count, 2)
        self.assertAlmostEqual(result.series[1].change_pct, -25.0)
        self.assertEqual(result.wai_context.severe, 3)
        self.assertEqual(repo.requested_region_week, date(2026, 11, 30))
        self.assertIsNone(result.partial_week)

    def test_partial_week_is_excluded_from_headline(self):
        repo = FakeSurfaceWaterRepository(
            coverage={
                "surface_rows": 3,
                "surface_regions": 3,
                "weeks": 3,
                "first_week": date(2026, 11, 23),
                "last_week": date(2026, 12, 7),
                "last_complete_week": date(2026, 11, 30),
                "as_of_date": date(2026, 12, 8),
                "province_count": 2,
                "district_count": 1,
                "source_version": "S2-SR-HARMONIZED-2026.8",
                "data_status": "processed",
            },
            previous=date(2026, 11, 23),
            rows=[
                {
                    "region_id": 1,
                    "region_name": "Punjab",
                    "region_type": "province",
                    "water_area_km2": 200.0,
                    "prev_water_area_km2": 250.0,
                },
                {
                    "region_id": 2,
                    "region_name": "Sindh",
                    "region_type": "province",
                    "water_area_km2": 100.0,
                    "prev_water_area_km2": 150.0,
                },
            ],
            series=[
                {"week_start_date": date(2026, 11, 23), "water_area_km2": 400.0, "avg_cloud_pct": 12.0},
                {"week_start_date": date(2026, 11, 30), "water_area_km2": 300.0, "avg_cloud_pct": 10.0},
                {"week_start_date": date(2026, 12, 7), "water_area_km2": 239.0, "avg_cloud_pct": 18.8},
            ],
            wai={"week_start_date": date(2026, 12, 1), "regions": 21, "avg_wai": 61.26},
        )

        result = GetSurfaceWaterUseCase(repo).execute()

        self.assertEqual(result.latest_week, date(2026, 11, 30))
        self.assertEqual(result.latest_observed_week, date(2026, 12, 7))
        self.assertEqual(result.previous_week, date(2026, 11, 23))
        self.assertEqual(result.surface_water_area_km2, 300.0)
        self.assertAlmostEqual(result.surface_water_change_pct, -25.0)
        self.assertTrue(result.coverage.is_partial_week)
        self.assertEqual(result.partial_week.week_start_date, date(2026, 12, 7))
        self.assertEqual(result.partial_week.water_area_km2, 239.0)
        self.assertEqual(result.partial_week.observed_days, 2)
        self.assertAlmostEqual(result.partial_week.change_pct, -20.333333, places=5)
        self.assertEqual(repo.requested_region_week, date(2026, 11, 30))

    def test_empty_data(self):
        result = GetSurfaceWaterUseCase(FakeSurfaceWaterRepository()).execute()

        self.assertIsNone(result.latest_week)
        self.assertIsNone(result.surface_water_area_km2)
        self.assertIsNone(result.surface_water_change_pct)
        self.assertEqual(result.coverage.surface_rows, 0)
        self.assertEqual(result.series, [])
        self.assertEqual(result.wai_context.regions, 0)


if __name__ == "__main__":
    unittest.main()
