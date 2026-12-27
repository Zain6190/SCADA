"""Forecast ledger: write down what was predicted, compare it with what happened.

- `issue_forecasts` stores the number the dashboard shows, once per asset,
  horizon and day. The table refuses UPDATE and DELETE.
- Scores are never stored. They are read by joining each forecast with the
  official reading of its exact target day, so none can be skipped silently and
  a corrected reading corrects its score.

Two series, never mixed:
  dashboard  the ledger
  xgboost    the XGBoost runs in water_asset_forecasts, first run of each day.
             For the barrages that model learned GloFAS river discharge, while
             the actual is the official IRSA flow.
Backtests (prediction_errors 'holdout%') are in neither.
"""
from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import text

logger = logging.getLogger(__name__)

PKT = ZoneInfo("Asia/Karachi")
HORIZONS = (3, 7, 14)
SERIES = ("dashboard", "xgboost")
MIN_FOR_VERDICT = 14  # same as reliability.MIN_FOR_VALIDATED
MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "flood_xgb"

SCORED, PENDING, AWAITING = "SCORED", "PENDING", "AWAITING_READING"

# How prediction_v2 produced its interval tells which method made the number.
_METHOD_BY_CI = {"persistence_band": "persistence", "physics_band": "physics_routing",
                 "blend_band": "blend"}


def pkt_today() -> date:
    return datetime.now(timezone.utc).astimezone(PKT).date()


@lru_cache(maxsize=256)
def _file_hash(path: str, mtime: float) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]


def model_fingerprint(asset_id: int, horizon: int) -> str:
    """'xgb_1_3d@<hash>': a retrained model must not inherit the old one's score."""
    name = f"xgb_{asset_id}_{horizon}d"
    path = MODEL_DIR / f"{asset_id}_{horizon}.joblib"
    if not path.exists():
        return name
    return f"{name}@{_file_hash(str(path), path.stat().st_mtime)}"


def _ledger_row(asset_id: int, horizon: int, forecast, observation: dict,
                ml_target: Optional[str], issued_on: date) -> Optional[dict]:
    """One ledger row from a displayed forecast (pure), or None if it has no number."""
    from ml.targets import flow_baseline_cusecs

    d = forecast.discharge
    method = _METHOD_BY_CI.get(d.ci_method) or ("xgboost" if ml_target else "persistence")
    target_field = "outflow" if ml_target == "outflow" else "flow"
    baseline = flow_baseline_cusecs(observation, "outflow" if target_field == "outflow" else None)
    if not d.value_cusecs or baseline <= 0:
        return None
    return {
        "asset_id": asset_id,
        "horizon": horizon,
        "issued_on": issued_on,
        "target_date": issued_on + timedelta(days=horizon),
        "target_field": target_field,
        "method": method,
        "model_version": model_fingerprint(asset_id, horizon) if method in ("xgboost", "blend") else method,
        "predicted": d.value_cusecs,
        "lower": d.confidence_lower_cusecs,
        "upper": d.confidence_upper_cusecs,
        "baseline": baseline,
        "input_observed_on": observation["observed_at"].astimezone(timezone.utc).date(),
    }


def issue_forecasts(session, today: Optional[date] = None) -> Dict[str, int]:
    """Store today's displayed forecasts. Safe to repeat: the first one stays."""
    from infrastructure.db.models import WaterAsset
    from ml.models.prediction_v2 import AquaVisionPredictionModel

    today = today or pkt_today()
    done = dict(session.execute(
        text("SELECT asset_id, count(*) FROM aquavision.forecast_ledger "
             "WHERE issued_on = :d GROUP BY asset_id"), {"d": today}).all())
    assets = [(a.id, a.canonical_name, a.asset_type or "barrage")
              for a in session.query(WaterAsset).filter(WaterAsset.is_active.is_(True))]
    result = {"stored": 0, "already_stored": 0, "no_forecast": 0, "failed": 0}
    for asset_id, name, asset_type in assets:
        if done.get(asset_id, 0) >= len(HORIZONS):
            result["already_stored"] += len(HORIZONS)
            continue
        try:
            model = AquaVisionPredictionModel(session=session)
            observation = model._get_current_observation(asset_id)
            if observation is None:
                result["no_forecast"] += len(HORIZONS)
                continue
            shown = model.predict(asset_id, name, asset_type, list(HORIZONS)).predictions
            for h in HORIZONS:
                forecast = shown.get(f"{h}_day")
                row = forecast and _ledger_row(
                    asset_id, h, forecast, observation, model._ml_target_fields.get(asset_id), today)
                if not row:
                    result["no_forecast"] += 1
                    continue
                stored = session.execute(text("""
                    INSERT INTO aquavision.forecast_ledger
                        (asset_id, horizon_days, issued_on, target_date, target_field, method,
                         model_version, predicted_cusecs, lower_cusecs, upper_cusecs,
                         baseline_cusecs, input_observed_on)
                    VALUES (:asset_id, :horizon, :issued_on, :target_date, :target_field, :method,
                            :model_version, :predicted, :lower, :upper, :baseline, :input_observed_on)
                    ON CONFLICT (asset_id, horizon_days, issued_on) DO NOTHING
                """), row).rowcount
                result["stored" if stored else "already_stored"] += 1
            session.commit()
        except Exception as exc:
            session.rollback()
            result["failed"] += len(HORIZONS)
            logger.warning("Forecast ledger: asset %s not stored: %s", asset_id, exc)
    logger.info("Forecast ledger for %s: %s", today, result)
    return result


def _verification_sql() -> str:
    from infrastructure.thresholds.engine import official_observation_sql

    return f"""
    WITH obs AS (
        SELECT DISTINCT ON (asset_id, (observed_at AT TIME ZONE 'UTC')::date)
               asset_id, (observed_at AT TIME ZONE 'UTC')::date AS day,
               COALESCE(NULLIF(discharge_cusecs, 0), NULLIF(inflow_cusecs, 0), outflow_cusecs)::float8 AS flow,
               outflow_cusecs::float8 AS outflow
        FROM aquavision.water_observations
        WHERE {official_observation_sql()}
          AND observed_at >= CAST(:since AS date) - 30
          AND COALESCE(discharge_cusecs, inflow_cusecs, outflow_cusecs) IS NOT NULL
        ORDER BY asset_id, (observed_at AT TIME ZONE 'UTC')::date, observed_at DESC, id DESC
    ), xgb AS (
        SELECT DISTINCT ON (asset_id, model_version, (generated_at AT TIME ZONE 'Asia/Karachi')::date)
               asset_id, split_part(split_part(model_version, '_', 3), 'd', 1)::int AS horizon,
               (generated_at AT TIME ZONE 'Asia/Karachi')::date AS issued_on,
               CASE WHEN predicted_outflow IS NOT NULL THEN 'outflow' ELSE 'flow' END AS target_field,
               model_version,
               COALESCE(predicted_outflow, predicted_discharge, predicted_inflow)::float8 AS predicted
        FROM aquavision.water_asset_forecasts
        WHERE model_version ~ '^xgb_[0-9]+_(3|7|14)d$'
          AND generated_at >= CAST(:since AS date)
        ORDER BY asset_id, model_version, (generated_at AT TIME ZONE 'Asia/Karachi')::date, generated_at
    ), issued AS (
        SELECT 'dashboard' AS series, asset_id, horizon_days AS horizon, issued_on, target_date,
               target_field, method, model_version, predicted_cusecs AS predicted,
               lower_cusecs AS lower, upper_cusecs AS upper, baseline_cusecs AS baseline
        FROM aquavision.forecast_ledger
        WHERE issued_on >= :since
        UNION ALL
        SELECT 'xgboost', x.asset_id, x.horizon, x.issued_on, x.issued_on + x.horizon,
               x.target_field, 'xgboost', x.model_version, x.predicted, NULL, NULL,
               (SELECT CASE WHEN x.target_field = 'outflow' THEN o.outflow ELSE o.flow END
                FROM obs o WHERE o.asset_id = x.asset_id AND o.day <= x.issued_on
                ORDER BY o.day DESC LIMIT 1)
        FROM xgb x WHERE x.predicted IS NOT NULL
    )
    SELECT i.*, a.canonical_name AS asset_name,
           CASE WHEN i.target_field = 'outflow' THEN o.outflow ELSE o.flow END AS actual
    FROM issued i
    JOIN aquavision.water_assets a ON a.id = i.asset_id
    LEFT JOIN obs o ON o.asset_id = i.asset_id AND o.day = i.target_date
    WHERE i.series = :series AND (CAST(:asset_id AS bigint) IS NULL OR i.asset_id = :asset_id)
    ORDER BY i.asset_id, i.horizon, i.target_date
    """


def verify(session, series: str = "dashboard", asset_id: Optional[int] = None,
           days: int = 120, today: Optional[date] = None) -> List[dict]:
    """Every stored forecast of one series with its actual reading and status."""
    today = today or pkt_today()
    rows = session.execute(text(_verification_sql()), {
        "series": series, "asset_id": asset_id, "since": today - timedelta(days=days),
    }).mappings().all()
    return [with_score(dict(r), today) for r in rows]


def with_score(row: dict, today: date) -> dict:
    actual = row["actual"]
    if actual is not None:
        row["status"] = SCORED
        row["error"] = row["predicted"] - actual
        row["baseline_error"] = None if row["baseline"] is None else row["baseline"] - actual
    else:
        row["status"] = PENDING if row["target_date"] >= today else AWAITING
        row["error"] = row["baseline_error"] = None
    return row


def _mean(values) -> Optional[float]:
    values = list(values)
    return sum(values) / len(values) if values else None


def summarise(rows: List[dict]) -> List[dict]:
    """Per asset and horizon: error of the forecast beside the error of 'no change'."""
    groups: Dict[tuple, List[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["asset_id"], r["horizon"])].append(r)
    out = []
    for (asset_id, horizon), group in sorted(groups.items()):
        scored = [r for r in group if r["status"] == SCORED]
        # Both methods are judged on the same days.
        paired = [r for r in scored if r["baseline_error"] is not None]
        mae = _mean(abs(r["error"]) for r in paired)
        base = _mean(abs(r["baseline_error"]) for r in paired)
        # Forecasts that are persistence themselves cannot beat or lose to it.
        same = bool(paired) and all(abs(r["predicted"] - r["baseline"]) < 1 for r in paired)
        if len(paired) < MIN_FOR_VERDICT:
            verdict = "TOO_FEW"
        elif same or mae == base:
            verdict = "SAME"
        else:
            verdict = "BETTER" if mae < base else "WORSE"
        banded = [r for r in scored if r["lower"] is not None and r["upper"] is not None]
        out.append({
            "asset_id": asset_id,
            "asset_name": group[0]["asset_name"],
            "horizon": horizon,
            "scored": len(scored),
            "pending": sum(r["status"] == PENDING for r in group),
            "awaiting": sum(r["status"] == AWAITING for r in group),
            "mae_cusecs": mae,
            "baseline_mae_cusecs": base,
            "bias_cusecs": _mean(r["error"] for r in scored),
            "mape_pct": _mean(abs(r["error"]) / r["actual"] * 100 for r in scored if r["actual"] > 0),
            "band_hit_rate": _mean(r["lower"] <= r["actual"] <= r["upper"] for r in banded),
            "verdict": verdict,
            "last_scored": max((r["target_date"] for r in scored), default=None),
        })
    return out
