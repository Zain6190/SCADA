# services/aquavision-service/scheduler/main.py
# Lightweight scheduler with pipeline locking, heartbeat, and run tracking.
# Auto-downloads IRSA PDFs + FFD bulletins daily, retrains ML models.
# Lives inside services/aquavision-service/scheduler/ (single-backend layout).
import sys
import os
import time
import logging
import socket
import uuid
import zlib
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
    """Bulletin dates in [today-days, today] with no official IRSA row, oldest first.

    IRSA uploads a day's bulletin around 12:30-13:00 PKT that same day, and the
    weekend's bulletins together on Monday.
    """
    return [
        today - timedelta(days=offset)
        for offset in range(days, -1, -1)
        if (today - timedelta(days=offset)) not in present
    ]


# Dedicated connection holding each pipeline's advisory lock, keyed by type.
# Session-level advisory locks belong to one backend connection, but a
# Session hands its connection back to the pool on every commit(). Locking
# through the job's session (lock, commit run row, ..., unlock) ran the unlock
# on a different pooled connection: it returned false and the lock stayed on
# an idle pooled connection, so every later run logged "another run in
# progress". The lock now lives on its own connection for the whole job.
_lock_conns: dict = {}


def acquire_pipeline_lock(conn, pipeline_type: str) -> bool:
    """Try to acquire an advisory lock for this pipeline type.

    `conn` is unused (kept for call-site compatibility): the lock is taken on
    a dedicated connection so the job's own commits cannot move it.
    """
    from infrastructure.db.engine import engine

    lock_key = pipeline_lock_key(pipeline_type)
    lock_conn = engine.connect()
    try:
        got = bool(
            lock_conn.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key}
            ).scalar()
        )
        lock_conn.commit()  # don't sit idle-in-transaction while the job runs
    except Exception:
        lock_conn.invalidate()
        lock_conn.close()
        raise
    if got:
        _lock_conns[pipeline_type] = lock_conn
    else:
        lock_conn.close()
    return got


def release_pipeline_lock(conn, pipeline_type: str):
    """Release the advisory lock on the connection that took it.

    A no-op if this process does not hold the lock. If the unlock cannot be
    confirmed, the connection is discarded instead of being pooled, which
    ends the backend session and frees the lock server-side.
    """
    lock_conn = _lock_conns.pop(pipeline_type, None)
    if lock_conn is None:
        return
    released = False
    try:
        released = bool(
            lock_conn.execute(
                text("SELECT pg_advisory_unlock(:key)"),
                {"key": pipeline_lock_key(pipeline_type)},
            ).scalar()
        )
        lock_conn.commit()
    except Exception as exc:
        logger.warning(f"{pipeline_type} advisory unlock failed: {exc}")
    finally:
        if not released:
            lock_conn.invalidate()
        lock_conn.close()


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


def job_ingest_irsa():
    """Download yesterday's IRSA PDF with pipeline locking."""
    from infrastructure.ingestion.irsa_downloader import auto_ingest_irsa

    pipeline_type = "IRSA"
    target = date.today() - timedelta(days=1)
    
    with get_db_session() as conn:
        # Try to acquire lock
        if not acquire_pipeline_lock(conn, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} ingestion - another run in progress")
            return
        
        run_id = create_pipeline_run(conn, pipeline_type)
        
        try:
            logger.info(f"Starting IRSA ingestion for {target}...")
            result = auto_ingest_irsa(target)
            
            if "error" in result:
                complete_pipeline_run(conn, run_id, "FAILED", result["error"])
                logger.error(f"Ingestion failed: {result['error']}")
            else:
                complete_pipeline_run(conn, run_id, "SUCCESS")
                logger.info(f"Ingestion OK: stored={result.get('stored', 0)}")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"Ingestion error: {e}")
        finally:
            release_pipeline_lock(conn, pipeline_type)


def job_ingest_ffd():
    """Scrape FFD bulletin with pipeline locking."""
    from infrastructure.ingestion.ffd_ingest import ingest_ffd_bulletin

    pipeline_type = "FFD"
    
    with get_db_session() as conn:
        if not acquire_pipeline_lock(conn, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} ingestion - another run in progress")
            return
        
        run_id = create_pipeline_run(conn, pipeline_type)
        
        try:
            logger.info("Starting FFD bulletin ingestion...")
            result = ingest_ffd_bulletin()
            
            if result.get("fetch_status") == "FAILED":
                complete_pipeline_run(conn, run_id, "FAILED", result.get("error"))
                logger.error(f"FFD ingestion failed: {result.get('error')}")
            else:
                complete_pipeline_run(conn, run_id, "SUCCESS")
                logger.info(f"FFD OK: stored={result.get('stored', 0)}")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"FFD ingestion error: {e}")
        finally:
            release_pipeline_lock(conn, pipeline_type)


def job_train_models():
    """Retrain XGBoost flood prediction models."""
    from ml.train_flood_model import train_all_assets

    pipeline_type = "ML"
    
    with get_db_session() as conn:
        if not acquire_pipeline_lock(conn, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} training - another run in progress")
            return
        
        run_id = create_pipeline_run(conn, pipeline_type)
        
        try:
            logger.info("Starting ML model retraining...")
            results = train_all_assets(horizons=[7])
            trained = len([r for r in results if "error" not in r])
            complete_pipeline_run(conn, run_id, "SUCCESS")
            logger.info(f"Training complete: {trained} models trained")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"Training error: {e}")
        finally:
            release_pipeline_lock(conn, pipeline_type)


WAI_EXIT_BUSY = 3  # scripts.run_pipeline: another run holds the lock


def job_run_wai_pipeline(trigger: str = "SCHEDULED"):
    """Run the weekly WAI prediction + alert pipeline."""
    import subprocess

    pipeline_type = "WAI_PIPELINE"
    ml_root = ML_ROOT

    with get_db_session() as conn:
        if not acquire_pipeline_lock(conn, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} - another run in progress")
            return

        run_id = create_pipeline_run(conn, pipeline_type, trigger)

        try:
            logger.info("Starting WAI pipeline (sync_indicators, predict_weekly, run_risk_alerts)...")
            result = subprocess.run(
                [sys.executable, "-m", "scripts.run_pipeline", "--with-fetch",
                 "--trigger", trigger],
                cwd=ml_root,
                capture_output=True,
                text=True,
                timeout=3600,
            )
            if result.returncode == 0:
                complete_pipeline_run(conn, run_id, "SUCCESS")
                logger.info("WAI pipeline complete")
            elif result.returncode == WAI_EXIT_BUSY:
                complete_pipeline_run(conn, run_id, "CANCELLED", "another WAI run was in progress")
                logger.warning("WAI pipeline not started - another run in progress")
            else:
                complete_pipeline_run(conn, run_id, "FAILED", result.stdout[-500:] if result.stdout else result.stderr[-500:])
                logger.error(f"WAI pipeline failed: rc={result.returncode}")
        except subprocess.TimeoutExpired:
            complete_pipeline_run(conn, run_id, "FAILED", "Timeout after 3600s")
            logger.error("WAI pipeline timed out")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"WAI pipeline error: {e}")
        finally:
            release_pipeline_lock(conn, pipeline_type)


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
    with get_db_session() as conn:
        if not acquire_pipeline_lock(conn, pipeline_type):
            logger.info("IRSA catch-up skipped - IRSA ingestion in progress")
            return
        run_id = create_pipeline_run(conn, "IRSA_CATCHUP", trigger_type="CATCHUP")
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
            else:
                complete_pipeline_run(conn, run_id, "SUCCESS", summary)
                logger.info(f"IRSA catch-up: {summary}")
        except Exception as e:
            complete_pipeline_run(conn, run_id, "FAILED", str(e))
            logger.exception(f"IRSA catch-up error: {e}")
        finally:
            release_pipeline_lock(conn, pipeline_type)


def job_wai_catchup():
    """Restart-proof catch-up for the weekly WAI pipeline.

    The schedule library has no missed-run catch-up: a container restart
    around the Sunday 04:00 UTC window silently loses a whole week (observed
    in production - no SCHEDULED WAI run was ever recorded). This job runs
    daily at 04:15 UTC and once at startup. Only a run that finished AND really
    fetched both GEE features and surface water counts as done; a run whose
    fetch failed or was skipped is retried the next day. Otherwise it fires
    job_run_wai_pipeline(trigger="CATCHUP"), so a missed
    Sunday slot is repaired no later than Monday morning. A run in progress
    is excluded because job_run_wai_pipeline reuses the advisory lock.
    """
    with get_db_session() as conn:
        last_success = conn.execute(
            text(
                """
                SELECT MAX(r.completed_at)
                FROM aquavision.pipeline_runs r
                WHERE r.pipeline_type = 'wai_weekly_pipeline'
                  AND r.status IN ('SUCCESS', 'PARTIAL_SUCCESS')
                  AND 2 = (
                      SELECT COUNT(DISTINCT s.stage_name)
                      FROM aquavision.pipeline_run_stages s
                      WHERE s.run_id = r.run_id
                        AND s.stage_name IN ('gee_fetch', 'fetch_surface_water')
                        AND s.status IN ('SUCCESS', 'PARTIAL_SUCCESS')
                  )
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

    with get_db_session() as session:
        if not acquire_pipeline_lock(session, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} - another run in progress")
            return

        run_id = create_pipeline_run(session, pipeline_type)

        try:
            from ml.features.weather_service import WeatherService
            ws = WeatherService(session)
            count = ws.refresh_all_assets()
            complete_pipeline_run(session, run_id, "SUCCESS")
            logger.info(f"Weather refresh complete: {count} forecast rows")
        except Exception as e:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
            logger.exception(f"Weather refresh error: {e}")
        finally:
            release_pipeline_lock(session, pipeline_type)


def schedule_weekly_retrain() -> bool:
    """Off unless WEEKLY_RETRAIN=true.

    Retraining overwrites the installed models with ones nobody has compared to
    "no change". The skill gate then has no evidence for them, and a live record
    restarted every week never reaches the 14 forecasts a verdict needs.
    """
    if os.getenv("WEEKLY_RETRAIN", "").strip().lower() != "true":
        logger.info("Weekly retrain is off; new models are installed after they win a comparison")
        return False
    schedule.every().sunday.at("03:00").do(job_train_models)
    schedule.every().sunday.at("03:30").do(job_retrain_all_models)
    return True


def job_retrain_all_models():
    """Batch retrain all FloodPredictor + FloodClassifier models (Sunday 03:30 UTC)."""
    pipeline_type = "RETRAIN_ALL"

    with get_db_session() as session:
        if not acquire_pipeline_lock(session, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} - another run in progress")
            return

        run_id = create_pipeline_run(session, pipeline_type)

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
        finally:
            release_pipeline_lock(session, pipeline_type)


def job_validate_all_models():
    """Batch validate all models (Sunday 03:45 UTC)."""
    pipeline_type = "VALIDATE_ALL"

    with get_db_session() as session:
        if not acquire_pipeline_lock(session, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} - another run in progress")
            return

        run_id = create_pipeline_run(session, pipeline_type)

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
        finally:
            release_pipeline_lock(session, pipeline_type)


def job_register_models():
    """Refresh model registry + apply validation lifecycle transitions (Sunday 03:58 UTC)."""
    pipeline_type = "REGISTER_MODELS"

    with get_db_session() as session:
        if not acquire_pipeline_lock(session, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} - another run in progress")
            return

        run_id = create_pipeline_run(session, pipeline_type)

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
        finally:
            release_pipeline_lock(session, pipeline_type)


def job_refresh_gee_features():
    """Fetch GEE rainfall/ET/NDVI features for active assets (daily 04:30 UTC)."""
    pipeline_type = "GEE_REFRESH"

    with get_db_session() as session:
        if not acquire_pipeline_lock(session, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} - another run in progress")
            return

        run_id = create_pipeline_run(session, pipeline_type)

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
        finally:
            release_pipeline_lock(session, pipeline_type)


def job_backfill_inflow():
    """Backfill missing inflow using physics after FFD ingestion."""
    pipeline_type = "backfill_inflow"
    session = get_db_session()
    run_id = create_pipeline_run(session, pipeline_type)
    try:
        if not acquire_pipeline_lock(session, pipeline_type):
            logger.info("Backfill already running, skipping")
            return
        from scripts.backfill_inflow import backfill_all_assets
        result = backfill_all_assets(session)
        complete_pipeline_run(session, run_id, "SUCCESS", f"Backfilled: {result}")
        logger.info(f"Inflow backfill complete: {result}")
    except Exception as e:
        complete_pipeline_run(session, run_id, "FAILED", str(e))
        logger.exception(f"Inflow backfill error: {e}")
    finally:
        release_pipeline_lock(session, pipeline_type)
        session.close()


def job_compute_accuracy():
    """Compute prediction accuracy by matching expired predictions to observations."""
    pipeline_type = "compute_accuracy"
    session = get_db_session()
    run_id = create_pipeline_run(session, pipeline_type)
    try:
        if not acquire_pipeline_lock(session, pipeline_type):
            logger.info("Accuracy computation already running, skipping")
            return
        from scripts.compute_accuracy import compute_accuracy
        result = compute_accuracy(session)
        complete_pipeline_run(session, run_id, "SUCCESS", f"Accuracy: {result}")
        logger.info(f"Accuracy computation complete: {result}")
    except Exception as e:
        complete_pipeline_run(session, run_id, "FAILED", str(e))
        logger.exception(f"Accuracy computation error: {e}")
    finally:
        release_pipeline_lock(session, pipeline_type)
        session.close()


def job_run_predictions():
    """Run prediction pipeline: predict → store → alert."""
    pipeline_type = "prediction_pipeline"
    session = get_db_session()
    run_id = None
    try:
        if not acquire_pipeline_lock(session, pipeline_type):
            logger.info("Prediction pipeline already running, skipping")
            return
        run_id = create_pipeline_run(session, pipeline_type)
        from infrastructure.thresholds.engine import run_prediction_pipeline
        result = run_prediction_pipeline(session)
        complete_pipeline_run(session, run_id, "SUCCESS", f"Predictions: {result}")
        logger.info(f"Prediction pipeline complete: {result}")
    except Exception as e:
        if run_id is not None:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
        logger.exception(f"Prediction pipeline error: {e}")
    finally:
        release_pipeline_lock(session, pipeline_type)
        session.close()


def job_issue_forecasts():
    """Write today's displayed forecasts to the append-only ledger.

    Runs at startup and every 6 hours: the first run of a day stores them, later
    runs only read a count. A day the laptop is off has no forecast to verify.
    """
    from ml.forecast_ledger import PKT, issue_forecasts
    if datetime.now(timezone.utc).astimezone(PKT).hour < 7:
        return  # the morning IRSA bulletin (06:30 PKT) is not in yet
    pipeline_type = "forecast_ledger"
    session = get_db_session()
    run_id = None
    try:
        if not acquire_pipeline_lock(session, pipeline_type):
            return
        run_id = create_pipeline_run(session, pipeline_type)
        result = issue_forecasts(session)
        status = "FAILED" if result["failed"] else "SUCCESS"
        complete_pipeline_run(session, run_id, status, f"Ledger: {result}")
    except Exception as e:
        session.rollback()
        if run_id is not None:
            complete_pipeline_run(session, run_id, "FAILED", str(e))
        logger.exception(f"Forecast ledger error: {e}")
    finally:
        release_pipeline_lock(session, pipeline_type)
        session.close()


def job_alert_sla_scan():
    """Every 6 h: ACK-SLA escalations, overdue instructions, UC-4 auto-close."""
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

    with get_db_session() as conn:
        if not acquire_pipeline_lock(conn, pipeline_type):
            logger.warning(f"Skipping {pipeline_type} - another run in progress")
            return

        run_id = create_pipeline_run(conn, pipeline_type)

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
        finally:
            release_pipeline_lock(conn, pipeline_type)


if __name__ == "__main__":
    # Schedule: daily at 06:30 PKT (01:30 UTC)
    schedule.every().day.at("01:30").do(job_ingest_irsa)

    # FFD: daily at 06:00 PKT (01:00 UTC) — before IRSA
    schedule.every().day.at("01:00").do(job_ingest_ffd)

    # The jobs below run every 6 h, not every few minutes: each one wakes the
    # Neon compute, and a 5-minute job keeps it from ever suspending.
    schedule.every(6).hours.do(job_ingest_ffd)

    schedule.every().day.at("01:45").do(job_collect_ot_series)

    schedule_weekly_retrain()

    # Batch validate all models: Sunday 03:45 UTC (08:45 PKT)
    schedule.every().sunday.at("03:45").do(job_validate_all_models)

    schedule.every().sunday.at("03:58").do(job_register_models)

    # WAI pipeline: weekly on Sunday at 04:00 UTC (09:00 PKT) — after ML retrain
    schedule.every().sunday.at("04:00").do(job_run_wai_pipeline)

    schedule.every().day.at("04:15").do(job_wai_catchup)

    # IRSA catch-up + watchdog: daily 05:00 UTC (and once at startup)
    schedule.every().day.at("05:00").do(job_irsa_catchup)
    # Same-day bulletin: 13:30 PKT, and 17:30 PKT for a late upload
    schedule.every().day.at("08:30").do(job_irsa_catchup)
    schedule.every().day.at("12:30").do(job_irsa_catchup)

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

    schedule.every(6).hours.do(job_run_predictions)

    # Forecast ledger: 07:45 PKT, after the morning IRSA bulletin
    schedule.every().day.at("02:45").do(job_issue_forecasts)
    schedule.every(6).hours.do(job_issue_forecasts)

    # Heartbeat: every 6 hours (health.py thresholds assume this interval)
    schedule.every(6).hours.do(update_heartbeat)

    # Alert workflow: SLA breaches / overdue instructions / auto-close (every 6 h)
    schedule.every(6).hours.do(job_alert_sla_scan)

    logger.info(f"Scheduler started (instance: {INSTANCE_ID})")
    logger.info(f"Next run: {schedule.next_run()}")

    # Initial heartbeat
    update_heartbeat()

    # Run once on startup
    logger.info("Running initial ingestion...")
    job_ingest_irsa()

    logger.info("Catching up missed IRSA bulletins...")
    job_irsa_catchup()

    logger.info("Storing today's forecasts...")
    job_issue_forecasts()

    # The 6-hourly timer restarts with the process, so a laptop that runs an
    # hour a day would never reach it.
    logger.info("Checking for a new FFD bulletin...")
    job_ingest_ffd()

    logger.info("Checking WAI pipeline freshness...")
    job_wai_catchup()

    while True:
        try:
            schedule.run_pending()
        except Exception as exc:
            logger.exception(f"Scheduled job raised {exc}; scheduler loop continuing")
        time.sleep(60)
