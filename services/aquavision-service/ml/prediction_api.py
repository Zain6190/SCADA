# ml/prediction_api.py
# Operational ML endpoints (predictions, train, anomalies, classification, performance).
# v2 predictions (4-metric, CI) live at GET /water/v2/predict/{asset_id}.

import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from infrastructure.db.engine import get_session
from infrastructure.db.models import WaterAsset

logger = logging.getLogger(__name__)

router = APIRouter()


def _json_safe(obj):
    """Recursively convert numpy scalars/arrays to plain Python types.

    Training metrics carry numpy dtypes (float32 importances, np.bool_
    flags) that pydantic cannot serialize into the train response;
    non-finite floats (undefined AUC on single-class windows) are not
    JSON-compliant either and become null.
    """
    import math

    try:
        import numpy as np
    except ImportError:
        return obj
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        obj = float(obj)
    if isinstance(obj, np.ndarray):
        return _json_safe(obj.tolist())
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def _regenerate_model_metadata():
    """Try to regenerate model_metadata.json after training."""
    try:
        import subprocess
        from pathlib import Path
        script = Path(__file__).parent.parent / "scripts" / "generate_model_metadata.py"
        if script.exists():
            result = subprocess.run(
                ["python", str(script)],
                capture_output=True, text=True, timeout=30,
            )
            if result.returncode == 0:
                logger.info("Model metadata JSON regenerated")
            else:
                logger.warning(f"Metadata generation failed: {result.stderr[:200]}")
    except Exception as e:
        logger.warning(f"Could not regenerate model metadata: {e}")


class PredictionResponse(BaseModel):
    asset_id: int
    asset_name: str
    prediction_date: str
    horizon_days: int
    predicted_level_ft: Optional[float]
    predicted_inflow: Optional[float] = None
    predicted_outflow: Optional[float] = None
    predicted_discharge: Optional[float] = None
    lower_bound: Optional[float]
    upper_bound: Optional[float]
    risk_score: float
    risk_level: str
    exceeds_warning: bool
    exceeds_danger: bool
    model_version: str
    model_status: str
    feature_importance: dict
    target_field: str = "level"  # "level", "inflow", or "discharge"
    ci_method: Optional[str] = None  # interval provenance (quantile/residual/r2 band)
    flood_probability: Optional[float] = None  # classifier P(flood at t+horizon)
    highflow_probability: Optional[float] = None  # band share above high-flow gate


class TrainRequest(BaseModel):
    asset_id: Optional[int] = None  # None = train all
    horizons: List[int] = [7, 14, 30]


class TrainResponse(BaseModel):
    models_trained: int
    results: list


class AnomalyResponse(BaseModel):
    asset_id: int
    asset_name: str
    observed_at: str
    anomaly_score: float
    is_anomaly: bool
    anomaly_features: list
    severity: str
    model_version: str
    model_status: str
    details: dict


class AnomalyTrainResponse(BaseModel):
    models_trained: int
    results: list


class AnomalyPoint(BaseModel):
    observed_at: str
    anomaly_score: float
    is_anomaly: bool
    severity: str
    anomaly_features: list = []
    level_ft: float
    inflow_cusecs: float
    outflow_cusecs: float


class AnomalyHistoryResponse(BaseModel):
    asset_id: int
    asset_name: str
    model_version: str
    model_status: str
    trained_at: Optional[str] = None
    training_samples: Optional[int] = None
    contamination: Optional[float] = None
    window_days: int
    scored_count: int
    anomaly_count: int
    points: List[AnomalyPoint]


class AnomalyAssetSummary(BaseModel):
    asset_id: int
    asset_name: str
    asset_type: str
    has_model: bool
    model_version: Optional[str] = None
    model_status: Optional[str] = None
    trained_at: Optional[str] = None
    training_samples: Optional[int] = None
    contamination: Optional[float] = None
    observations_scored: int = 0
    anomaly_count: int = 0
    worst_severity: Optional[str] = None
    latest_anomaly: Optional[AnomalyPoint] = None


class AnomalySummaryResponse(BaseModel):
    generated_at: str
    window_days: int
    assets_total: int
    assets_with_models: int
    total_anomalies: int
    assets: List[AnomalyAssetSummary]


@router.get("/ml/predictions/{asset_id}", response_model=List[PredictionResponse])
def get_predictions(
    asset_id: int,
    horizons: str = Query("7,14,30", description="Comma-separated horizons"),
    session: Session = Depends(get_session),
):
    """Get flood predictions for an asset.

    WARNING: This model is EXPERIMENTAL. Predictions are advisory only.
    Non-empty results are cached until observations or a pipeline run change.
    """
    from infrastructure import forecast_cache

    fp = forecast_cache.data_fingerprint(session)
    key = ("v1", asset_id, horizons.replace(" ", ""))
    cached = forecast_cache.get(key, fp)
    if cached is not None:
        return cached
    result = _compute_predictions(asset_id, horizons, session)
    return forecast_cache.put(key, fp, result) if result else result


def _compute_predictions(asset_id: int, horizons: str, session: Session) -> List[PredictionResponse]:
    asset = session.get(WaterAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    try:
        from ml.models.flood_predictor import FloodPredictor
        from ml.features.feature_engineering import FloodFeatureBuilder
    except ImportError as e:
        logger.warning(f"ML packages not available in container: {e}")
        return []

    try:
        predictor = FloodPredictor()
        builder = FloodFeatureBuilder(session)

        X, feature_names = builder.build_prediction_features(
            asset_id=asset_id,
            as_of_date=datetime.utcnow(),
        )

        if X is None:
            return []

        # Concrete target from the canonical resolver (explicit map for
        # reservoirs/rivers + data detection). The old inline 30%-coverage
        # heuristic here drifted from training time and had no outflow
        # branch, so reservoir models (target=outflow) were routed to the
        # wrong response field.
        from ml.targets import resolve_target_field
        target_field = resolve_target_field(session, asset_id)

        # Risk thresholds must match the target's unit — level (ft) from the
        # threshold/asset rows, flow (cusecs) from water_asset_thresholds.
        # outflow has no threshold column: risk stays unset (never mix units).
        from infrastructure.db.models import WaterAssetThreshold
        thr = session.query(WaterAssetThreshold).filter(
            WaterAssetThreshold.asset_id == asset_id
        ).first()
        warn_level = None
        danger_lvl = None
        if target_field == "level":
            warn_level = float(
                thr.warning_level_ft if thr and thr.warning_level_ft else asset.warning_level_ft or 0
            ) or None
            danger_lvl = float(
                thr.critical_level_ft if thr and thr.critical_level_ft else asset.critical_level_ft or 0
            ) or None
        elif target_field == "inflow" and thr:
            warn_level = float(thr.warning_inflow) if thr.warning_inflow else None
            danger_lvl = float(thr.danger_inflow) if thr.danger_inflow else None
        elif target_field == "discharge" and thr:
            warn_level = float(thr.warning_discharge) if thr.warning_discharge else None
            danger_lvl = float(thr.danger_discharge) if thr.danger_discharge else None

        horizon_list = [int(h.strip()) for h in horizons.split(",")]
        predictions = []

        for horizon in horizon_list:
            pred = predictor.predict(
                asset_id=asset_id,
                asset_name=asset.canonical_name,
                X=X,
                feature_names=feature_names,
                horizon=horizon,
                warning_level=warn_level,
                danger_level=danger_lvl,
            )
            if pred:
                # Route to the field the model actually populated; prefer
                # the model's recorded target, else the resolved concrete one.
                pred_target = pred.target_field
                if pred_target not in ("level", "inflow", "outflow", "discharge"):
                    pred_target = target_field
                by_target = {
                    "level": pred.predicted_level_ft,
                    "inflow": pred.predicted_inflow,
                    "outflow": pred.predicted_outflow,
                    "discharge": pred.predicted_discharge,
                }
                predicted_value = by_target.get(pred_target)
                if predicted_value is None:
                    predicted_value = next(
                        (
                            v
                            for v in (
                                pred.predicted_discharge,
                                pred.predicted_outflow,
                                pred.predicted_inflow,
                                pred.predicted_level_ft,
                            )
                            if v is not None
                        ),
                        None,
                    )

                flood_probability = None
                try:
                    from ml.models.flood_classifier import get_flood_probability
                    flood_probability = get_flood_probability(session, asset_id, horizon)
                except Exception as e:
                    logger.debug("Classifier probability unavailable for asset %s h%s: %s", asset_id, horizon, e)

                highflow_probability = None
                try:
                    from ml.models.flood_predictor import (
                        band_highflow_probability,
                        get_highflow_flow_threshold,
                    )
                    gate = get_highflow_flow_threshold(asset_id, horizon)
                    if gate and gate[1] == pred_target:
                        highflow_probability = band_highflow_probability(
                            pred.lower_bound, pred.upper_bound, gate[0]
                        )
                except Exception as e:
                    logger.debug("High-flow probability unavailable for asset %s h%s: %s", asset_id, horizon, e)

                predictions.append(PredictionResponse(
                    asset_id=pred.asset_id,
                    asset_name=pred.asset_name,
                    prediction_date=pred.prediction_date,
                    horizon_days=pred.horizon_days,
                    predicted_level_ft=predicted_value if pred_target == "level" else None,
                    predicted_inflow=predicted_value if pred_target == "inflow" else None,
                    predicted_outflow=predicted_value if pred_target == "outflow" else None,
                    predicted_discharge=predicted_value if pred_target == "discharge" else None,
                    lower_bound=pred.lower_bound,
                    upper_bound=pred.upper_bound,
                    risk_score=pred.risk_score,
                    risk_level=pred.risk_level,
                    exceeds_warning=pred.exceeds_warning,
                    exceeds_danger=pred.exceeds_danger,
                    model_version=pred.model_version,
                    model_status=pred.model_status,
                    feature_importance=pred.feature_importance,
                    target_field=pred_target,
                    ci_method=pred.ci_method,
                    flood_probability=flood_probability,
                    highflow_probability=highflow_probability,
                ))

        return predictions
    except Exception as e:
        logger.warning(f"Prediction failed for asset {asset_id}: {e}")
        return []


@router.post("/ml/train", response_model=TrainResponse)
def trigger_training(
    payload: TrainRequest = TrainRequest(),
):
    """Trigger model training."""
    from ml.train_flood_model import train_all_assets

    results = train_all_assets(horizons=payload.horizons)
    _regenerate_model_metadata()

    return TrainResponse(
        models_trained=len(results),
        results=_json_safe(results),
    )


# ─── Anomaly Detection ──────────────────────────────────────────────────────

_SEVERITY_RANK = {"LOW": 1, "MODERATE": 2, "HIGH": 3}


@router.get("/ml/anomalies/summary", response_model=AnomalySummaryResponse)
def get_anomaly_summary(
    days: int = Query(30, ge=1, le=365),
    session: Session = Depends(get_session),
):
    """Per-asset anomaly rollup over a trailing window (real scoring).

    Must be registered BEFORE /ml/anomalies/{asset_id} so "summary" is not
    swallowed by the int path parameter.
    """
    from ml.models.anomaly_detector import AnomalyDetector

    detector = AnomalyDetector()
    assets = session.query(WaterAsset).order_by(WaterAsset.id).all()

    try:
        histories = detector.score_many(
            session, [a.id for a in assets], days=days
        )
    except Exception as exc:
        logger.warning(f"Anomaly summary scoring failed: {exc}")
        histories = {}

    entries: List[AnomalyAssetSummary] = []
    assets_with_models = 0
    total_anomalies = 0

    for asset in assets:
        entry = AnomalyAssetSummary(
            asset_id=asset.id,
            asset_name=asset.canonical_name,
            asset_type=asset.asset_type or "",
            has_model=False,
        )
        history = histories.get(asset.id)
        if history is None:
            entries.append(entry)
            continue

        art = history["artifact"]
        anomalies = [p for p in history["points"] if p["is_anomaly"]]
        worst = None
        for p in anomalies:
            if worst is None or _SEVERITY_RANK.get(p["severity"], 0) > _SEVERITY_RANK.get(worst, 0):
                worst = p["severity"]
        latest = max(anomalies, key=lambda p: p["observed_at"]) if anomalies else None

        entry.has_model = True
        entry.model_version = art.get("model_version")
        entry.model_status = art.get("model_status")
        entry.trained_at = art.get("trained_at")
        entry.training_samples = art.get("training_samples")
        entry.contamination = art.get("contamination")
        entry.observations_scored = len(history["points"])
        entry.anomaly_count = len(anomalies)
        entry.worst_severity = worst
        entry.latest_anomaly = AnomalyPoint(**latest) if latest else None

        assets_with_models += 1
        total_anomalies += len(anomalies)
        entries.append(entry)

    return AnomalySummaryResponse(
        generated_at=datetime.utcnow().isoformat(),
        window_days=days,
        assets_total=len(assets),
        assets_with_models=assets_with_models,
        total_anomalies=total_anomalies,
        assets=entries,
    )


@router.get("/ml/anomalies/{asset_id}/history", response_model=AnomalyHistoryResponse)
def get_anomaly_history(
    asset_id: int,
    days: int = Query(90, ge=1, le=365),
    session: Session = Depends(get_session),
):
    """Score every observation for an asset over a trailing window."""
    asset = session.get(WaterAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    from ml.models.anomaly_detector import AnomalyDetector

    history = AnomalyDetector().score_history(asset_id, session, days=days)
    if history is None:
        raise HTTPException(status_code=404, detail="No trained anomaly model for this asset")

    art = history["artifact"]
    points = [AnomalyPoint(**p) for p in history["points"]]
    return AnomalyHistoryResponse(
        asset_id=asset_id,
        asset_name=asset.canonical_name,
        model_version=art.get("model_version", ""),
        model_status=art.get("model_status", ""),
        trained_at=art.get("trained_at"),
        training_samples=art.get("training_samples"),
        contamination=art.get("contamination"),
        window_days=days,
        scored_count=len(points),
        anomaly_count=history["anomaly_count"],
        points=points,
    )


@router.get("/ml/anomalies/{asset_id}", response_model=List[AnomalyResponse])
def get_anomalies(
    asset_id: int,
    top_n: int = Query(5, ge=1, le=20),
    session: Session = Depends(get_session),
):
    """Get anomalous observations for an asset."""
    asset = session.get(WaterAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    from ml.models.anomaly_detector import AnomalyDetector

    detector = AnomalyDetector()
    results = detector.predict(
        asset_id=asset_id,
        asset_name=asset.canonical_name,
        session=session,
        top_n=top_n,
    )

    return [
        AnomalyResponse(
            asset_id=r.asset_id,
            asset_name=r.asset_name,
            observed_at=r.observed_at,
            anomaly_score=r.anomaly_score,
            is_anomaly=r.is_anomaly,
            anomaly_features=r.anomaly_features,
            severity=r.severity,
            model_version=r.model_version,
            model_status=r.model_status,
            details=r.details,
        )
        for r in results
    ]


@router.post("/ml/anomalies/train", response_model=AnomalyTrainResponse)
def train_anomaly_detectors(session: Session = Depends(get_session)):
    """Train Isolation Forest anomaly detectors for all assets."""
    from ml.models.anomaly_detector import AnomalyDetector

    detector = AnomalyDetector()
    results = detector.train_all(session)

    return AnomalyTrainResponse(
        models_trained=len(results),
        results=_json_safe(results),
    )


# ─── Flood Classification ────────────────────────────────────────────────────

class FloodClassificationResponse(BaseModel):
    asset_id: int
    asset_name: str
    flood_probability: float
    flood_predicted: bool
    flood_severity: str
    confidence: str
    recommendation: str
    model_available: bool


@router.get("/ml/flood-classification/{asset_id}", response_model=FloodClassificationResponse)
def get_flood_classification(
    asset_id: int,
    horizon: int = Query(7, description="Forecast horizon in days"),
    session: Session = Depends(get_session),
):
    """Get flood probability classification for an asset at a horizon."""
    asset = session.get(WaterAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    from ml.models.flood_classifier import FloodClassifier, classifier_model_path

    model_path = classifier_model_path(asset_id, horizon)

    if not model_path.exists():
        return FloodClassificationResponse(
            asset_id=asset_id,
            asset_name=asset.canonical_name,
            flood_probability=0.0,
            flood_predicted=False,
            flood_severity="NONE",
            confidence="LOW",
            recommendation="No model trained for this asset",
            model_available=False,
        )

    try:
        clf = FloodClassifier.load(asset_id, model_path, horizon)

        from sqlalchemy import text
        from infrastructure.db.engine import engine as sa_engine

        with sa_engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT COALESCE(inflow_cusecs, discharge_cusecs) AS inflow_cusecs,
                           outflow_cusecs, water_level_ft, discharge_cusecs, observed_at
                    FROM (
                        SELECT *,
                               ROW_NUMBER() OVER (
                                   PARTITION BY observed_at::date
                                   ORDER BY COALESCE(source_priority, 99), observed_at DESC
                               ) AS rn
                        FROM aquavision.water_observations
                        WHERE asset_id = :asset_id
                        AND (inflow_cusecs IS NOT NULL OR discharge_cusecs IS NOT NULL)
                    ) ranked
                    WHERE rn = 1
                    ORDER BY observed_at DESC
                    LIMIT 60
                """),
                {"asset_id": asset_id},
            ).mappings().all()

        if not rows:
            raise HTTPException(400, "No observation data available")

        import pandas as pd
        from decimal import Decimal

        df = pd.DataFrame(list(reversed(rows)))
        for col in df.columns:
            if df[col].dtype == object:
                try:
                    df[col] = df[col].apply(lambda x: float(x) if isinstance(x, (Decimal, int)) else x)
                    df[col] = pd.to_numeric(df[col], errors="coerce")
                except Exception:
                    pass

        result = clf.predict(df)

        if "error" in result:
            raise HTTPException(400, result["error"])

        return FloodClassificationResponse(
            asset_id=asset_id,
            asset_name=asset.canonical_name,
            flood_probability=result["flood_probability"],
            flood_predicted=result["flood_predicted"],
            flood_severity=result["flood_severity"],
            confidence=result["confidence"],
            recommendation=result["recommendation"],
            model_available=True,
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Classification failed: {str(e)}")


@router.post("/ml/flood-classification/train")
def train_flood_classifiers():
    """Train flood classifiers for all assets at every served horizon."""
    from ml.models.flood_classifier import train_all_classifiers

    results = []
    for horizon in (7, 14, 30):
        results.extend(train_all_classifiers(horizon=horizon))
    trained = len([r for r in results if "error" not in r])
    _regenerate_model_metadata()

    return {
        "models_trained": trained,
        "results": _json_safe(results),
    }


# ─── Model Performance Endpoint ────────────────────────────────────────────


def _feature_importance(raw) -> dict:
    """{feature: weight}. Classifier metadata stores [[feature, weight], ...]."""
    try:
        items = dict(raw or {}).items()
    except (TypeError, ValueError):
        return {}
    return {k: v for k, v in items if isinstance(v, (int, float)) and abs(v) < float("inf")}


class ModelPerformance(BaseModel):
    asset_id: int
    asset_name: str
    model_type: str
    model_status: str
    trained_at: Optional[str] = None
    saved_at: Optional[str] = None
    samples: Optional[int] = None
    train_samples: Optional[int] = None
    test_samples: Optional[int] = None
    r2: Optional[float] = None
    mae: Optional[float] = None
    rmse: Optional[float] = None
    mape: Optional[float] = None
    accuracy: Optional[float] = None
    auc: Optional[float] = None
    f1: Optional[float] = None
    precision: Optional[float] = None
    recall: Optional[float] = None
    feature_importance: dict = {}
    horizon_days: Optional[int] = None
    model_version: Optional[str] = None
    model_file: str = ""


REGISTRY_TYPE_MAP = {"high_flow": "high_flow_predictor"}


def _lifecycle_status_map():
    """Registry lifecycle status from aquavision.model_versions.

    Returns (exact, by_asset): exact maps (model_type, asset_id, horizon) ->
    status; by_asset maps (model_type, asset_id) -> set of statuses.
    """
    exact: dict = {}
    by_asset: dict = {}
    try:
        from sqlalchemy import text as sql_text
        from infrastructure.db.engine import engine

        with engine.connect() as conn:
            rows = conn.execute(sql_text(
                "SELECT model_type, asset_id, version, status FROM aquavision.model_versions"
            )).mappings().all()
        for row in rows:
            version = str(row["version"] or "")
            horizon = None
            if "-h" in version:
                try:
                    horizon = int(version.rsplit("-h", 1)[1])
                except ValueError:
                    horizon = None
            asset_id = int(row["asset_id"])
            exact[(row["model_type"], asset_id, horizon)] = row["status"]
            by_asset.setdefault((row["model_type"], asset_id), set()).add(row["status"])
    except Exception as exc:
        logger.warning(f"model_versions registry lookup failed: {exc}")
    return exact, by_asset


def _resolve_model_status(exact, by_asset, model_type, asset_id, horizon, fallback):
    reg_type = REGISTRY_TYPE_MAP.get(model_type, model_type)
    if horizon is not None:
        status = exact.get((reg_type, int(asset_id), int(horizon)))
        if status:
            return status
    elif reg_type:
        statuses = by_asset.get((reg_type, int(asset_id)))
        if statuses and len(statuses) == 1:
            return next(iter(statuses))
    return fallback


@router.get("/ml/model-performance", response_model=List[ModelPerformance])
def get_model_performance():
    """Read model performance from the single canonical metadata file."""
    import json
    from pathlib import Path

    metadata_path = Path(__file__).parent.parent / "data" / "models" / "model_metadata.json"
    if not metadata_path.exists():
        return []

    with open(metadata_path) as f:
        raw = json.load(f)

    exact_status, by_asset_status = _lifecycle_status_map()

    def build(item: dict) -> ModelPerformance:
        try:
            asset_id = int(item.get("asset_id"))
        except (TypeError, ValueError):
            return None
        model_type = item.get("model_type") or "model"
        try:
            raw_h = item.get("horizon") or item.get("horizon_days")
            horizon = int(raw_h) if raw_h is not None else None
        except (TypeError, ValueError):
            horizon = None
        fallback = item.get("model_status") or item.get("status") or "UNKNOWN"
        status = _resolve_model_status(
            exact_status, by_asset_status, model_type, asset_id, horizon, fallback
        )
        fi = _feature_importance(item.get("feature_importance") or item.get("top_features"))
        return ModelPerformance(
            asset_id=asset_id,
            asset_name=item.get("asset_name") or f"Asset {asset_id}",
            model_type=model_type,
            model_status=status,
            trained_at=item.get("trained_at"),
            saved_at=item.get("saved_at"),
            samples=item.get("samples"),
            train_samples=item.get("train_samples"),
            test_samples=item.get("test_samples"),
            r2=_opt_float(item.get("r2")),
            mae=_opt_float(item.get("mae")),
            rmse=_opt_float(item.get("rmse")),
            mape=_opt_float(item.get("mape")),
            accuracy=_opt_float(item.get("accuracy")),
            auc=_opt_float(item.get("auc")),
            f1=_opt_float(item.get("f1")),
            precision=_opt_float(item.get("precision")),
            recall=_opt_float(item.get("recall")),
            feature_importance=fi,
            horizon_days=horizon,
            model_version=item.get("model_version") or (raw.get("model_version") if isinstance(raw, dict) else None),
            model_file=item.get("model_file", ""),
        )

    results: List[ModelPerformance] = []
    if isinstance(raw, list):
        for item in raw:
            built = build(item)
            if built is not None:
                results.append(built)
        return results

    for aid, asset in (raw.get("assets") or {}).items():
        raw_aid = asset.get("asset_id")
        if raw_aid is None:
            try:
                asset_id = int(aid)
            except (TypeError, ValueError):
                continue
        else:
            try:
                asset_id = int(raw_aid)
            except (TypeError, ValueError):
                continue
        asset_name = asset.get("asset_name") or f"Asset {asset_id}"
        for key, m in (asset.get("models") or {}).items():
            entry = dict(m)
            if "model_type" not in entry:
                tail, _, suffix = key.rpartition("_")
                entry["model_type"] = tail if suffix.isdigit() else key
            entry["asset_id"] = asset_id
            entry["asset_name"] = asset_name
            built = build(entry)
            if built is not None:
                results.append(built)
    return results


def _opt_float(v):
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None
