"""
Score expired flood probabilities against what happened.

Run daily (scheduler job_compute_accuracy). Flow forecasts are verified by
ml.forecast_ledger instead.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

logger = logging.getLogger("aquavision.compute_accuracy")


def _horizon_days(generated_at, target_time) -> int:
    delta = target_time - generated_at
    return max(1, int(round(delta.total_seconds() / 86400)))


FLOOD_CLASSIFIER_VERSION = "flood_classifier_h7"
FLOOD_LABEL_STATUSES = ("HIGH", "VERY_HIGH", "EXCEPTIONALLY_HIGH")


def _flood_outcome(db_session, asset_id: int, target_time):
    """0/1 flood outcome at target_time.

    FFD bulletin first (authoritative label); otherwise inflow above the
    trailing 90-day REAL p90 — the same percentile idea the classifier's
    training labels use when flood_status is absent.
    """
    ffd = db_session.execute(
        text("""
            SELECT flood_status FROM aquavision.water_ffd_observations
            WHERE asset_id = :asset_id
              AND observed_at BETWEEN :start AND :end
            ORDER BY ABS(extract(epoch FROM (observed_at - :target))) ASC
            LIMIT 1
        """),
        {
            "asset_id": asset_id,
            "start": target_time - timedelta(days=1),
            "end": target_time + timedelta(days=1),
            "target": target_time,
        },
    ).scalar()
    if ffd:
        return 1 if str(ffd).upper() in FLOOD_LABEL_STATUSES else 0

    p90 = db_session.execute(
        text("""
            SELECT percentile_cont(0.9) WITHIN GROUP (ORDER BY inflow_cusecs)
            FROM aquavision.water_observations
            WHERE asset_id = :asset_id
              AND inflow_cusecs IS NOT NULL
              AND data_origin = 'REAL'
              AND observed_at BETWEEN :start AND :end
        """),
        {
            "asset_id": asset_id,
            "start": target_time - timedelta(days=90),
            "end": target_time,
        },
    ).scalar()
    actual = db_session.execute(
        text("""
            SELECT inflow_cusecs FROM aquavision.water_observations
            WHERE asset_id = :asset_id
              AND inflow_cusecs IS NOT NULL
              AND data_origin = 'REAL'
              AND observed_at BETWEEN :start AND :end
            ORDER BY ABS(extract(epoch FROM (observed_at - :target))) ASC
            LIMIT 1
        """),
        {
            "asset_id": asset_id,
            "start": target_time - timedelta(days=1),
            "end": target_time + timedelta(days=1),
            "target": target_time,
        },
    ).scalar()
    if p90 is None or actual is None:
        return None
    return 1 if float(actual) > float(p90) else 0


def compute_accuracy(db_session, lookback_days: int = 60, dry_run: bool = False) -> dict:
    """Score expired flood probabilities (0/1 outcome), first forecast of each day.

    Flow forecasts are not scored here: ml.forecast_ledger compares them with the
    official readings whenever they are read.
    """
    now = datetime.now(timezone.utc)
    expired = db_session.execute(
        text("""
            SELECT * FROM (
                SELECT DISTINCT ON (asset_id, model_version, (generated_at AT TIME ZONE 'Asia/Karachi')::date)
                       id, asset_id, generated_at, target_time, flood_probability
                FROM aquavision.water_asset_forecasts
                WHERE flood_probability IS NOT NULL
                  AND target_time < :now AND target_time > :cutoff
                ORDER BY asset_id, model_version,
                         (generated_at AT TIME ZONE 'Asia/Karachi')::date, generated_at
            ) p
            WHERE NOT EXISTS (
                SELECT 1 FROM aquavision.prediction_errors e
                WHERE e.prediction_date = p.generated_at
                  AND e.asset_id = p.asset_id
                  AND e.target_date = p.target_time
                  AND e.model_version = 'flood_classifier_h7'
            )
            ORDER BY target_time
        """),
        {"now": now, "cutoff": now - timedelta(days=lookback_days)},
    ).mappings().all()

    results = {"errors": 0, "clf_scored": 0, "clf_skipped": 0}

    for pred in expired:
        try:
            asset_id = pred["asset_id"]
            target_time = pred["target_time"]
            generated_at = pred["generated_at"]
            horizon = _horizon_days(generated_at, target_time)
            outcome = _flood_outcome(db_session, asset_id, target_time)
            if outcome is None:
                results["clf_skipped"] += 1
            else:
                prob = float(pred["flood_probability"])
                error = prob - outcome
                if not dry_run:
                    db_session.execute(
                        text("""
                            INSERT INTO aquavision.prediction_errors
                                (asset_id, model_version, prediction_date, target_date,
                                 horizon, predicted_value, actual_value, error, error_pct, data_origin)
                            VALUES
                                (:asset_id, :model_version, :prediction_date, :target_date,
                                 :horizon, :predicted_value, :actual_value, :error, :error_pct, 'REAL')
                        """),
                        {
                            "asset_id": asset_id,
                            "model_version": FLOOD_CLASSIFIER_VERSION,
                            "prediction_date": generated_at,
                            "target_date": target_time,
                            "horizon": horizon,
                            "predicted_value": prob,
                            "actual_value": float(outcome),
                            "error": error,
                            "error_pct": abs(error) * 100,
                        },
                    )
                results["clf_scored"] += 1

        except Exception as e:
            logger.warning("Error computing accuracy for pred %s: %s", pred.get("id"), e)
            results["errors"] += 1

    if not dry_run and results["clf_scored"] > 0:
        db_session.commit()

    logger.info("Accuracy computation: %s", results)
    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    from infrastructure.db.engine import SessionLocal

    with SessionLocal() as db:
        print(compute_accuracy(db))
