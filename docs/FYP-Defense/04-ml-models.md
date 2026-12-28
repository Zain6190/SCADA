# 04 — Machine-Learning Models

## 1. Model inventory

| Model | Algorithm | Code | Version / status | Served by |
|-------|-----------|------|------------------|-----------|
| Flood predictor (discharge, 3/7/14/30-day) | XGBoost regressor, `n_estimators=500, max_depth=4` | `ml/models/flood_predictor.py:84` (`FloodPredictor`), model built at `:155-157` | `xgb-flood-v1.2` (`:102`) | `GET /water/ml/predictions/{asset_id}` |
| High-flow predictor | XGBoost regressor | `ml/models/flood_predictor.py:643` (`HighFlowPredictor`) | `xgb-highflow-v1.0` (`:662`) | `GET /water/v2/predict/{asset_id}` |
| Flood classifier (7-day binary) | GradientBoostingClassifier + SMOTE | `ml/models/flood_classifier.py:41`, `:166` (`:149` SMOTE, fallback `:161-163`) | per-asset, trained weekly | `GET /water/v2/predict/{asset_id}` |
| Unusual readings (per station) | plain rule, no model | `domain/unusual_readings.py` | live | `GET /water/unusual-readings` |
| Prediction v1 (composite) | feature blend | `ml/prediction_api.py` | `model_version "1.0"` | `GET /water/ml/predictions/{id}` |
| Prediction v2 (revised) | discharge / stress / flood-risk / rainfall / lead-time heads | `ml/prediction_api_v2.py:150` (`get_prediction`), model class `ml/models/prediction_v2.py:321`, `model_version "2.0"` (`:427`) | `2.0` | `GET /water/v2/predict/{id}` |
| Real-time WAI (per request) | percentile-rank formula | `ml/models/wai_computer.py:46` (`compute_realtime_wai`) | — | predictions, overview |
| Reliability scoring | heuristic/statistical | `ml/models/reliability.py` | — | `GET /water/v2/reliability/...` |
| Regional WAI (weekly) | XGBoost regressor + classifier | `services/ml-pipeline/models/train_wai.py` | `xgb-v1.1` | `GET /water/indicators`, `/water/stress-alerts` |
| RTU 6-hour forecast | gradient-boosted trees per USGS site | `ml/` artifacts `ml/artifacts/rtu_metrics.json` | 3 sites, real 15-min data | sensor analytics |
| PLC/OT attack detector | HistGradientBoosting + divergence + state machine | `ml/artifacts/plc_metrics.json` | HAI 23.05 | `GET /water/ot/status` |

## 2. Flood prediction family (core contribution)

* One regressor per asset **per horizon** — 11 assets × {3, 7, 14, 30} days = 44
  `flood_predictor_*` models, plus 11 `flood_classifier_7` and 33 `high_flow_*`
  (7/14/30-day × 11 assets) models,
  recorded in `services/aquavision-service/data/models/model_metadata.json`
  (generated `2026-10-03`, `model_version xgb-flood-v1.2`).
* Features: lagged inflow/outflow, rolling maxima/minima, day-of-year, storage state
  (top importances per asset are stored with each model, e.g. Tarbela 7-day:
  `outflow = 0.335`, `outflow_lag_1d = 0.236`, `is_monsoon = 0.131`).
* Training splits are time-ordered (train/test by date), never shuffled — avoids
  look-ahead leakage. Per-model record: `train_samples`, `test_samples`, `r2`, `mae`,
  `rmse`, `mape`, `feature_importance`.
* **Model governance**: every model carries a lifecycle status — `SHADOW`,
  `EXPERIMENTAL`, or `REJECTED` — assigned during the weekly validation job
  (`scheduler/main.py:363`, `job_validate_all_models`) and registered by
  `job_register_models` (`main.py:394`). Rejected models (e.g. Panjnad 30-day,
  R² ≈ −0.003) remain on disk for audit but are not promoted.

## 3. Unusual readings (a rule, not a model)

* Each official IRSA/FFD reading is compared with the lowest and highest of the 30 days
  before it. It is unusual when it is more than 20% outside that range (at least 2,000
  cusecs), or 2 ft for a level. With fewer than 10 earlier readings there is no verdict.
* Endpoint: `GET /water/unusual-readings?days=30`. One reading per station and day; simulator,
  synthetic and reanalysis rows never enter. It does not raise alerts.
* On official days since 1 July 2026 it flags 104 of 2,642 readings (4%). It caught the
  August flood moving down the river, and Chenab @ Marala on 28 December 2026 (134,787
  cusecs, confirmed in the IRSA PDF).
* **Why not a model:** an Isolation Forest per station did this until 28 December 2026. About
  81% of the readings it scored were simulated or synthetic, a missing level counted as 0 ft,
  and it flagged 45 of Chashma's 45 readings in a month. 138 official days are too few to
  train one.

## 4. Regional WAI pipeline (ml-pipeline)

Weekly regional Water-Aggregate Index modelling lives in `services/ml-pipeline/`:

* `gee/build_labels.py:29-36` — component weights; `:40-49` — severity classification.
* `models/train_wai.py:53` — severity order `Normal → Moderate → Stressed → Severe → Critical`.
* `scripts/predict_weekly.py:241-250` — band assignment for forecasts.
* `scripts/run_risk_alerts.py:11-12` — alert rules (WAI < 25 → `WAI_CRITICAL`,
  WAI < 40 → `WAI_SEVERE`), writing `aquavision.water_alerts`.
* Artifacts: `models/artifacts/wai_reg_xgb-v1.1.joblib`, `wai_clf_*.joblib`,
  `wai_interval_*.joblib`, `metrics.json`, `anomaly_metrics.json`.
* Run weekly by `job_run_wai_pipeline` (Sunday 04:00) through `subprocess` with the same
  advisory lock (`scheduler/main.py:225-262`).

## 5. Training, validation and registration flow

```
Sun 03:00 train (job_train_models, main.py:199)
Sun 03:30 retrain all (job_retrain_all_models, main.py:332)
Sun 03:45 validate backtests (job_validate_all_models, main.py:363)
Sun 03:58 register (job_register_models, main.py:394)
   │
   ▼
model_metadata.json + aquavision.model_versions (DB) + artifacts on disk
   │
   ▼
GET /water/ml/model-performance  (99 model records, live)  →  /admin/registry UI
```

Manual triggers: `POST /water/ml/train` (per-asset), admin validation pages.

## 6. Verification

```powershell
.\scripts\Show-Metrics.ps1          # every metric, no server required
.\scripts\Test-API.ps1              # includes predictions v1/v2, anomaly summary/history
python -m pytest tests -q           # 439 passed, 1 skipped (services/aquavision-service)
```

Headline live numbers (2026-10-05): flood predictors average R² = 0.4824 across 44
models; Tarbela 3-day R² = 0.8663; RTU skill vs persistence 0.31/0.07/0.02 per site;
PLC attack detector ROC-AUC = 0.7568. Full metric definitions in `05-metrics-formulas.md`.
