"""WP1 target-aware prediction fixes.

Covers: v1 field routing (outflow/null bug), canonical 'auto' resolution in
the training builder, leakage-free classifier labels, and unit-matched
FORECAST_DANGER alerts with notification dispatch.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from ml.features import feature_engineering as fe
from ml.features.feature_engineering import FloodFeatureBuilder


def _obs(days: int) -> list[dict]:
    return [
        {
            "date": datetime(2026, 8, 1).replace(day=(i % 28) + 1),
            "level": 1000.0 + i,
            "inflow": 500.0 + i,
            "outflow": 480.0 + i,
            "discharge": 900.0 + i,
            "data_origin": "REAL",
            "source": "IRSA",
        }
        for i in range(days)
    ]


@pytest.fixture
def pure_builder(monkeypatch):
    monkeypatch.setattr(FloodFeatureBuilder, "_get_threshold", lambda self, aid: None)
    monkeypatch.setattr(FloodFeatureBuilder, "_get_ffd_status", lambda self, aid, d: None)
    monkeypatch.setattr(
        FloodFeatureBuilder, "_get_weather_forecast", lambda self, aid, dt: None
    )
    monkeypatch.setattr(FloodFeatureBuilder, "_get_gee_row", lambda self, aid, dt: None)
    monkeypatch.setattr(
        FloodFeatureBuilder, "prefetch_asset_features", lambda self, *a, **k: None
    )
    return FloodFeatureBuilder(session=None)


# ─── build_training_table: 'auto' resolves via ml.targets ───────────────────

def test_build_training_table_auto_uses_explicit_outflow_target(pure_builder, monkeypatch):
    monkeypatch.setattr(
        FloodFeatureBuilder, "_get_observations",
        lambda self, asset_id, start, end, real_only=False, source_priority=False: _obs(40),
    )
    seen = []
    original = FloodFeatureBuilder._get_target_value

    def spy(self, obs, target_field="auto"):
        seen.append(target_field)
        return original(self, obs, target_field)

    monkeypatch.setattr(FloodFeatureBuilder, "_get_target_value", spy)

    X, y, names, weights = pure_builder.build_training_table(
        asset_id=1,  # Tarbela — EXPLICIT_TARGETS[1] == "outflow"
        start_date=datetime(2026, 1, 1),
        end_date=datetime(2026, 8, 1),
        forecast_horizon=7,
        target_field="auto",
    )

    assert len(X) > 0
    assert seen and all(t == "outflow" for t in seen)


def test_build_training_table_auto_resolves_through_canonical_map(pure_builder, monkeypatch):
    calls = []
    monkeypatch.setattr(
        FloodFeatureBuilder, "_get_observations",
        lambda self, asset_id, start, end, real_only=False, source_priority=False: _obs(40),
    )
    monkeypatch.setattr(
        "ml.targets.resolve_target_field",
        lambda session, asset_id: (calls.append(asset_id) or "inflow"),
    )
    seen = []
    original = FloodFeatureBuilder._get_target_value

    def spy(self, obs, target_field="auto"):
        seen.append(target_field)
        return original(self, obs, target_field)

    monkeypatch.setattr(FloodFeatureBuilder, "_get_target_value", spy)

    X, y, names, weights = pure_builder.build_training_table(
        asset_id=5,  # barrage — data-detected target
        start_date=datetime(2026, 1, 1),
        end_date=datetime(2026, 8, 1),
        forecast_horizon=7,
        target_field="auto",
    )

    assert len(X) > 0
    assert calls == [5]
    assert seen and all(t == "inflow" for t in seen)


def test_build_training_table_explicit_target_not_re_resolved(pure_builder, monkeypatch):
    monkeypatch.setattr(
        FloodFeatureBuilder, "_get_observations",
        lambda self, asset_id, start, end, real_only=False, source_priority=False: _obs(40),
    )
    monkeypatch.setattr(
        "ml.targets.resolve_target_field",
        lambda session, asset_id: pytest.fail("explicit target must not resolve"),
    )

    X, y, names, weights = pure_builder.build_training_table(
        asset_id=9,
        start_date=datetime(2026, 1, 1),
        end_date=datetime(2026, 8, 1),
        forecast_horizon=7,
        target_field="discharge",
    )

    assert len(X) > 0


# ─── FloodClassifier.build_labels ────────────────────────────────────────────

def _label_frame(n=200, flood_status=None, test_spike=False):
    rng = np.random.default_rng(42)
    inflow = 1000.0 + rng.normal(0, 50, n)
    if test_spike:
        inflow[int(n * 0.85):] *= 10.0  # test-era surge must not move the threshold
    df = pd.DataFrame({"inflow_cusecs": inflow})
    if flood_status is not None:
        df["flood_status"] = flood_status
    return df


def test_build_labels_percentile_is_train_only_and_drops_unknown_future():
    from ml.models.flood_classifier import FloodClassifier

    df = _label_frame(n=200, test_spike=True)
    clf = FloodClassifier(3, "Chashma")
    labels = clf.build_labels(df, horizon=7)

    train_threshold = df["inflow_cusecs"].iloc[:160].quantile(0.90)
    future = df["inflow_cusecs"].shift(-7)

    assert labels.iloc[-7:].isna().all()  # unknown future dropped, not forced to 0
    known = labels.dropna()
    expected = (future.loc[known.index] > train_threshold).astype(float)
    pd.testing.assert_series_equal(labels.loc[known.index], expected, check_names=False)
    # leakage check: test-era 10x surge sits above the train-era threshold
    assert labels.loc[future > train_threshold].eq(1).all()


def test_build_labels_uses_official_ffd_status_when_covered():
    from ml.models.flood_classifier import FloodClassifier

    status = ["NORMAL"] * 180 + ["HIGH"] * 10 + ["MODERATE"] * 10
    df = _label_frame(n=200, flood_status=status)
    clf = FloodClassifier(3, "Chashma")
    labels = clf.build_labels(df, horizon=7)

    known = labels.dropna()
    future_status = pd.Series(status).shift(-7)
    expected = future_status.loc[known.index].isin(
        ["HIGH", "VERY_HIGH", "EXCEPTIONALLY_HIGH"]
    ).astype(float)
    pd.testing.assert_series_equal(
        pd.Series(known.values), expected.reset_index(drop=True), check_names=False
    )
    # rows whose t+7 status is HIGH (indices 173..182) are flood labels
    assert known.loc[173:182].eq(1).all()


def test_build_labels_sparse_ffd_falls_back_to_percentile():
    from ml.models.flood_classifier import FloodClassifier

    status = [None] * 180 + ["NORMAL"] * 20  # only 20 known future rows (< 50)
    df = _label_frame(n=200, flood_status=status)
    clf = FloodClassifier(3, "Chashma")
    labels = clf.build_labels(df, horizon=7)

    assert not labels.dropna().empty
    # fallback semantics: some positives from the train-era percentile
    assert labels.dropna().sum() > 0


def test_build_labels_aligns_by_date_not_row_offset():
    from ml.models.flood_classifier import FloodClassifier

    rows_per_day = 6
    dates, flows, status = [], [], []
    for d in range(100):
        day = datetime(2026, 1, 1) + timedelta(days=d)
        flow = 1000.0 if d == 90 else 100.0
        st = "HIGH" if 80 <= d < 90 else None
        for _ in range(rows_per_day):
            dates.append(day)
            flows.append(flow)
            status.append(st)
    df = pd.DataFrame(
        {"observed_at": dates, "inflow_cusecs": flows, "flood_status": status}
    )

    clf = FloodClassifier(1, "MultiRow")
    labels = clf.build_labels(df, horizon=7)
    day = pd.to_datetime(df["observed_at"]).dt.normalize()

    # FFD status covers only 10 distinct days (< 50) even though 60 rows
    # carry it — row-offset logic would both trigger FFD wrongly AND look
    # only 7 rows (1.2 days) ahead. Date alignment: day-83 rows see the
    # day-90 flow spike; day-75 rows see plain flow and must be 0 even
    # though their +7-row neighbor carries HIGH status.
    spike_day = datetime(2026, 1, 1) + timedelta(days=83)
    status_day = datetime(2026, 1, 1) + timedelta(days=75)
    tail_day = datetime(2026, 1, 1) + timedelta(days=99)
    assert labels[day == spike_day].eq(1).all()
    assert labels[day == status_day].eq(0).all()
    assert labels[day == tail_day].isna().all()


# ─── v1 /ml/predictions field routing ────────────────────────────────────────

class _FakeThresholdQuery:
    def __init__(self, thr):
        self._thr = thr

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._thr


class _FakeCountResult:
    def mappings(self):
        return self

    def one(self):
        return {"total": 100, "n_inflow": 80, "n_discharge": 0}

    def scalar(self):
        return 0


class _FakeSession:
    def __init__(self, thr=None):
        self._thr = thr

    def get(self, model, asset_id):
        return SimpleNamespace(
            canonical_name="Tarbela Reservoir",
            warning_level_ft=None,
            critical_level_ft=None,
        )

    def query(self, *a, **k):
        return _FakeThresholdQuery(self._thr)

    def execute(self, *a, **k):
        return _FakeCountResult()


def _fake_predictor_factory(prediction):
    class FakePredictor:
        def __init__(self):
            pass

        def predict(self, **kwargs):
            return prediction

    return FakePredictor


def test_v1_predictions_route_outflow_and_never_null(monkeypatch):
    import ml.prediction_api as api

    prediction = SimpleNamespace(
        asset_id=1,
        asset_name="Tarbela Reservoir",
        prediction_date="2026-10-08T00:00:00",
        horizon_days=7,
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=55000.0,
        predicted_discharge=None,
        lower_bound=50000.0,
        upper_bound=60000.0,
        risk_score=12.0,
        risk_level="NORMAL",
        exceeds_warning=False,
        exceeds_danger=False,
        model_version="xgb-flood-v1.2",
        model_status="SHADOW",
        feature_importance={},
        target_field="outflow",
        ci_method="residual_p90",
    )
    monkeypatch.setattr("ml.models.flood_predictor.FloodPredictor",
                        _fake_predictor_factory(prediction))

    class FakeBuilder:
        def __init__(self, session):
            pass

        def build_prediction_features(self, **kwargs):
            return np.zeros((1, 49), dtype=np.float32), [f"f{i}" for i in range(49)]

    monkeypatch.setattr("ml.features.feature_engineering.FloodFeatureBuilder", FakeBuilder)

    result = api.get_predictions(asset_id=1, horizons="7", session=_FakeSession())

    assert len(result) == 1
    row = result[0]
    assert row.target_field == "outflow"
    assert row.predicted_outflow == 55000.0
    assert row.predicted_level_ft is None
    assert row.predicted_inflow is None


def test_v1_predictions_auto_target_falls_back_to_canonical_map(monkeypatch):
    import ml.prediction_api as api

    prediction = SimpleNamespace(
        asset_id=1,
        asset_name="Tarbela Reservoir",
        prediction_date="2026-10-08T00:00:00",
        horizon_days=7,
        predicted_level_ft=700.0,  # legacy 'auto' artifacts stash value here
        predicted_inflow=None,
        predicted_outflow=None,
        predicted_discharge=None,
        lower_bound=650.0,
        upper_bound=750.0,
        risk_score=12.0,
        risk_level="NORMAL",
        exceeds_warning=False,
        exceeds_danger=False,
        model_version="xgb-flood-v1.2",
        model_status="SHADOW",
        feature_importance={},
        target_field="auto",
        ci_method="r2_band",
    )
    monkeypatch.setattr("ml.models.flood_predictor.FloodPredictor",
                        _fake_predictor_factory(prediction))

    class FakeBuilder:
        def __init__(self, session):
            pass

        def build_prediction_features(self, **kwargs):
            return np.zeros((1, 49), dtype=np.float32), [f"f{i}" for i in range(49)]

    monkeypatch.setattr("ml.features.feature_engineering.FloodFeatureBuilder", FakeBuilder)

    result = api.get_predictions(asset_id=1, horizons="7", session=_FakeSession())

    assert len(result) == 1
    row = result[0]
    assert row.target_field == "outflow"  # resolved, not left as 'auto'
    assert row.predicted_outflow == 700.0  # value moved to the right field


def test_v1_predictions_flow_thresholds_come_from_threshold_row(monkeypatch):
    import ml.prediction_api as api

    prediction = SimpleNamespace(
        asset_id=5,
        asset_name="Taunsa Barrage",
        prediction_date="2026-10-08T00:00:00",
        horizon_days=7,
        predicted_level_ft=None,
        predicted_inflow=380000.0,
        predicted_outflow=None,
        predicted_discharge=None,
        lower_bound=350000.0,
        upper_bound=410000.0,
        risk_score=0.0,
        risk_level="NORMAL",
        exceeds_warning=False,
        exceeds_danger=False,
        model_version="xgb-flood-v1.2",
        model_status="SHADOW",
        feature_importance={},
        target_field="inflow",
        ci_method="residual_p90",
    )
    captured = {}

    def predict(self, **kwargs):
        captured.update(kwargs)
        return prediction

    class FakePredictor:
        def __init__(self):
            pass

        inherit = None

        def predict(self, **kwargs):
            return predict(self, **kwargs)

    monkeypatch.setattr("ml.models.flood_predictor.FloodPredictor", FakePredictor)

    class FakeBuilder:
        def __init__(self, session):
            pass

        def build_prediction_features(self, **kwargs):
            return np.zeros((1, 49), dtype=np.float32), [f"f{i}" for i in range(49)]

    monkeypatch.setattr("ml.features.feature_engineering.FloodFeatureBuilder", FakeBuilder)

    # Barrages now resolve to discharge; this test is about inflow thresholds.
    monkeypatch.setattr("ml.targets.resolve_target_field", lambda db, aid: "inflow")

    thr = SimpleNamespace(
        warning_level_ft=None,
        critical_level_ft=None,
        warning_inflow=250000.0,
        danger_inflow=350000.0,
        warning_discharge=None,
        danger_discharge=None,
    )
    result = api.get_predictions(asset_id=5, horizons="7", session=_FakeSession(thr=thr))

    assert captured["warning_level"] == 250000.0
    assert captured["danger_level"] == 350000.0
    assert result[0].predicted_inflow == 380000.0


# ─── train response serialization (numpy → JSON) ────────────────────────────

def test_json_safe_converts_numpy_scalars_and_arrays():
    import json

    import numpy as np

    import ml.prediction_api as api

    payload = {
        "r2": np.float32(0.75),
        "mae": np.float64(1234.5),
        "log_transform": np.bool_(True),
        "samples": np.int64(100),
        "top_features": {"inflow": np.float32(0.3)},
        "rows": [np.float32(1.0), np.bool_(False)],
        "arr": np.array([1.0, 2.0]),
        "plain": "level",
        "none": None,
        "auc": float("nan"),
        "inf_metric": float("inf"),
    }

    out = api._json_safe(payload)

    assert out["r2"] == 0.75 and type(out["r2"]) is float
    assert out["log_transform"] is True and type(out["log_transform"]) is bool
    assert type(out["samples"]) is int
    assert type(out["top_features"]["inflow"]) is float
    assert out["rows"] == [1.0, False]
    assert out["arr"] == [1.0, 2.0]
    assert out["auc"] is None
    assert out["inf_metric"] is None
    json.dumps(out)  # must not raise


def test_train_endpoints_return_json_safe_results(monkeypatch):
    import numpy as np

    import ml.prediction_api as api

    monkeypatch.setattr(
        "ml.train_flood_model.train_all_assets",
        lambda horizons: [{"r2": np.float32(0.5), "target_field": "outflow"}],
    )
    monkeypatch.setattr(api, "_regenerate_model_metadata", lambda: None)

    resp = api.trigger_training(api.TrainRequest(horizons=[7]))
    assert resp.models_trained == 1
    assert type(resp.results[0]["r2"]) is float


# ─── check_prediction_alerts: target-aware + notifies ────────────────────────

def _engine_stubs(monkeypatch, engine, *, target_field, prediction, threshold):
    monkeypatch.setattr(engine, "_get_threshold", lambda db, aid: threshold)
    monkeypatch.setattr(
        engine,
        "_get_latest_observation",
        lambda db, aid: SimpleNamespace(
            inflow_cusecs=100.0, outflow_cusecs=None,
            discharge_cusecs=None, water_level_ft=None,
        ),
    )
    monkeypatch.setattr(engine, "_open_alert_exists", lambda *a, **k: False)

    created = []
    dispatched = []

    def fake_create(db, **kwargs):
        created.append(kwargs)
        return SimpleNamespace(**kwargs)

    monkeypatch.setattr(engine, "_create_alert", fake_create)
    monkeypatch.setattr(
        engine, "_dispatch_notifications", lambda db, alerts: dispatched.extend(alerts)
    )

    class FakePredictor:
        def __init__(self):
            self.training_metrics = {"1_7": {"target_field": target_field}}
            self.models = {}

        def _load_model(self, key):
            return True

        def predict(self, **kwargs):
            return prediction

    monkeypatch.setattr("ml.models.flood_predictor.FloodPredictor", FakePredictor)

    class FakeBuilder:
        def __init__(self, session):
            pass

        def build_prediction_features(self, **kwargs):
            return np.zeros((1, 49), dtype=np.float32), [f"f{i}" for i in range(49)]

    monkeypatch.setattr("ml.features.feature_engineering.FloodFeatureBuilder", FakeBuilder)
    monkeypatch.setattr(
        __import__("pathlib").Path, "exists", lambda self: True
    )
    return created, dispatched


def test_forecast_alert_uses_inflow_thresholds_and_dispatches(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=None,
        predicted_inflow=400000.0,
        predicted_outflow=None,
        predicted_discharge=None,
        risk_score=80.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=None, danger_level_ft=None, critical_level_ft=None,
        warning_inflow=250000.0, danger_inflow=350000.0,
        warning_discharge=None, danger_discharge=None,
    )
    created, dispatched = _engine_stubs(
        monkeypatch, engine,
        target_field="inflow",
        prediction=prediction,
        threshold=threshold,
    )

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Taunsa Barrage"))
    alerts = engine.check_prediction_alerts(db, 1)

    assert len(alerts) == 1
    assert created[0]["severity"] == engine.SEVERITY_WARNING
    assert created[0]["threshold_value"] == 350000.0
    assert "400,000 cusecs" in created[0]["message"]
    assert dispatched == alerts


def test_forecast_alert_skips_outflow_without_threshold_column(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=550000.0,
        predicted_discharge=None,
        risk_score=80.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=None, danger_level_ft=None, critical_level_ft=None,
        warning_inflow=250000.0, danger_inflow=350000.0,
        warning_discharge=None, danger_discharge=None,
    )
    created, dispatched = _engine_stubs(
        monkeypatch, engine,
        target_field="outflow",
        prediction=prediction,
        threshold=threshold,
    )

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Tarbela Reservoir"))
    alerts = engine.check_prediction_alerts(db, 1)

    assert alerts == []
    assert created == []
    assert dispatched == []


def test_forecast_alert_legacy_auto_target_resolves_canonically(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=None,
        predicted_discharge=360000.0,  # >= danger 350,000
        risk_score=70.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=None, danger_level_ft=None, critical_level_ft=None,
        warning_inflow=None, danger_inflow=None,
        warning_discharge=300000.0, danger_discharge=350000.0,
    )
    created, dispatched = _engine_stubs(
        monkeypatch, engine,
        target_field="auto",
        prediction=prediction,
        threshold=threshold,
    )
    monkeypatch.setattr("ml.targets.resolve_target_field", lambda db, aid: "discharge")

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Kabul @ Nowshera"))
    alerts = engine.check_prediction_alerts(db, 1)

    assert len(alerts) == 1
    assert created[0]["threshold_value"] == 350000.0
    assert "discharge" in created[0]["message"]
    assert "cusecs" in created[0]["message"]


def test_forecast_alert_below_threshold_creates_nothing(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=1010.0,
        predicted_inflow=None,
        predicted_outflow=None,
        predicted_discharge=None,
        risk_score=10.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=1050.0, danger_level_ft=1100.0, critical_level_ft=1150.0,
        warning_inflow=None, danger_inflow=None,
        warning_discharge=None, danger_discharge=None,
    )
    created, dispatched = _engine_stubs(
        monkeypatch, engine,
        target_field="level",
        prediction=prediction,
        threshold=threshold,
    )

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Chashma Barrage"))
    alerts = engine.check_prediction_alerts(db, 1)

    assert alerts == []
    assert created == []
    assert dispatched == []
