"""WP2: per-horizon classifiers, highflow_probability band overlap, ML_HIGH_FLOW."""
from pathlib import Path
from types import SimpleNamespace

import numpy as np


def test_classifier_model_path_legacy_seven_day_and_suffixed_others():
    from ml.models.flood_classifier import classifier_model_path

    p7 = classifier_model_path(4, 7)
    p14 = classifier_model_path(4, 14)
    assert p7.name == "flood_classifier_asset_4.pkl"
    assert p14.name == "flood_classifier_asset_4_h14.pkl"
    assert p7.parent == p14.parent


def test_classifier_save_load_roundtrip_per_horizon(monkeypatch, tmp_path):
    import ml.models.flood_classifier as fc

    monkeypatch.setattr(fc, "MODEL_DIR", tmp_path)

    clf = fc.FloodClassifier(9, "Chenab @ Kotri")
    clf.horizon = 14
    clf.feature_names = ["inflow_lag_1"]
    clf.metrics = {"accuracy": 0.8}
    clf.save()

    assert (tmp_path / "flood_classifier_asset_9_h14.pkl").exists()

    loaded = fc.FloodClassifier.load(9, horizon=14)
    assert loaded.horizon == 14
    assert loaded.metrics["accuracy"] == 0.8


def test_classifier_legacy_file_still_loads_for_seven_day(monkeypatch, tmp_path):
    import ml.models.flood_classifier as fc

    monkeypatch.setattr(fc, "MODEL_DIR", tmp_path)

    clf = fc.FloodClassifier(2, "Mangla")
    clf.horizon = 7
    clf.metrics = {"auc": 0.9}
    clf.save()

    loaded = fc.FloodClassifier.load(2)
    assert loaded.horizon == 7
    assert loaded.metrics["auc"] == 0.9


def test_get_flood_probability_returns_none_without_model(monkeypatch, tmp_path):
    import ml.models.flood_classifier as fc

    monkeypatch.setattr(fc, "MODEL_DIR", tmp_path)

    assert fc.get_flood_probability(None, 7, horizon=14) is None


def test_band_highflow_probability_edges():
    from ml.models.flood_predictor import band_highflow_probability

    assert band_highflow_probability(100.0, 200.0, 250.0) == 0.0
    assert band_highflow_probability(300.0, 400.0, 250.0) == 1.0
    assert band_highflow_probability(250.0, 350.0, 250.0) == 1.0
    assert band_highflow_probability(150.0, 250.0, 250.0) == 0.0
    assert band_highflow_probability(100.0, 300.0, 250.0) == 0.25
    assert band_highflow_probability(None, 300.0, 250.0) is None
    assert band_highflow_probability(100.0, None, 250.0) is None


def test_get_highflow_flow_threshold_missing_and_present(monkeypatch, tmp_path):
    import joblib

    import ml.models.flood_predictor as fp

    monkeypatch.setattr(fp, "MODEL_DIR", str(tmp_path))

    assert fp.get_highflow_flow_threshold(3, 30) is None

    joblib.dump(
        {"metrics": {"flow_threshold": 41500.5, "target_field": "outflow"}},
        tmp_path / "1_7_hf.joblib",
    )
    gate = fp.get_highflow_flow_threshold(1, 7)
    assert gate == (41500.5, "outflow")


def test_store_prediction_persists_highflow_probability():
    import infrastructure.thresholds.engine as engine

    class FakeDB:
        def __init__(self):
            self.added = []

        def add(self, obj):
            self.added.append(obj)

        def flush(self):
            pass

    db = FakeDB()
    engine.store_prediction(
        db=db,
        asset_id=1,
        predicted_outflow=56000.0,
        horizon_days=7,
        flood_probability=0.31,
        highflow_probability=0.62,
        model_version="xgb_1_7d",
    )

    row = db.added[0]
    assert float(row.flood_probability) == 0.31
    assert float(row.highflow_probability) == 0.62
    assert row.model_version == "xgb_1_7d"


def _hf_engine_stubs(monkeypatch, engine, *, target_field, prediction, threshold,
                     gate=(300000.0, "discharge")):
    from tests.unit.test_target_aware_fixes import _engine_stubs

    created, dispatched = _engine_stubs(
        monkeypatch, engine,
        target_field=target_field,
        prediction=prediction,
        threshold=threshold,
    )
    monkeypatch.setattr(
        "ml.models.flood_predictor.get_highflow_flow_threshold",
        lambda aid, horizon: gate,
    )
    return created, dispatched


def test_ml_high_flow_alert_fires_at_sixty_percent(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=None,
        predicted_discharge=360000.0,
        lower_bound=250000.0,
        upper_bound=400000.0,
        risk_score=0.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=None, danger_level_ft=None, critical_level_ft=None,
        warning_inflow=None, danger_inflow=None,
        warning_discharge=None, danger_discharge=None,
    )
    created, dispatched = _hf_engine_stubs(
        monkeypatch, engine,
        target_field="discharge",
        prediction=prediction,
        threshold=threshold,
        gate=(300000.0, "discharge"),
    )

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Kabul @ Nowshera"))
    alerts = engine.check_prediction_alerts(db, 1)

    hf_alerts = [a for a in created if a["alert_type"] == engine.AlertType.ML_HIGH_FLOW]
    assert len(hf_alerts) == 1
    assert hf_alerts[0]["severity"] == engine.SEVERITY_WARNING
    assert hf_alerts[0]["threshold_value"] == 60.0
    assert np.isclose(hf_alerts[0]["triggered_value"], (400000 - 300000) / (400000 - 250000) * 100, atol=0.1)
    assert dispatched == alerts


def test_ml_high_flow_below_gate_creates_nothing(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=None,
        predicted_discharge=360000.0,
        lower_bound=100000.0,
        upper_bound=200000.0,
        risk_score=0.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=None, danger_level_ft=None, critical_level_ft=None,
        warning_inflow=None, danger_inflow=None,
        warning_discharge=None, danger_discharge=None,
    )
    created, _ = _hf_engine_stubs(
        monkeypatch, engine,
        target_field="discharge",
        prediction=prediction,
        threshold=threshold,
        gate=(300000.0, "discharge"),
    )

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Kabul @ Nowshera"))
    alerts = engine.check_prediction_alerts(db, 1)

    assert alerts == []
    assert created == []


def test_ml_high_flow_skips_when_gate_target_mismatches(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=56000.0,
        predicted_discharge=None,
        lower_bound=250000.0,
        upper_bound=400000.0,
        risk_score=0.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=None, danger_level_ft=None, critical_level_ft=None,
        warning_inflow=250000.0, danger_inflow=350000.0,
        warning_discharge=None, danger_discharge=None,
    )
    created, _ = _hf_engine_stubs(
        monkeypatch, engine,
        target_field="outflow",
        prediction=prediction,
        threshold=threshold,
        gate=(300000.0, "discharge"),
    )

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Tarbela Reservoir"))
    alerts = engine.check_prediction_alerts(db, 1)

    assert alerts == []
    assert created == []


def test_ml_high_flow_covers_outflow_target(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=56000.0,
        predicted_discharge=None,
        lower_bound=40000.0,
        upper_bound=80000.0,
        risk_score=0.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=None, danger_level_ft=None, critical_level_ft=None,
        warning_inflow=250000.0, danger_inflow=350000.0,
        warning_discharge=None, danger_discharge=None,
    )
    created, dispatched = _hf_engine_stubs(
        monkeypatch, engine,
        target_field="outflow",
        prediction=prediction,
        threshold=threshold,
        gate=(55000.0, "outflow"),
    )

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Tarbela Reservoir"))
    alerts = engine.check_prediction_alerts(db, 1)

    hf_alerts = [a for a in created if a["alert_type"] == engine.AlertType.ML_HIGH_FLOW]
    assert len(hf_alerts) == 1
    assert "outflow" in hf_alerts[0]["message"]
    assert dispatched == alerts


def test_ml_high_flow_dedupes_while_open(monkeypatch):
    import infrastructure.thresholds.engine as engine

    prediction = SimpleNamespace(
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=None,
        predicted_discharge=360000.0,
        lower_bound=250000.0,
        upper_bound=400000.0,
        risk_score=0.0,
    )
    threshold = SimpleNamespace(
        warning_level_ft=None, danger_level_ft=None, critical_level_ft=None,
        warning_inflow=None, danger_inflow=None,
        warning_discharge=None, danger_discharge=None,
    )
    created, _ = _hf_engine_stubs(
        monkeypatch, engine,
        target_field="discharge",
        prediction=prediction,
        threshold=threshold,
        gate=(300000.0, "discharge"),
    )
    monkeypatch.setattr(engine, "_open_alert_exists", lambda *a, **k: True)

    db = SimpleNamespace(get=lambda model, aid: SimpleNamespace(canonical_name="Kabul @ Nowshera"))
    alerts = engine.check_prediction_alerts(db, 1)

    assert alerts == []
    assert created == []


def test_v1_predictions_serve_flood_and_highflow_probabilities(monkeypatch):
    import ml.prediction_api as api
    from tests.unit.test_target_aware_fixes import _FakeSession

    prediction = SimpleNamespace(
        asset_id=1,
        asset_name="Tarbela Reservoir",
        prediction_date="2026-10-08T00:00:00",
        horizon_days=7,
        predicted_level_ft=None,
        predicted_inflow=None,
        predicted_outflow=56000.0,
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

    class FakePredictor:
        def __init__(self):
            pass

        def predict(self, **kwargs):
            prediction.horizon_days = kwargs.get("horizon", 7)
            return prediction

    monkeypatch.setattr("ml.models.flood_predictor.FloodPredictor", FakePredictor)
    monkeypatch.setattr(
        "ml.models.flood_predictor.get_highflow_flow_threshold",
        lambda aid, horizon: (55000.0, "outflow"),
    )
    monkeypatch.setattr(
        "ml.models.flood_classifier.get_flood_probability",
        lambda session, aid, horizon: 0.31 if horizon == 7 else None,
    )

    class FakeBuilder:
        def __init__(self, session):
            pass

        def build_prediction_features(self, **kwargs):
            return np.zeros((1, 49), dtype=np.float32), [f"f{i}" for i in range(49)]

    monkeypatch.setattr("ml.features.feature_engineering.FloodFeatureBuilder", FakeBuilder)

    result = api.get_predictions(asset_id=1, horizons="7,14", session=_FakeSession())

    assert len(result) == 2
    h7 = next(r for r in result if r.horizon_days == 7)
    h14 = next(r for r in result if r.horizon_days == 14)
    assert h7.flood_probability == 0.31
    assert np.isclose(h7.highflow_probability, 0.5)
    assert h14.flood_probability is None
    assert np.isclose(h14.highflow_probability, 0.5)


def test_classification_endpoint_takes_horizon(monkeypatch, tmp_path):
    import ml.prediction_api as api
    from tests.unit.test_target_aware_fixes import _FakeSession

    captured = {}

    def fake_path(asset_id, horizon=7):
        captured["horizon"] = horizon
        return tmp_path / f"flood_classifier_asset_{asset_id}_h{horizon}.pkl"

    monkeypatch.setattr("ml.models.flood_classifier.classifier_model_path", fake_path)

    resp = api.get_flood_classification(asset_id=1, horizon=14, session=_FakeSession())

    assert captured["horizon"] == 14
    assert resp.model_available is False
    assert resp.flood_probability == 0.0


def test_classification_train_endpoint_covers_all_horizons(monkeypatch):
    import ml.prediction_api as api

    called = []

    def fake_train_all(horizon=7):
        called.append(horizon)
        return [{"asset": "Tarbela", "horizon": horizon, "accuracy": 0.9}]

    monkeypatch.setattr("ml.models.flood_classifier.train_all_classifiers", fake_train_all)
    monkeypatch.setattr(api, "_regenerate_model_metadata", lambda: None)

    resp = api.train_flood_classifiers()

    assert called == [7, 14, 30]
    assert resp["models_trained"] == 3
    assert {r["horizon"] for r in resp["results"]} == {7, 14, 30}


def test_register_models_parses_horizon_suffixed_classifier_files(monkeypatch, tmp_path):
    import scripts.register_models as sm

    (tmp_path / "flood_classifier_asset_4.pkl").touch()
    (tmp_path / "flood_classifier_asset_4_h14.pkl").touch()
    monkeypatch.setattr(sm, "CLASSIFIER_DIR", tmp_path)

    classifiers = [
        m for m in sm.collect_models({})
        if m["model_type"] == "flood_classifier" and m["asset_id"] == 4
    ]

    assert {(m["asset_id"], m["horizon"]) for m in classifiers} == {(4, 7), (4, 14)}
    assert all(m["version"].endswith(f"-h{m['horizon']}") for m in classifiers)
