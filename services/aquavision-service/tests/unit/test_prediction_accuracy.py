# tests/unit/test_prediction_accuracy.py
"""Unit tests for P1 real accuracy pipeline (live scores → prediction_v2)."""
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock

from ml.models.prediction_v2 import ACCURACY_MIN_SAMPLES, AquaVisionPredictionModel
from scripts.compute_accuracy import _horizon_days


class TestHorizonDays(unittest.TestCase):
    def test_seven_day_gap(self):
        gen = datetime(2026, 1, 1, tzinfo=timezone.utc)
        tgt = datetime(2026, 1, 8, tzinfo=timezone.utc)
        self.assertEqual(_horizon_days(gen, tgt), 7)

    def test_rounds_partial_days(self):
        gen = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        tgt = datetime(2026, 1, 4, 6, 0, tzinfo=timezone.utc)  # 2.75 days
        self.assertEqual(_horizon_days(gen, tgt), 3)

    def test_minimum_one_day(self):
        gen = datetime(2026, 1, 1, tzinfo=timezone.utc)
        tgt = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
        self.assertEqual(_horizon_days(gen, tgt), 1)


def _live(**by_horizon):
    return {int(k[1:]): {"scored": n, "mape_pct": m} for k, (n, m) in by_horizon.items()}


class TestGetAccuracyByLead(unittest.TestCase):
    def test_validated_and_insufficient_samples(self):
        model = AquaVisionPredictionModel(session=None)
        out = model._get_accuracy_by_lead(
            _live(h3=(10, 12.0), h7=(ACCURACY_MIN_SAMPLES - 1, 5.0), h14=(20, 80.0)))

        self.assertAlmostEqual(out[3], 0.88)
        self.assertIsNone(out[7])
        self.assertAlmostEqual(out[14], 0.20)

    def test_mape_over_100_clamped_to_zero(self):
        model = AquaVisionPredictionModel(session=None)
        self.assertEqual(model._get_accuracy_by_lead(_live(h7=(10, 150.0)))[7], 0.0)

    def test_no_session_returns_empty(self):
        self.assertEqual(AquaVisionPredictionModel(session=None)._get_live_scores(1), {})

    def test_db_error_returns_empty(self):
        session = MagicMock()
        session.execute.side_effect = RuntimeError("table missing")
        self.assertEqual(AquaVisionPredictionModel(session=session)._get_live_scores(1), {})


class TestComputeAccuracySql(unittest.TestCase):
    def test_scorer_targets_asset_forecasts_not_weekly(self):
        import inspect
        from scripts import compute_accuracy

        src = inspect.getsource(compute_accuracy.compute_accuracy)
        self.assertIn("water_asset_forecasts", src)
        self.assertNotIn("water_predictions_weekly", src)
        self.assertIn("data_origin = 'REAL'", inspect.getsource(compute_accuracy._flood_outcome))


if __name__ == "__main__":
    unittest.main()
