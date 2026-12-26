"""The weekly retrain must learn from real data since 2022, never Soft OT."""
from datetime import date, datetime
from types import SimpleNamespace

import numpy as np

import infrastructure.db.engine as db_engine
from ml.features.feature_engineering import FloodFeatureBuilder
from scripts import retrain_all_models as retrain


def _row(parameter, value, source, origin, day=1):
    return SimpleNamespace(
        observed_at=date(2026, 8, day), parameter=parameter, value=value,
        source=source, data_origin=origin,
    )


class _Session:
    def __init__(self, rows=()):
        self.rows, self.calls = list(rows), []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params))
        return self

    def fetchall(self):
        return self.rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


def _observations(rows, real_only=True):
    builder = FloodFeatureBuilder(_Session(rows))
    return builder._get_observations(
        7, datetime(2022, 1, 1), datetime(2026, 12, 26),
        real_only=real_only, source_priority=True,
    )


def test_soft_ot_discharge_does_not_ride_in_with_irsa_flow():
    # IRSA outflow sorts last, so the old per-day check kept the whole day.
    obs = _observations([
        _row("discharge", 99999, "SOFT_OT", "OFFICIAL_REPLAY"),
        _row("inflow", 20160, "IRSA", "REAL"),
        _row("outflow", 2500, "IRSA", "REAL"),
    ])
    assert len(obs) == 1
    assert obs[0]["discharge"] is None
    assert (obs[0]["inflow"], obs[0]["outflow"]) == (20160.0, 2500.0)


def test_synthetic_values_only_when_real_only_is_off():
    rows = [
        _row("discharge", 5000, "GLOFAS", "REANALYSIS"),
        _row("inflow", 1, "SYNTHETIC_HISTORICAL", "SYNTHETIC"),
        _row("inflow", 2, "SYNTHETIC_HISTORICAL", "SYNTHETIC", day=2),
    ]
    obs = _observations(rows)
    assert len(obs) == 1
    assert obs[0]["discharge"] == 5000.0 and obs[0]["inflow"] is None
    assert len(_observations(rows, real_only=False)) == 2


def test_weekly_retrain_uses_real_data_since_2022(monkeypatch):
    seen = []

    def fake_table(self, **kw):
        seen.append(kw)
        return np.array([]), np.array([]), [], np.array([])

    monkeypatch.setattr(db_engine, "SessionLocal", lambda: _Session())
    monkeypatch.setattr(FloodFeatureBuilder, "build_training_table", fake_table)
    retrain.train_flood_predictor(1, "Tarbela Reservoir")
    retrain.train_highflow_predictor(1, "Tarbela Reservoir")
    assert len(seen) == 7
    assert all(kw["real_only"] is True for kw in seen)
    assert {kw["start_date"] for kw in seen} == {datetime(2022, 1, 1)}


def test_classifier_query_excludes_soft_ot_and_synthetic(monkeypatch):
    session = _Session()
    monkeypatch.setattr(db_engine, "SessionLocal", lambda: session)
    retrain.train_flood_classifier(7, "Sukkur Barrage")
    sql = session.calls[0][0]
    assert "<> 'SOFT_OT'" in sql
    assert "IN ('REAL', 'REANALYSIS')" in sql
