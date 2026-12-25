"""
AquaVision ML API Router - Model management, training, and validation endpoints.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel

logger = logging.getLogger("aquavision.ml_api")

router = APIRouter(prefix="/ml", tags=["ml"])

_BASE_DIR = Path(os.environ.get("AQUAVISION_BASE_DIR", "/app"))
MODEL_METADATA_PATH = _BASE_DIR / "data" / "models" / "model_metadata.json"


# ── Response models ──────────────────────────────────────────────────────────

class ModelMetadataResponse(BaseModel):
    generated_at: str
    model_version: str
    features_enriched: bool
    weather_features: bool
    log_transform: bool
    smote_classifier: bool
    assets: dict


class TrainAllResponse(BaseModel):
    status: str
    message: str
    started_at: str


class ValidateAllResponse(BaseModel):
    status: str
    message: str
    started_at: str


class ValidationReport(BaseModel):
    asset_id: int
    model_type: str
    model_version: str
    horizon: int
    metrics: dict
    data_info: dict
    recommendation: str
    reasons: list
    fold_details: list
    validated_at: str


# ── Background tasks ─────────────────────────────────────────────────────────

def _run_retrain():
    """Run batch retrain in a subprocess."""
    try:
        result = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0,'/app'); from scripts.retrain_all_models import main; main()"],
            capture_output=True, text=True, timeout=3600, cwd="/app"
        )
        logger.info(f"Retrain completed: {result.stdout[-500:] if result.stdout else 'no output'}")
        if result.returncode != 0:
            logger.error(f"Retrain failed: {result.stderr[-500:] if result.stderr else 'no error output'}")
    except Exception as e:
        logger.error(f"Retrain exception: {e}")


def _run_validation():
    """Run batch validation in a subprocess."""
    import time
    for attempt in range(1, 4):
        try:
            result = subprocess.run(
                [sys.executable, "-c",
                 "import sys; sys.path.insert(0,'/app'); from scripts.validate_all_models import main; main()"],
                capture_output=True, text=True, timeout=3600, cwd="/app"
            )
            logger.info(f"Validation completed: {result.stdout[-500:] if result.stdout else 'no output'}")
            if result.returncode == 0:
                return
            logger.error(f"Validation failed (attempt {attempt}/3): {result.stderr[-500:] if result.stderr else 'no error output'}")
        except Exception as e:
            logger.error(f"Validation exception (attempt {attempt}/3): {e}")
        if attempt < 3:
            time.sleep(15)


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/model-metadata", response_model=ModelMetadataResponse)
def get_model_metadata():
    """Get consolidated model metadata for all trained models."""
    if MODEL_METADATA_PATH.exists():
        with open(MODEL_METADATA_PATH) as f:
            data = json.load(f)
        return ModelMetadataResponse(**data)

    # Fallback: generate from model files
    model_dir = _BASE_DIR / "models" / "flood_xgb"
    assets = {}
    for f in model_dir.glob("[0-9]*_[0-9]*.joblib"):
        parts = f.stem.split("_")
        if len(parts) < 2:
            continue
        aid = int(parts[0])
        horizon = int(parts[1])
        is_highflow = len(parts) > 2 and parts[2] == "hf"

        if aid not in assets:
            assets[aid] = {"asset_id": aid, "models": {}}

        key = f"{'high_flow' if is_highflow else 'flood_predictor'}_{horizon}"
        assets[aid]["models"][key] = {
            "status": "TRAINED",
            "horizon": horizon,
            "model_type": "high_flow" if is_highflow else "flood_predictor",
            "file": f.name,
        }

    return ModelMetadataResponse(
        generated_at=datetime.utcnow().isoformat(),
        model_version="xgb-flood-v1.2",
        features_enriched=True,
        weather_features=True,
        log_transform=True,
        smote_classifier=True,
        assets=assets,
    )


@router.post("/train-all", response_model=TrainAllResponse)
def train_all(background_tasks: BackgroundTasks):
    """Trigger batch retrain for all assets (runs in background)."""
    background_tasks.add_task(_run_retrain)
    return TrainAllResponse(
        status="started",
        message="Batch retrain started in background. Check /ml/model-metadata for results.",
        started_at=datetime.utcnow().isoformat(),
    )


@router.post("/validate-all", response_model=ValidateAllResponse)
def validate_all(background_tasks: BackgroundTasks):
    """Trigger batch validation for all models (runs in background)."""
    background_tasks.add_task(_run_validation)
    return ValidateAllResponse(
        status="started",
        message="Batch validation started in background.",
        started_at=datetime.utcnow().isoformat(),
    )


@router.get("/validation-reports")
def get_validation_reports(
    asset_id: Optional[int] = Query(None, description="Filter by asset ID"),
    model_type: Optional[str] = Query(None, description="Filter by model type"),
    limit: int = Query(50, ge=1, le=200),
):
    """Get recent validation reports."""
    from infrastructure.db.engine import engine
    from sqlalchemy import text

    query = """
        SELECT asset_id, model_type, model_version, horizon, metrics,
               data_info, recommendation, reasons, fold_details,
               validated_at::text as validated_at
        FROM aquavision.validation_reports
        WHERE 1=1
    """
    params = {}

    if asset_id is not None:
        query += " AND asset_id = :asset_id"
        params["asset_id"] = asset_id
    if model_type:
        query += " AND model_type = :model_type"
        params["model_type"] = model_type

    query += " ORDER BY validated_at DESC LIMIT :limit"
    params["limit"] = limit

    with engine.connect() as conn:
        rows = conn.execute(text(query), params).mappings().all()

    results = []
    for row in rows:
        r = dict(row)
        if isinstance(r.get("metrics"), str):
            r["metrics"] = json.loads(r["metrics"])
        if isinstance(r.get("data_info"), str):
            r["data_info"] = json.loads(r["data_info"])
        if isinstance(r.get("reasons"), str):
            r["reasons"] = json.loads(r["reasons"])
        if isinstance(r.get("fold_details"), str):
            r["fold_details"] = json.loads(r["fold_details"])
        results.append(r)

    return {"count": len(results), "reports": results}


@router.get("/model-status")
def get_model_status():
    """Get quick summary of all model files on disk."""
    model_dir = _BASE_DIR / "models" / "flood_xgb"
    classifier_dir = _BASE_DIR / "data" / "models"

    flood_models = {}
    hf_models = {}
    classifiers = {}

    for f in sorted(model_dir.glob("[0-9]*_[0-9]*.joblib")):
        parts = f.stem.split("_")
        if len(parts) < 2:
            continue
        aid = int(parts[0])
        horizon = int(parts[1])
        is_hf = len(parts) > 2 and parts[2] == "hf"

        entry = {"file": f.name, "size_kb": round(f.stat().st_size / 1024, 1)}

        if is_hf:
            hf_models.setdefault(aid, []).append({f"horizon_{horizon}": entry})
        else:
            flood_models.setdefault(aid, []).append({f"horizon_{horizon}": entry})

    for f in sorted(classifier_dir.glob("flood_classifier_asset_[0-9]*.pkl")):
        parts = f.stem.split("_")
        aid = int(parts[-1])
        classifiers[aid] = {"file": f.name, "size_kb": round(f.stat().st_size / 1024, 1)}

    return {
        "flood_predictors": flood_models,
        "high_flow_predictors": hf_models,
        "classifiers": classifiers,
        "total_files": len(list(model_dir.glob("*.joblib"))) + len(list(classifier_dir.glob("*.pkl"))),
    }


# ─── Backfill Inflow ───────────────────────────────────────────────────────

@router.post("/backfill-inflow")
def backfill_inflow(asset_id: Optional[int] = None, dry_run: bool = False):
    """Estimate and fill missing inflow using physics-based methods."""
    import subprocess
    cmd = [
        sys.executable, "-c",
        f"import sys; sys.path.insert(0, '{_BASE_DIR}'); "
        f"from scripts.backfill_inflow import backfill_all_assets; "
        f"from infrastructure.db.engine import SessionLocal; "
        f"db = SessionLocal(); "
        f"r = backfill_all_assets(db, dry_run={'True' if dry_run else 'False'}); "
        f"print(r)"
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=str(_BASE_DIR))
    return {"stdout": result.stdout, "stderr": result.stderr, "returncode": result.returncode}


# ─── Run Predictions ───────────────────────────────────────────────────────

@router.post("/run-predictions")
def run_predictions():
    """Run prediction pipeline: predict → store → alert for all assets."""
    from infrastructure.thresholds.engine import run_prediction_pipeline
    result = run_prediction_pipeline()
    return result
