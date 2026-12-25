# services/aquavision-service/scheduler/main.py
# Lightweight scheduler with pipeline locking, heartbeat, and run tracking.
# Auto-downloads IRSA PDFs + FFD bulletins daily, retrains ML models.
# Lives inside services/aquavision-service/scheduler/ (single-backend layout).
import sys
import os
import time
import logging
import socket
import threading
import uuid
import zlib
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

# Ensure the aquavision-service package root is on the path
APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, APP_ROOT)


def _find_ml_root() -> str:
    """Locate services/ml-pipeline (repo layout) or /ml-pipeline (container)."""
    candidates = [
        os.environ.get("ML_PIPELINE_ROOT", ""),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "ml-pipeline")),
        "/ml-pipeline",
    ]
    for c in candidates:
        if c and os.path.isdir(os.path.join(c, "scripts")):
            return c
    return candidates[1]


ML_ROOT = _find_ml_root()
# Append (never insert): both roots carry a `scripts` package, and the
# service's own /app/scripts (compute_accuracy, backfill_inflow, retrain,
# validate) must win over the legacy ml-pipeline copy.
if ML_ROOT not in sys.path:
    sys.path.append(ML_ROOT)

import schedule
from sqlalchemy import text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("scheduler")

# Scheduler identity
INSTANCE_ID = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
SERVICE_NAME = "scheduler"


def get_db_session():
    """Get a database session."""
    from infrastructure.db.engine import SessionLocal
    return SessionLocal()


def pipeline_lock_key(pipeline_type: str) -> int:
    """Stable advisory-lock key for a pipeline type.

    Python's built-in hash() of a str is randomised per process
    (PYTHONHASHSEED), so the API and scheduler computed different keys for
    the same pipeline and the lock never excluded across processes.
    """
    return zlib.crc32(pipeline_type.encode("utf-8")) % (2**31)


IRSA_CATCHUP_DAYS = 10          # IRSA only keeps roughly the last ~10 days online
IRSA_STALE_AFTER_DAYS = 3       # latest official IRSA date older than this => FAILED


def missing_irsa_dates(present: set, today: date, days: int = IRSA_CATCHUP_DAYS) -> list:
    """Bulletin dates in [today-days, yesterday] with no official IRSA row, oldest first."""
    return [
        today - timedelta(days=offset)
        for offset in range(days, 0, -1)
        if (today - timedelta(days=offset)) not in present
    ]


def acquire_pipeline_lock(conn, pipeline_type: str) -> bool:
    """Try to acquire an advisory lock for this pipeline type on `conn`.

    The lock is session-level: it belongs to the backend behind `conn` and
    is only released by pg_advisory_unlock on that same backend (or when
    the backend disconnects). Callers must therefore hold `conn` for the
    whole job and never commit/return it to the pool mid-job -- that is
    exactly how locks used to leak: the session committed, its connection
    went back to the pool with the lock still held, and the later unlock
    ran on a different backend and silently did nothing. Prefer the
    pipeline_lock() context manager, which enforces this.
    """
    lock_key = pipeline_lock_key(pipeline_type)
    result = conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key})
    return bool(result.scalar())


def release_pipeline_lock(conn, pipeline_type: str) -> bool:
    """Release the advisory lock; return True only if this backend held it."""
    lock_key = pipeline_lock_key(pipeline_type)
    result = conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
    released = bool(result.scalar())
    if not released:
        logger.error(
            "pg_advisory_unlock(%s) returned false: this connection did not "
            "hold the lock (wrong backend or lock already released)",
            pipeline_type,
        )
    return released


def _lock_connection():
    """Dedicated connection for holding an advisory lock for a whole job.

    Checked out from the engine pool and held explicitly by pipeline_lock()
    until the job ends; AUTOCOMMIT so no transaction (and no commit that
    could return the connection to the pool) is ever involved.
    """
    from infrastructure.db.engine import engine

    if engine is None:
        raise RuntimeError("DATABASE_URL not configured")
    return engine.connect().execution_options(isolation_level="AUTOCOMMIT")


@contextmanager
def pipeline_lock(pipeline_type: str, connection_factory=None):
    """Hold the pipeline advisory lock on a dedicated connection.

    Yields True if the lock was acquired, False if another run holds it.
    On exit the unlock result is checked/logged and the connection is
    closed (closing also drops the lock server-side as a backstop).
    Run-record writes must use a separate session, never this connection.
    """
    factory = connection_factory or _lock_connection
    conn = factory()
    acquired = False
    try:
        acquired = acquire_pipeline_lock(conn, pipeline_type)
        yield acquired
    finally:
        try:
            if acquired:
                release_pipeline_lock(conn, pipeline_type)
        finally:
            conn.close()


# --- honest run-status mapping (vocabulary: SUCCESS / PARTIAL_SUCCESS /
#     SKIPPED / FAILED, as already used by pipeline_runs + frontend) ---

def ingestion_run_status(result: dict) -> tuple:
    """(status, reason) for an IRSA/FFD ingestion result dict.

    stored=0 means the bulletin was a duplicate / nothing new arrived:
    that is SKIPPED, not SUCCESS -- reporting SUCCESS hid stale data
    behind a green run history.
    """
    if not isinstance(result, dict) or "error" in result or result.get("fetch_status") == "FAILED":
        reason = (result or {}).get("error") if isinstance(result, dict) else None
        return "FAILED", reason or "ingestion failed"
    stored = result.get("stored", 0) or 0
    if stored > 0:
        return "SUCCESS", f"stored={stored} skipped={result.get('skipped', 0)}"
    if result.get("duplicate"):
        return "SKIPPED", "duplicate bulletin, no new rows stored"
    return "SKIPPED", "no new rows stored (stored=0)"


def training_run_status(trained: int, total: int) -> tuple:
    """(status, reason) for a model-training run; 0 trained is a failure."""
    if trained <= 0:
        return "FAILED", f"0 of {total} models trained"
    if trained < total:
        return "PARTIAL_SUCCESS", f"{trained} of {total} models trained"
    return "SUCCESS", f"{trained} models trained"


def count_run_status(count: int, noun: str) -> tuple:
    """(status, reason) for refresh jobs that report a row/asset count."""
    if count and count > 0:
        return "SUCCESS", f"{count} {noun}"
    return "SKIPPED", f"0 {noun} (nothing refreshed)"


def update_heartbeat():
    """Update scheduler heartbeat in database."""
    from infrastructure.db.models import SchedulerHeartbeat
    from sqlalchemy.dialects.postgresql import insert
    
    with get_db_session() as session:
        stmt = insert(SchedulerHeartbeat).values(
            service_name=SERVICE_NAME,
            instance_id=INSTANCE_ID,
            host_name=socket.gethostname(),
            process_id=os.getpid(),
            started_at=datetime.now(timezone.utc),
            last_heartbeat_at=datetime.now(timezone.utc),
            status="RUNNING",
        ).on_conflict_do_update(
            index_elements=["service_name", "instance_id"],
            set_={
                "last_heartbeat_at": datetime.now(timezone.utc),
                "status": "RUNNING",
            }
        )
        session.execute(stmt)
        session.commit()


def start_heartbeat_thread(stop_event: threading.Event, interval_seconds: int = 300):
    """Heartbeat on its own thread so long jobs cannot starve it.

    Previously the heartbeat was a scheduled job on the same single thread
    as hour-long WAI/retrain jobs, so it routinely missed its own
    <5-minute freshness threshold while a job was running.
    """
    def _loop():
        while not stop_event.is_set():
            try:
                update_heartbeat()
            except Exception as exc:
                logger.warning("Heartbeat failed: %s", exc)
            stop_event.wait(interval_seconds)

    thread = threading.Thread(target=_loop, name="scheduler-heartbeat", daemon=True)
    thread.start()
    return thread


def create_pipeline_run(conn, pipeline_type: str, trigger_type: str = "SCHEDULED") -> str:
    """Create a new pipeline run record."""
    run_id = f"{pipeline_type}-{date.today().strftime('%Y-%m-%d')}-{datetime.now().strftime('%H%M%S')}"
    conn.execute(
        text("""
            INSERT INTO aquavision.pipeline_runs (run_id, pipeline_type, status, trigger_type, started_at)
            VALUES (:run_id, :pipeline_type, 'RUNNING', :trigger_type, :started_at)
        """),
        {
            "run_id": run_id,
            "pipeline_type": pipeline_type,
            "trigger_type": trigger_type,
            "started_at": datetime.now(timezone.utc),
        }
    )
    conn.commit()
    return run_id


def complete_pipeline_run(conn, run_id: str, status: str, error_message: str = None):
    """Mark a pipeline run as complete."""
    conn.execute(
        text("""
            UPDATE aquavision.pipeline_runs
            SET status = :status,
                completed_at = :completed_at,
                error_message = :error_message,
                duration_seconds = EXTRACT(EPOCH FROM (:completed_at - started_at))
            WHERE run_id = :run_id
        """),
        {
            "run_id": run_id,
            "status": status,
            "completed_at": datetime.now(timezone.utc),
            "error_message": error_message,
        }
    )
    conn.commit()


@contextmanager
def locked_run(pipeline_type: str, run_type: str = None, trigger_type: str = "SCHEDULED"):
    """Pipeline lock + run record, with the lock on its own connection.

    Yields (session, run_id) when the lock was acquired; (None, None) when
    another run holds it -- in that case no run row is created, so skipped
    jobs never leave a RUNNING row behind. The yielded session (run-record
    writes and job work) is separate from the lock connection, so commits
    on it cannot return the lock's backend to the pool mid-job.
    """
    with pipeline_lock(pipeline_type) as acquired:
        if not acquired:
            logger.warning(
                "Skipping %s - another run in progress (lock held elsewhere)",
                pipeline_type,
            )
            yield None, None
            return
        with get_db_session() as session:
            run_id = create_pipeline_run(session, run_type or pipeline_type, trigger_type)
            yield session, run_id


def job_ingest_irsa():
    """Download yesterday's IRSA PDF with pipeline locking."""
    from infrastructure.ingestion.irsa_downloader import auto_ingest_irsa

    pipeline_type = "IRSA"
    target = date.today() - timedelta(days=1)
    
    with locked_run(pipeline_type) as (conn, run_id):
        if conn is None:
            return
        
        try:
            logger.info(f"Starting IRSA ingestion for {target}...")
            result = auto_ingest_irsa(target)
            
            status, reason = ingestion_run_status(result)
            complete_pipeline_run(conn, run_id, status, reason)
            if status == "FAILED":
                logger.error(f"IRSA ingestion failed: {reason}")
            elif status == "SKIPPED":
                logger.warning(f"IRSA ingestion skipped: {reason}")
            else:
                logger.info(f"IRSA ingestion OK: {reason}")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"Ingestion error: {e}")


def job_ingest_ffd():
    """Scrape FFD bulletin with pipeline locking."""
    from infrastructure.ingestion.ffd_ingest import ingest_ffd_bulletin

    pipeline_type = "FFD"
    
    with locked_run(pipeline_type) as (conn, run_id):
        if conn is None:
            return
        
        try:
            logger.info("Starting FFD bulletin ingestion...")
            result = ingest_ffd_bulletin()
            
            status, reason = ingestion_run_status(result)
            complete_pipeline_run(conn, run_id, status, reason)
            if status == "FAILED":
                logger.error(f"FFD ingestion failed: {reason}")
            elif status == "SKIPPED":
                logger.warning(f"FFD ingestion skipped: {reason}")
            else:
                logger.info(f"FFD ingestion OK: {reason}")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"FFD ingestion error: {e}")


def job_train_models():
    """Retrain XGBoost flood prediction models."""
    from ml.train_flood_model import train_all_assets

    pipeline_type = "ML"
    
    with locked_run(pipeline_type) as (conn, run_id):
        if conn is None:
            return
        
        try:
            logger.info("Starting ML model retraining...")
            results = train_all_assets(horizons=[7])
            trained = len([r for r in results if "error" not in r])
            status, reason = training_run_status(trained, len(results))
            complete_pipeline_run(conn, run_id, status, reason)
            if status == "SUCCESS":
                logger.info(f"Training complete: {reason}")
            else:
                logger.error(f"Training {status}: {reason}")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"Training error: {e}")


def job_run_wai_pipeline(trigger: str = "SCHEDULED"):
    """Run the weekly WAI prediction + alert pipeline."""
    import subprocess

    pipeline_type = "WAI_PIPELINE"
    ml_root = ML_ROOT

    with locked_run(pipeline_type, trigger_type=trigger) as (conn, run_id):
        if conn is None:
            return

        try:
            logger.info("Starting WAI pipeline (sync_indicators, predict_weekly, run_risk_alerts)...")
            result = subprocess.run(
                [sys.executable, "-m", "scripts.run_pipeline", "--with-fetch",
                 "--trigger", "SCHEDULED"],
                cwd=ml_root,
                capture_output=True,
                text=True,
                timeout=3600,
            )
            if result.returncode == 0:
                complete_pipeline_run(conn, run_id, "SUCCESS")
                logger.info("WAI pipeline complete")
            else:
                complete_pipeline_run(conn, run_id, "FAILED", result.stdout[-500:] if result.stdout else result.stderr[-500:])
                logger.error(f"WAI pipeline failed: rc={result.returncode}")
        except subprocess.TimeoutExpired:
            complete_pipeline_run(conn, run_id, "FAILED", "Timeout after 3600s")
            logger.error("WAI pipeline timed out")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"WAI pipeline error: {e}")


def job_irsa_catchup():
    """Restart-proof IRSA catch-up + ingest watchdog.

    The daily IRSA job only fetches yesterday, so any downtime (PC off,
    container stopped) left a permanent hole: Oct-Nov 2026 lost ~7 weeks and
    the flood predictor then refused to forecast (< 10 official readings in
    60 days). Runs at startup and daily at 05:00 UTC:
      1. fetch every bulletin date in the last IRSA_CATCHUP_DAYS that has no
         official IRSA row (idempotent - duplicates are skipped by hash);
      2. record FAILED if the newest official IRSA date is still older than
         IRSA_STALE_AFTER_DAYS, so the gap is visible on the Pipelines page.
    """
    from infrastructure.ingestion.irsa_downloader import auto_ingest_irsa

    pipeline_type = "IRSA"
    with locked_run(pipeline_type, run_type="IRSA_CATCHUP", trigger_type="CATCHUP") as (conn, run_id):
        if conn is None:
            return
        try:
            today = date.today()
            present = {
                row[0]
                for row in conn.execute(
                    text(
                        """
                        SELECT DISTINCT (observed_at AT TIME ZONE 'UTC')::date
                        FROM aquavision.water_observations
                        WHERE source_authority = 'IRSA'
                          AND data_origin = 'REAL'
                          AND observed_at >= :since
                        """
                    ),
                    {"since": today - timedelta(days=IRSA_CATCHUP_DAYS + 1)},
                )
            }
            missing = missing_irsa_dates(present, today)
            filled, unpublished = [], []
            for day in missing:
                result = auto_ingest_irsa(day)
                if "error" in result:
                    unpublished.append(day.isoformat())
                else:
                    filled.append(day.isoformat())

            latest = conn.execute(
                text(
                    """
                    SELECT MAX((observed_at AT TIME ZONE 'UTC')::date)
                    FROM aquavision.water_observations
                    WHERE source_authority = 'IRSA' AND data_origin = 'REAL'
                    """
                )
            ).scalar()
            summary = (
                f"filled {len(filled)} day(s) {filled}; not available {unpublished}; "
                f"latest official IRSA date {latest}"
            )
            if latest is None or (today - latest).days > IRSA_STALE_AFTER_DAYS:
                complete_pipeline_run(conn, run_id, "FAILED", f"WATCHDOG: IRSA data stale - {summary}")
                logger.error(f"IRSA watchdog: data stale - {summary}")
            elif unpublished:
                complete_pipeline_run(conn, run_id, "PARTIAL_SUCCESS", summary)
                logger.warning(f"IRSA catch-up partial: {summary}")
            elif not filled:
                complete_pipeline_run(conn, run_id, "SKIPPED", f"nothing to catch up - {summary}")
                logger.info(f"IRSA catch-up: nothing missing - {summary}")
            else:
                complete_pipeline_run(conn, run_id, "SUCCESS", summary)
                logger.info(f"IRSA catch-up: {summary}")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"IRSA catch-up error: {e}")


def job_wai_catchup():
    """Restart-proof catch-up for the weekly WAI pipeline.

    The schedule library has no missed-run catch-up: a container restart
    around the Sunday 04:00 UTC window silently loses a whole week (observed
    in production - no SCHEDULED WAI run was ever recorded). This job runs
    daily at 04:15 UTC and once at startup. If no SUCCESS or
    PARTIAL_SUCCESS exists for the WAI pipeline in the last 7 days (or none
    at all), it fires job_run_wai_pipeline(trigger="CATCHUP"), so a missed
    Sunday slot is repaired no later than Monday morning. A run in progress
    is excluded because job_run_wai_pipeline reuses the advisory lock.
    """
    with get_db_session() as conn:
        last_success = conn.execute(
            text(
                """
                SELECT MAX(completed_at)
                FROM aquavision.pipeline_runs
                WHERE pipeline_type IN ('wai_weekly_pipeline', 'WAI_PIPELINE')
                  AND status IN ('SUCCESS', 'PARTIAL_SUCCESS')
                """
            )
        ).scalar()

    if last_success is None:
        logger.warning("WAI catch-up: no successful run on record - triggering")
        job_run_wai_pipeline(trigger="CATCHUP")
        return

    if last_success.tzinfo is None:
        last_success = last_success.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - last_success
    if age >= timedelta(days=7):
        logger.warning(
            f"WAI catch-up: last success {age.days}d ago (>= 7d) - triggering"
        )
        job_run_wai_pipeline(trigger="CATCHUP")
    else:
        logger.info(
            f"WAI catch-up: last success {age.days}d {age.seconds // 3600}h ago - up to date"
        )


def job_refresh_weather():
    """Refresh weather forecasts for all active assets (every 6 hours)."""
    pipeline_type = "WEATHER_REFRESH"

    with locked_run(pipeline_type) as (session, run_id):
        if session is None:
            return

        try:
            from ml.features.weather_service import WeatherService
            ws = WeatherService(session)
            count = ws.refresh_all_assets()
            status, reason = count_run_status(count, "forecast rows")
            complete_pipeline_run(session, run_id, status, reason)
            if status == "SUCCESS":
                logger.info(f"Weather refresh complete: {reason}")
            else:
                logger.warning(f"Weather refresh {status}: {reason}")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"Weather refresh error: {e}")


def job_retrain_all_models():
    """Batch retrain all FloodPredictor + FloodClassifier models (Sunday 03:30 UTC)."""
    pipeline_type = "RETRAIN_ALL"

    with locked_run(pipeline_type) as (session, run_id):
        if session is None:
            return

        try:
            import subprocess
            result = subprocess.run(
                [sys.executable, "-c",
                 f"import sys; sys.path.insert(0, r'{APP_ROOT}'); from scripts.retrain_all_models import main; main()"],
                capture_output=True, text=True, timeout=3600, cwd=APP_ROOT
            )
            if result.returncode == 0:
                complete_pipeline_run(session, run_id, "SUCCESS")
                logger.info("Batch retrain completed successfully")
            else:
                complete_pipeline_run(session, run_id, "FAILED", result.stderr[-500:] if result.stderr else "unknown error")
                logger.error(f"Batch retrain failed: {result.stderr[-500:]}")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"Batch retrain error: {e}")


def job_validate_all_models():
    """Batch validate all models (Sunday 03:45 UTC)."""
    pipeline_type = "VALIDATE_ALL"

    with locked_run(pipeline_type) as (session, run_id):
        if session is None:
            return

        try:
            import subprocess
            result = subprocess.run(
                [sys.executable, "-c",
                 f"import sys; sys.path.insert(0, r'{APP_ROOT}'); from scripts.validate_all_models import main; main()"],
                capture_output=True, text=True, timeout=3600, cwd=APP_ROOT
            )
            if result.returncode == 0:
                complete_pipeline_run(session, run_id, "SUCCESS")
                logger.info("Batch validation completed successfully")
            else:
                complete_pipeline_run(session, run_id, "FAILED", result.stderr[-500:] if result.stderr else "unknown error")
                logger.error(f"Batch validation failed: {result.stderr[-500:]}")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"Batch validation error: {e}")


def job_register_models():
    """Refresh model registry + apply validation lifecycle transitions (Sunday 03:58 UTC)."""
    pipeline_type = "REGISTER_MODELS"

    with locked_run(pipeline_type) as (session, run_id):
        if session is None:
            return

        try:
            import subprocess
            result = subprocess.run(
                [sys.executable, "-c",
                 f"import sys; sys.path.insert(0, r'{APP_ROOT}'); from scripts.register_models import main; main()"],
                capture_output=True, text=True, timeout=300, cwd=APP_ROOT
            )
            if result.returncode == 0:
                complete_pipeline_run(session, run_id, "SUCCESS")
                logger.info("Model registry refresh completed successfully")
            else:
                complete_pipeline_run(session, run_id, "FAILED", result.stderr[-500:] if result.stderr else "unknown error")
                logger.error(f"Model registry refresh failed: {result.stderr[-500:]}")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"Model registry refresh error: {e}")


def job_refresh_gee_features():
    """Fetch GEE rainfall/ET/NDVI features for active assets (daily 04:30 UTC)."""
    pipeline_type = "GEE_REFRESH"

    with locked_run(pipeline_type) as (session, run_id):
        if session is None:
            return

        try:
            if not os.environ.get("GEE_PROJECT"):
                complete_pipeline_run(session, run_id, "SKIPPED", "GEE_PROJECT not set")
                logger.warning("GEE feature refresh skipped - GEE_PROJECT not set")
                return
            from ml.features.gee_service import GeeFeatureService
            stats = GeeFeatureService(session).refresh_all_assets(days_back=60)
            if stats["errors"]:
                complete_pipeline_run(session, run_id, "PARTIAL_SUCCESS", str(stats))
                logger.warning(f"GEE feature refresh partial: {stats}")
            else:
                complete_pipeline_run(session, run_id, "SUCCESS", str(stats))
                logger.info(f"GEE feature refresh completed: {stats}")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"GEE feature refresh error: {e}")


def job_backfill_inflow():
    """Backfill missing inflow using physics after FFD ingestion."""
    pipeline_type = "backfill_inflow"
    with locked_run(pipeline_type) as (session, run_id):
        if session is None:
            return
        try:
            from scripts.backfill_inflow import backfill_all_assets
            result = backfill_all_assets(session)
            complete_pipeline_run(session, run_id, "SUCCESS", f"Backfilled: {result}")
            logger.info(f"Inflow backfill complete: {result}")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"Inflow backfill error: {e}")


def job_compute_accuracy():
    """Compute prediction accuracy by matching expired predictions to observations."""
    pipeline_type = "compute_accuracy"
    with locked_run(pipeline_type) as (session, run_id):
        if session is None:
            return
        try:
            from scripts.compute_accuracy import compute_accuracy
            result = compute_accuracy(session)
            complete_pipeline_run(session, run_id, "SUCCESS", f"Accuracy: {result}")
            logger.info(f"Accuracy computation complete: {result}")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"Accuracy computation error: {e}")


def job_run_predictions():
    """Run prediction pipeline: predict → store → alert."""
    pipeline_type = "prediction_pipeline"
    with locked_run(pipeline_type) as (session, run_id):
        if session is None:
            return
        try:
            from infrastructure.thresholds.engine import run_prediction_pipeline
            result = run_prediction_pipeline(session)
            complete_pipeline_run(session, run_id, "SUCCESS", f"Predictions: {result}")
            logger.info(f"Prediction pipeline complete: {result}")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"Prediction pipeline error: {e}")


def job_alert_sla_scan():
    """Every 5 min: ACK-SLA escalations, overdue instructions, UC-4 auto-close."""
    session = get_db_session()
    try:
        from infrastructure.alerts.workflow import scan_slas
        summary = scan_slas(session)
        if any(summary.values()):
            logger.info(f"Alert SLA scan: {summary}")
    except Exception as e:
        logger.exception(f"Alert SLA scan error: {e}")
    finally:
        session.close()


def job_collect_ot_series():
    """Refresh the Soft-OT daily replay corpus (daily 01:45 UTC)."""
    pipeline_type = "OT_COLLECT"

    with locked_run(pipeline_type) as (conn, run_id):
        if conn is None:
            return

        try:
            import subprocess
            code = (
                f"import sys; sys.path.insert(0, r'{APP_ROOT}'); "
                "from scripts.collect_ot_dataset import collect; "
                "print(collect(14, ingest_official=True))"
            )
            result = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True, text=True, timeout=900, cwd=APP_ROOT
            )
            if result.returncode == 0:
                complete_pipeline_run(conn, run_id, "SUCCESS")
                logger.info(f"OT series collect OK: {result.stdout[-300:]}")
            else:
                complete_pipeline_run(conn, run_id, "FAILED", result.stderr[-500:] if result.stderr else "unknown error")
                logger.error(f"OT series collect failed: {result.stderr[-500:]}")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"OT series collect error: {e}")


if __name__ == "__main__":
    # Schedule: daily at 06:30 PKT (01:30 UTC)
    schedule.every().day.at("01:30").do(job_ingest_irsa)

    # FFD: daily at 06:00 PKT (01:00 UTC) — before IRSA
    schedule.every().day.at("01:00").do(job_ingest_ffd)

    schedule.every(30).minutes.do(job_ingest_ffd)

    schedule.every().day.at("01:45").do(job_collect_ot_series)

    # ML retrain: weekly on Sunday at 03:00 UTC (08:00 PKT)
    schedule.every().sunday.at("03:00").do(job_train_models)

    # Batch retrain all models: Sunday 03:30 UTC (08:30 PKT)
    schedule.every().sunday.at("03:30").do(job_retrain_all_models)

    # Batch validate all models: Sunday 03:45 UTC (08:45 PKT)
    schedule.every().sunday.at("03:45").do(job_validate_all_models)

    schedule.every().sunday.at("03:58").do(job_register_models)

    # WAI pipeline: weekly on Sunday at 04:00 UTC (09:00 PKT) — after ML retrain
    schedule.every().sunday.at("04:00").do(job_run_wai_pipeline)

    schedule.every().day.at("04:15").do(job_wai_catchup)

    # IRSA catch-up + watchdog: daily 05:00 UTC (and once at startup)
    schedule.every().day.at("05:00").do(job_irsa_catchup)

    # Weather forecasts: every 6 hours (00:00, 06:00, 12:00, 18:00 UTC)
    schedule.every(6).hours.do(job_refresh_weather)

    # GEE features: daily 04:30 UTC (CHIRPS rainfall + MOD16 ET + MOD13Q1 NDVI)
    schedule.every().day.at("04:30").do(job_refresh_gee_features)

    # Backfill inflow after FFD ingestion (daily 02:00 UTC)
    schedule.every().day.at("02:00").do(job_backfill_inflow)

    # Compute prediction accuracy daily (03:00 UTC, after predictions expire)
    schedule.every().day.at("03:00").do(job_compute_accuracy)

    # Run prediction pipeline daily (02:30 UTC, after backfill)
    schedule.every().day.at("02:30").do(job_run_predictions)

    schedule.every(1).hours.do(job_run_predictions)

    # Heartbeat runs on its own thread (see start_heartbeat_thread), not
    # as a scheduled job starved by long-running jobs on this thread.

    # Alert workflow: SLA breaches / overdue instructions / auto-close (every 5 min)
    schedule.every(5).minutes.do(job_alert_sla_scan)

    logger.info(f"Scheduler started (instance: {INSTANCE_ID})")
    logger.info(f"Next run: {schedule.next_run()}")

    heartbeat_stop = threading.Event()
    heartbeat_thread = start_heartbeat_thread(heartbeat_stop, interval_seconds=300)

    # Run once on startup
    logger.info("Running initial ingestion...")
    job_ingest_irsa()

    logger.info("Catching up missed IRSA bulletins...")
    job_irsa_catchup()

    logger.info("Checking WAI pipeline freshness...")
    job_wai_catchup()

    try:
        while True:
            try:
                schedule.run_pending()
            except Exception as exc:
                logger.exception(f"Scheduled job raised {exc}; scheduler loop continuing")
            time.sleep(60)
    except KeyboardInterrupt:
        logger.info("Scheduler stopping (KeyboardInterrupt)")
    finally:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=10)
