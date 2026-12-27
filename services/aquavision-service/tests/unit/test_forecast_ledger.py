"""Phase 5: what was predicted is stored once, and every forecast is accounted for."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from ml import forecast_ledger as fl

TODAY = date(2026, 12, 27)
OBS = {"observed_at": datetime(2026, 12, 24, tzinfo=timezone.utc),
       "inflow_cusecs": 21700.0, "outflow_cusecs": 5000.0, "discharge_cusecs": None}


def shown(value=20000.0, ci="persistence_band"):
    return SimpleNamespace(discharge=SimpleNamespace(
        value_cusecs=value, confidence_lower_cusecs=value * .8,
        confidence_upper_cusecs=value * 1.2, ci_method=ci))


def scored(n=1, predicted=100.0, actual=80.0, baseline=90.0, **kw):
    return [fl.with_score({
        "asset_id": 7, "asset_name": "Sukkur", "horizon": 3, "predicted": predicted,
        "actual": actual, "baseline": baseline, "lower": None, "upper": None,
        "target_date": TODAY - timedelta(days=1 + i), **kw}, TODAY) for i in range(n)]


@pytest.mark.parametrize("ci,ml_target,method,field,baseline", [
    ("persistence_band", None, "persistence", "flow", 21700.0),
    ("physics_band", "discharge", "physics_routing", "flow", 21700.0),
    ("quantile_q10_q90", "outflow", "xgboost", "outflow", 5000.0),
    ("quantile_q10_q90", "discharge", "xgboost", "flow", 21700.0),
    ("pct_heuristic", None, "persistence", "flow", 21700.0),
    ("persistence_band", "outflow", "persistence", "outflow", 5000.0),
    ("blend_band", "outflow", "blend", "outflow", 5000.0),
])
def test_row_names_the_method_that_made_the_number(ci, ml_target, method, field, baseline):
    row = fl._ledger_row(1, 3, shown(ci=ci), OBS, ml_target, TODAY)
    assert (row["method"], row["target_field"], row["baseline"]) == (method, field, baseline)
    assert row["target_date"] == date(2026, 12, 30)
    assert row["input_observed_on"] == date(2026, 12, 24)


def test_forecast_without_a_number_is_not_stored():
    assert fl._ledger_row(1, 3, shown(value=0), OBS, None, TODAY) is None


def test_retrained_model_gets_a_new_version(tmp_path, monkeypatch):
    monkeypatch.setattr(fl, "MODEL_DIR", tmp_path)
    assert fl.model_fingerprint(1, 3) == "xgb_1_3d"
    (tmp_path / "1_3.joblib").write_bytes(b"old model")
    old = fl.model_fingerprint(1, 3)
    (tmp_path / "1_3.joblib").write_bytes(b"new model!")
    import os
    os.utime(tmp_path / "1_3.joblib", (1, 1))
    assert old.startswith("xgb_1_3d@") and fl.model_fingerprint(1, 3) != old


@pytest.mark.parametrize("target,actual,status", [
    (TODAY - timedelta(days=1), 80.0, fl.SCORED),
    (TODAY - timedelta(days=1), None, fl.AWAITING),
    (TODAY, None, fl.PENDING),
    (TODAY + timedelta(days=3), None, fl.PENDING),
])
def test_every_forecast_has_a_status(target, actual, status):
    row = scored(actual=actual, target_date=target)[0]
    assert row["status"] == status
    assert (row["error"] is None) == (actual is None)


@pytest.mark.parametrize("n,predicted,baseline,verdict", [
    (fl.MIN_FOR_VERDICT - 1, 81.0, 90.0, "TOO_FEW"),
    (fl.MIN_FOR_VERDICT, 81.0, 90.0, "BETTER"),
    (fl.MIN_FOR_VERDICT, 100.0, 90.0, "WORSE"),
    (fl.MIN_FOR_VERDICT, 90.0, 90.2, "SAME"),
])
def test_verdict_is_against_no_change(n, predicted, baseline, verdict):
    s = fl.summarise(scored(n, predicted=predicted, baseline=baseline))[0]
    assert s["verdict"] == verdict and s["scored"] == n


def test_summary_counts_add_up():
    rows = scored(2) + scored(3, actual=None) + scored(1, actual=None, target_date=TODAY)
    s = fl.summarise(rows)[0]
    assert (s["scored"], s["awaiting"], s["pending"]) == (2, 3, 1)
    assert s["mae_cusecs"] == 20 and s["baseline_mae_cusecs"] == 10
    assert s["mape_pct"] == pytest.approx(25)


def test_no_accuracy_consumer_reads_backtest_rows():
    root = Path(fl.__file__).resolve().parents[1]
    for name in ("ml/forecast_ledger.py", "ml/models/reliability.py", "ml/models/prediction_v2.py",
                 "infrastructure/db/repositories/demo_summary_repo.py"):
        assert "aquavision.prediction_errors" not in (root / name).read_text(encoding="utf-8")
    assert "'BACKTEST')" in (root / "scripts/seed_prediction_errors.py").read_text(encoding="utf-8")
