"""
scripts/retrain_all_models.py
AquaVision - Batch retrain all FloodPredictor + FloodClassifier models.

Retrains for all active water assets with sufficient observations.
Uses enriched features (weather forecasts, log-transform, SMOTE).

Usage:
    python -m scripts.retrain_all_models   (run from services/aquavision-service)
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("retrain_all")

# Same policy as ml/train_flood_model.py: every real observation since 2022,
# nothing synthetic. The weekly run used 3 years with synthetic rows included.
TRAIN_START = datetime(2022, 1, 1)
REAL_ONLY = True

MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "flood_xgb"
CLASSIFIER_DIR = Path(__file__).resolve().parent.parent / "data" / "models"


def get_db():
    from infrastructure.db.engine import engine
    return engine


def get_active_assets():
    """Get all active assets with observations, including REAL observation count."""
    engine = get_db()
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT wa.id, wa.canonical_name, wa.asset_type,
                   COUNT(wo.id) as obs_count,
                   COUNT(wo.id) FILTER (WHERE wo.data_origin = 'REAL') as real_count
            FROM aquavision.water_assets wa
            LEFT JOIN aquavision.water_observations wo ON wo.asset_id = wa.id
            WHERE wa.is_active = true
            GROUP BY wa.id, wa.canonical_name, wa.asset_type
            HAVING COUNT(wo.id) >= 30
            ORDER BY wa.id
        """)).mappings().all()
    return [dict(r) for r in rows]


def train_flood_predictor(asset_id: int, asset_name: str, horizons=[3, 7, 14, 30]):
    """Train FloodPredictor for an asset across all horizons."""
    from sqlalchemy.orm import Session
    from infrastructure.db.engine import SessionLocal
    from ml.features.feature_engineering import FloodFeatureBuilder
    from ml.models.flood_predictor import FloodPredictor

    results = []
    predictor = FloodPredictor()

    with SessionLocal() as session:
        builder = FloodFeatureBuilder(session)

        # Concrete per-asset target (ml/targets.py is the single source of truth):
        #   1,2 (Tarbela, Mangla): outflow  — reservoir release; discharge column
        #        is empty and storage_volume is empty so mass-balance dS/dt is
        #        impossible; outflow IS the reservoir's discharge.
        #   9,10 (Kabul, Chenab):  discharge — direct flow observations.
        #   3-8,11 (barrages):     inflow fallback; inference uses physics routing.
        from ml.targets import resolve_target_field
        target_field = resolve_target_field(session, asset_id)
        logger.info(f"Asset {asset_name}: target_field='{target_field}'")

        for horizon in horizons:
            end_date = datetime.utcnow()
            start_date = TRAIN_START

            X, y, feature_names, weights = builder.build_training_table(
                asset_id=asset_id,
                start_date=start_date,
                end_date=end_date,
                forecast_horizon=horizon,
                real_only=REAL_ONLY,
                target_field=target_field,
                source_priority=True,
            )

            if len(X) < 10:
                logger.warning(f"Asset {asset_name} horizon {horizon}d: insufficient data ({len(X)} samples)")
                results.append({
                    "asset_id": asset_id, "asset_name": asset_name,
                    "horizon": horizon, "status": "SKIPPED", "reason": "insufficient_data"
                })
                continue

            metrics = predictor.train(
                asset_id=asset_id, X=X, y=y,
                feature_names=feature_names, horizon=horizon,
                sample_weights=weights,
                target_field=target_field,  # NEW: pass target field
            )

            if "error" not in metrics:
                logger.info(f"Asset {asset_name} horizon {horizon}d: MAE={metrics.get('mae', 0):.2f}, R2={metrics.get('r2', 0):.4f}")
                results.append({
                    "asset_id": asset_id, "asset_name": asset_name,
                    "horizon": horizon, "status": "SUCCESS", **metrics
                })
            else:
                logger.warning(f"Asset {asset_name} horizon {horizon}d: {metrics['error']}")
                results.append({
                    "asset_id": asset_id, "asset_name": asset_name,
                    "horizon": horizon, "status": "FAILED", **metrics
                })

    return results


def train_highflow_predictor(asset_id: int, asset_name: str, horizons=[7, 14, 30]):
    """Train HighFlowPredictor for an asset across all horizons."""
    from sqlalchemy.orm import Session
    from infrastructure.db.engine import SessionLocal
    from ml.features.feature_engineering import FloodFeatureBuilder
    from ml.models.flood_predictor import HighFlowPredictor

    results = []
    predictor = HighFlowPredictor()

    with SessionLocal() as session:
        builder = FloodFeatureBuilder(session)

        # Same concrete target map as FloodPredictor — never 'auto'.
        from ml.targets import resolve_target_field
        target_field = resolve_target_field(session, asset_id)

        for horizon in horizons:
            end_date = datetime.utcnow()
            start_date = TRAIN_START

            X, y, feature_names, weights = builder.build_training_table(
                asset_id=asset_id,
                start_date=start_date,
                end_date=end_date,
                forecast_horizon=horizon,
                real_only=REAL_ONLY,
                target_field=target_field,
                source_priority=True,
            )

            if len(X) < 15:
                results.append({
                    "asset_id": asset_id, "asset_name": asset_name,
                    "horizon": horizon, "status": "SKIPPED", "reason": "insufficient_data"
                })
                continue

            metrics = predictor.train(
                asset_id=asset_id, X=X, y=y,
                feature_names=feature_names, horizon=horizon,
                sample_weights=weights,
                target_field=target_field,
            )

            if "error" not in metrics:
                logger.info(f"Asset {asset_name} horizon {horizon}d HIGH-FLOW: MAE={metrics.get('mae', 0):.2f}, R2={metrics.get('r2', 0):.4f}")
                results.append({
                    "asset_id": asset_id, "asset_name": asset_name,
                    "horizon": horizon, "model_type": "high_flow",
                    "status": "SUCCESS", **metrics
                })
            else:
                results.append({
                    "asset_id": asset_id, "asset_name": asset_name,
                    "horizon": horizon, "model_type": "high_flow",
                    "status": "SKIPPED", **metrics
                })

    return results


def train_flood_classifier(asset_id: int, asset_name: str, horizons=(7, 14, 30)):
    """Train FloodClassifier for an asset across all served horizons."""
    from sqlalchemy.orm import Session
    from infrastructure.db.engine import SessionLocal
    from ml.models.flood_classifier import FloodClassifier, classifier_model_path

    with SessionLocal() as session:
        rows = session.execute(text("""
            SELECT wo.observed_at,
                   COALESCE(wo.inflow_cusecs, wo.discharge_cusecs) as inflow_cusecs,
                   wo.outflow_cusecs, wo.water_level_ft, wo.discharge_cusecs,
                   (SELECT f.flood_status
                      FROM aquavision.water_ffd_observations f
                     WHERE f.asset_id = wo.asset_id
                       AND f.observed_at = wo.observed_at::date
                     ORDER BY f.id DESC LIMIT 1) AS flood_status
            FROM aquavision.water_observations wo
            WHERE wo.asset_id = :asset_id
            AND COALESCE(wo.source_authority, '') <> 'SOFT_OT'
            AND UPPER(COALESCE(wo.data_origin, 'REAL')) IN ('REAL', 'REANALYSIS')
            AND (wo.inflow_cusecs IS NOT NULL OR wo.discharge_cusecs IS NOT NULL)
            ORDER BY wo.observed_at
        """), {"asset_id": asset_id}).mappings().all()

        if len(rows) < 200:
            return [{
                "asset": asset_name, "asset_id": asset_id, "model_type": "flood_classifier",
                "horizon": horizon, "status": "SKIPPED", "reason": "insufficient_data",
            } for horizon in horizons]

        df = pd.DataFrame(rows)
        from decimal import Decimal
        for col in df.columns:
            if col == "flood_status":
                continue
            if df[col].dtype == object:
                try:
                    df[col] = df[col].apply(lambda x: float(x) if isinstance(x, (Decimal, int)) else x)
                    df[col] = pd.to_numeric(df[col], errors="coerce")
                except Exception:
                    pass

        results = []
        for horizon in horizons:
            clf = FloodClassifier(asset_id, asset_name)
            metrics = clf.train(df, horizon=horizon)

            if "error" not in metrics:
                clf.save()
                logger.info(f"Classifier {asset_name} h{horizon}: accuracy={metrics.get('accuracy', 0):.3f}, f1={metrics.get('f1', 0):.3f}")
                results.append({"asset": asset_name, "asset_id": asset_id, "model_type": "flood_classifier",
                                "horizon": horizon, "model_file": classifier_model_path(asset_id, horizon).name,
                                "status": "SUCCESS", **metrics})
            else:
                results.append({"asset": asset_name, "asset_id": asset_id, "model_type": "flood_classifier",
                                "horizon": horizon, "status": "FAILED", **metrics})
        return results


def generate_model_metadata(all_results: list) -> dict:
    """Generate consolidated model metadata."""
    metadata = {
        "generated_at": datetime.utcnow().isoformat(),
        "model_version": "xgb-flood-v1.2",
        "features_enriched": True,
        "weather_features": True,
        "log_transform": True,
        "smote_classifier": True,
        "assets": {},
    }

    for r in all_results:
        aid = r.get("asset_id")
        if aid is None:
            continue
        if aid not in metadata["assets"]:
            metadata["assets"][aid] = {
                "asset_id": aid,
                "asset_name": r.get("asset_name", ""),
                "models": {},
            }

        model_type = r.get("model_type", "flood_predictor")
        horizon = r.get("horizon")
        key = f"{model_type}_{horizon}" if horizon else model_type

        metadata["assets"][aid]["models"][key] = {
            "status": r.get("status", "UNKNOWN"),
            "horizon": horizon,
            "model_type": model_type,
            "mae": r.get("mae"),
            "rmse": r.get("rmse"),
            "r2": r.get("r2"),
            "mape": r.get("mape"),
            "accuracy": r.get("accuracy"),
            "auc": r.get("auc"),
            "f1": r.get("f1"),
            "precision": r.get("precision"),
            "recall": r.get("recall"),
            "train_samples": r.get("train_samples"),
            "test_samples": r.get("test_samples"),
            "top_features": r.get("top_features"),
            "trained_at": r.get("trained_at"),
            "model_file": r.get("model_file", ""),
            "model_version": r.get("model_version"),
        }

    return metadata


def _preserve_untrained_models(metadata: dict) -> None:
    """Carry forward model types this run does not train (e.g. anomaly detectors)."""
    metadata_path = CLASSIFIER_DIR / "model_metadata.json"
    if not metadata_path.exists():
        return
    try:
        with open(metadata_path) as fh:
            previous = json.load(fh)
    except Exception as exc:
        logger.warning(f"Could not read existing model metadata: {exc}")
        return
    for prev_aid, prev_asset in (previous.get("assets") or {}).items():
        try:
            norm_aid = int(prev_aid)
        except (TypeError, ValueError):
            continue
        target = metadata["assets"].setdefault(norm_aid, {
            "asset_id": norm_aid,
            "asset_name": prev_asset.get("asset_name", ""),
            "models": {},
        })
        for prev_key, prev_model in (prev_asset.get("models") or {}).items():
            if prev_model.get("model_type") == "anomaly_detector" and prev_key not in target["models"]:
                target["models"][prev_key] = prev_model


def main():
    logger.info("=" * 60)
    logger.info("STARTING BATCH RETRAIN - All Assets")
    logger.info("=" * 60)

    assets = get_active_assets()
    logger.info(f"Found {len(assets)} active assets with sufficient data")

    all_results = []

    for asset in assets:
        aid = asset["id"]
        name = asset["canonical_name"]
        obs_count = asset["obs_count"]
        real_count = asset.get("real_count", 0) or 0

        # Gate: require at least 30 REAL observations for meaningful training
        if real_count < 30:
            logger.warning(f"Skipping {name}: only {real_count} REAL observations (need 30)")
            all_results.append({
                "asset_id": aid, "asset_name": name,
                "horizon": 7, "status": "SKIPPED",
                "reason": f"insufficient_real_data: {real_count}/30 REAL observations"
            })
            continue

        logger.info(f"\n--- Training {name} (ID={aid}, total={obs_count}, real={real_count}) ---")

        # FloodPredictor (7d, 14d, 30d)
        results = train_flood_predictor(aid, name)
        all_results.extend(results)

        # HighFlowPredictor (7d, 14d, 30d)
        hf_results = train_highflow_predictor(aid, name)
        all_results.extend(hf_results)

        # FloodClassifier (7d, 14d, 30d)
        clf_results = train_flood_classifier(aid, name)
        all_results.extend(clf_results)

    # Generate metadata
    metadata = generate_model_metadata(all_results)
    _preserve_untrained_models(metadata)
    metadata_path = CLASSIFIER_DIR / "model_metadata.json"
    with open(metadata_path, "w") as f:
        json.dump(metadata, f, indent=2, default=str)
    logger.info(f"\nModel metadata written to {metadata_path}")

    # Summary
    success = sum(1 for r in all_results if r.get("status") == "SUCCESS")
    skipped = sum(1 for r in all_results if r.get("status") == "SKIPPED")
    failed = sum(1 for r in all_results if r.get("status") == "FAILED")

    logger.info(f"\n{'=' * 60}")
    logger.info(f"RETRAIN COMPLETE: {success} success, {skipped} skipped, {failed} failed")
    logger.info(f"{'=' * 60}")

    return all_results


if __name__ == "__main__":
    main()
