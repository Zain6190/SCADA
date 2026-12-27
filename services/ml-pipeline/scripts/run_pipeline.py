"""
scripts/run_pipeline.py
AquaVision - Orchestrated weekly water pipeline with full run observability.

Every execution is recorded in aquavision.pipeline_runs with a status lifecycle:

    QUEUED -> RUNNING -> SUCCESS | PARTIAL_SUCCESS | FAILED
             (operator abort before RUNNING: CANCELLED)

Per-stage outcomes land in aquavision.pipeline_run_stages (status, counts,
timing, log path). Logs are written under logs/<run_id>/<stage>.log so history
is preserved per run.

Safeguards:
    - Postgres advisory lock (PIPELINE_LOCK_KEY) so two invocations can never
      run the pipeline concurrently - a second process aborts at startup.
    - Per-stage subprocess timeout (PIPELINE_STAGE_TIMEOUT seconds) so a hung
      stage can never leave a run stuck in RUNNING forever.
    - Stale-run sweep at startup: any RUNNING run older than
      PIPELINE_STALE_AFTER is auto-failed before a new run starts.
    - Data-integrity gate for the GEE source: if GEE cannot be read (no key, bad
      key, GEE error) or the last successful fetch is older than
      PIPELINE_MAX_CACHE_DAYS, no value is written. Only the newest period is
      marked STALE, later stages are SKIPPED and the run is FAILED (exit code 1)
      so the scheduler retries the next day. The age gate also covers runs
      without --with-fetch and single stages.

Stages (each is idempotent - upserts, so re-runs never duplicate rows):

    [optional] gee_fetch            refresh Data/raw/region_features.csv from GEE
    [optional] fetch_fallbacks      labelled IMERG rainfall / MOD16A2 ET for gaps
    sync_indicators                 real WAI indicators -> water_indicators_weekly
    fetch_surface_water             Sentinel-2 NDWI fetch -> surface_water.csv
    sync_surface_water              NDWI/MNDWI water area -> surface_water_weekly
    propagate_surface_water         water area + change -> water_indicators_weekly
    compute_spi                     SPI (Standardized Precipitation Index) from rainfall
    predict_weekly                  XGBoost forecast   -> water_predictions_weekly
    run_risk_alerts                 MODEL alerts       -> water_alerts
    [optional] validate_preds       score forecasts against closed actuals

fetch_smap and fetch_fallbacks are extras: their failure is a warning. If
fetch_surface_water fails, its two dependent stages are skipped and the newest
surface-water week is marked stale; WAI does not use that data. validate_preds
is a no-op until a forecast period closes.

Usage (run from services/ml-pipeline):
    python -m scripts.run_pipeline                    # core stages, no fetch
    python -m scripts.run_pipeline --with-fetch       # refresh GEE features first
    python -m scripts.run_pipeline --stage sync_indicators   # single stage
    python -m scripts.run_pipeline --trigger MANUAL
"""
from __future__ import annotations

import functools
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from gee.credentials import credential_problem
from gee.fetch_state import last_fetch, record_fetch

ML_ROOT = Path(__file__).resolve().parent.parent
DB_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg2://postgres:1234@localhost:5433/ibcp_scada"
)
PIPELINE_NAME = "wai_weekly_pipeline"  # pipeline_runs.pipeline_type is varchar(20)
CODE_VERSION = os.getenv("GEE_CODE_VERSION", "1.0.0")
SOURCE_VERSION = os.getenv("GEE_SOURCE_VERSION", "GEE-CHIRPS/ERA5-JRC-2026.8")
LOG_DIR = ML_ROOT / "logs"
LOCK_KEY = int(os.getenv("PIPELINE_LOCK_KEY", "1463592275"))  # stable bigint advisory-lock key
STAGE_TIMEOUT = int(os.getenv("PIPELINE_STAGE_TIMEOUT", "1800"))  # seconds per stage
STALE_AFTER = os.getenv("PIPELINE_STALE_AFTER", "2 hours")
MAX_CACHE_DAYS = int(os.getenv("PIPELINE_MAX_CACHE_DAYS", "7"))  # max days since the last real GEE fetch
RAW_CSV = ML_ROOT / "Data" / "raw" / "region_features.csv"
SURFACE_WATER_CSV = ML_ROOT / "Data" / "raw" / "surface_water.csv"

STAGES = ["sync_indicators", "fetch_surface_water", "sync_surface_water",
          "propagate_surface_water", "compute_spi", "predict_weekly",
          "run_risk_alerts", "validate_preds"]
# Stages that read region_features.csv and publish from it.
FEATURE_STAGES = {"sync_indicators", "compute_spi", "predict_weekly", "run_risk_alerts"}
# Stages that publish the result of fetch_surface_water.
SURFACE_STAGES = {"sync_surface_water", "propagate_surface_water"}
# Training is never part of a scheduled run: a new model must be compared with
# the live one first. Run by hand: --stage build_dataset / train_wai / train_anomaly
DB_WAIT = float(os.getenv("PIPELINE_DB_WAIT", "300"))  # seconds to wait out a network drop
DB_WAIT_STEP = 10.0
STAGE_TRIES = 3  # only for stages that lost the network
RETRY_PAUSE = float(os.getenv("PIPELINE_RETRY_PAUSE", "30"))  # seconds, times the attempt number
# What a stage prints when it lost the network, as opposed to a real error.
NETWORK_ERRORS = ("could not translate host name", "could not connect to server",
                  "connection to server", "SSL SYSCALL error", "SSL connection has been closed",
                  "server closed the connection", "Connection timed out",
                  # the same from the Google and Open-Meteo clients
                  "Failed to resolve", "Unable to find the server", "Max retries exceeded")
EXIT_BUSY = 3  # another run holds the lock; nothing was done
MODULE_OVERRIDES = {"build_dataset": "gee.build_dataset",
                    "train_wai": "models.train_wai",
                    "train_anomaly": "models.train_anomaly",
                    "validate_preds": "scripts.validate_predictions"}

_engine = None


def engine():
    global _engine
    if _engine is None:
        _engine = create_engine(DB_URL, pool_pre_ping=True)
    return _engine


def wait_for_db(limit: float = DB_WAIT) -> bool:
    """Wait until the database accepts a new connection, up to `limit` seconds.

    Every stage is a new process that looks the host up again. A pooled
    connection can stay alive while that lookup fails, so it proves nothing.
    """
    deadline = time.monotonic() + limit
    fresh = create_engine(DB_URL, poolclass=NullPool)
    while True:
        try:
            with fresh.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except OperationalError as exc:
            if time.monotonic() >= deadline:
                return False
            print(f"[pipeline] database unreachable, waiting ({type(exc.orig).__name__})")
            time.sleep(DB_WAIT_STEP)


def survives_drops(write):
    """Repeat one bookkeeping write after a network drop.

    A fetch takes ~15 minutes; one lost connection while recording it used to
    throw the whole run away.
    """
    @functools.wraps(write)
    def wrapped(*args, **kwargs):
        try:
            return write(*args, **kwargs)
        except OperationalError:
            if not wait_for_db():
                raise
            return write(*args, **kwargs)
    return wrapped


def next_run_id(conn) -> str:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    n = conn.execute(
        text(
            "SELECT count(*) FROM aquavision.pipeline_runs WHERE run_id LIKE :p"
        ).bindparams(p=f"RUN-{day}-%")
    ).scalar() or 0
    return f"RUN-{day}-{n + 1:03d}"


def create_run(trigger: str) -> tuple[int, str]:
    with engine().begin() as conn:
        run_id = next_run_id(conn)
        row = conn.execute(
            text(
                """
                INSERT INTO aquavision.pipeline_runs
                    (run_id, pipeline_type, status, trigger_type,
                     code_version, source_version, log_path, started_at)
                VALUES (:run_id, :name, 'QUEUED', :trigger, :code, :src,
                        :log_dir, now())
                RETURNING id
                """
            ),
            {"name": PIPELINE_NAME, "run_id": run_id, "trigger": trigger,
             "code": CODE_VERSION, "src": SOURCE_VERSION,
             "log_dir": str(LOG_DIR)},
        ).first()
        return row[0], run_id


@survives_drops
def update_run(run_pk: int, **fields) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = :{k}" for k in fields)
    fields["id"] = run_pk
    with engine().begin() as conn:
        conn.execute(text(f"UPDATE aquavision.pipeline_runs SET {sets} WHERE id = :id"), fields)


def acquire_lock(conn) -> bool:
    """Non-blocking Postgres advisory lock - false means a run is in progress."""
    return bool(conn.execute(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}
    ).scalar())


def release_lock(conn) -> None:
    try:
        conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
    except Exception as exc:
        print(f"[pipeline] advisory unlock failed ({exc}); dropping pool - "
              "Postgres frees the advisory lock when its session ends")
        global _engine
        if _engine is not None:
            _engine.dispose()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def sweep_stale_runs(stale_after: str = STALE_AFTER) -> int:
    """Auto-fail runs stuck in RUNNING longer than stale_after (self-healing)."""
    with engine().begin() as conn:
        n = conn.execute(
            text(
                """
                UPDATE aquavision.pipeline_runs
                SET status = 'FAILED',
                    error_message = COALESCE(error_message, '')
                                     || ' [auto-failed: exceeded ' || :stale || ']',
                    completed_at = now()
                WHERE status = 'RUNNING'
                  AND started_at < now() - (:stale)::interval
                """
            ),
            {"stale": stale_after},
        ).rowcount
    return n


def cancel_run(run_pk: int) -> bool:
    """Abort a QUEUED run before it starts (no-op if already RUNNING/terminal)."""
    with engine().begin() as conn:
        res = conn.execute(
            text(
                """
                UPDATE aquavision.pipeline_runs
                SET status = 'CANCELLED', completed_at = now()
                WHERE id = :id AND status = 'QUEUED'
                """
            ),
            {"id": run_pk},
        )
        return res.rowcount == 1


def csv_mtime() -> float | None:
    """Epoch mtime of the raw features CSV, or None if it doesn't exist."""
    try:
        return RAW_CSV.stat().st_mtime
    except FileNotFoundError:
        return None


def stale_reason() -> str | None:
    """Why the raw features are too old to publish, or None when fresh.

    Measured from the last successful GEE fetch, never from the file's mtime.
    """
    fetched_at = last_fetch(RAW_CSV)
    if fetched_at is None:
        return "no record of a successful GEE fetch for this CSV"
    age = (datetime.now(timezone.utc) - fetched_at).total_seconds() / 86400.0
    if age > MAX_CACHE_DAYS:
        return f"last successful GEE fetch was {age:.1f} days ago (limit {MAX_CACHE_DAYS})"
    return None


@survives_drops
def mark_latest_stale(table: str = "water_indicators_weekly") -> int:
    """Flag only the newest period as stale. No value and no older period changes."""
    sets = {
        "water_indicators_weekly": "quality_status = 'STALE', data_status = 'Stale'",
        "surface_water_weekly": "data_status = 'stale'",
    }[table]
    with engine().begin() as conn:
        return conn.execute(text(
            f"UPDATE aquavision.{table} SET {sets} WHERE week_start_date = "
            f"(SELECT max(week_start_date) FROM aquavision.{table})"
        )).rowcount


@survives_drops
def record_skipped_stage(run_pk: int, run_id: str, stage: str, log_path: str,
                         reason: str) -> None:
    """Record a stage that was intentionally not executed (e.g. no GEE creds)."""
    now = datetime.now(timezone.utc)
    with engine().begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO aquavision.pipeline_run_stages
                    (run_id, stage_name, status, started_at, completed_at,
                     records_fetched, records_stored, records_skipped,
                     records_invalid, warning_count, error_message, log_path)
                VALUES (:run_id, :stage, 'SKIPPED', :started, :started,
                        0, 0, 0, 0, 0, :reason, :log)
                """
            ),
            {"run_id": run_id, "stage": stage,
             "started": now, "reason": reason, "log": log_path},
        )


@survives_drops
def record_stage(run_pk: int, run_id: str, stage: str, summary: dict,
                 log_path: str, started: datetime, finished: datetime) -> None:
    with engine().begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO aquavision.pipeline_run_stages
                    (run_id, stage_name, status, started_at, completed_at,
                     records_fetched, records_stored, records_skipped,
                     records_invalid, warning_count, error_message, log_path)
                VALUES (:run_id, :stage, :status, :started, :finished,
                        :read, :written, :skipped, 0, :warn, :err_msg, :log)
                """
            ),
            {"run_id": run_id, "stage": stage,
             "status": summary["status"], "started": started, "finished": finished,
             "read": summary["records_read"], "written": summary["records_written"],
             "skipped": summary["records_skipped"], "warn": summary["warning_count"],
             "err_msg": "stage failed" if summary["error_count"] else "",
             "log": log_path},
        )


def run_stage(run_pk: int, run_id: str, stage: str, module: str | None = None,
              env_extra: dict | None = None) -> dict:
    """Run a stage as a subprocess, capture per-run logs, record the stage row."""
    started = datetime.now(timezone.utc)
    log = LOG_DIR / run_id / f"{stage}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", module or f"scripts.{stage}"]
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    print(f"[pipeline:{run_id}] starting stage: {stage}")
    for attempt in range(1, STAGE_TRIES + 1):
        try:
            with log.open("w", encoding="utf-8") as fh:
                proc = subprocess.run(cmd, cwd=str(ML_ROOT), stdout=fh,
                                      stderr=subprocess.STDOUT, text=True,
                                      env=env, timeout=STAGE_TIMEOUT)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            code = -1
            with log.open("a", encoding="utf-8") as fh:
                fh.write(f"\n[pipeline] stage exceeded {STAGE_TIMEOUT}s timeout\n")
        output = log.read_text(encoding="utf-8", errors="replace")
        # stages are idempotent, so one that only lost the network can run again
        lost_network = code > 0 and any(e in output for e in NETWORK_ERRORS)
        if not lost_network or attempt == STAGE_TRIES:
            break
        time.sleep(RETRY_PAUSE * attempt)  # let a flapping connection settle
        if not wait_for_db():
            break
        print(f"[pipeline:{run_id}] {stage} lost the network; trying again")
    finished = datetime.now(timezone.utc)

    summary = _parse_stage(stage, output, code)
    summary["status"] = (
        "FAILED" if code != 0 else
        ("PARTIAL_SUCCESS" if summary["warning_count"] > 0 else "SUCCESS")
    )
    summary["output"] = output
    record_stage(run_pk, run_id, stage, summary, str(log), started, finished)
    return summary


def _parse_stage(stage: str, output: str, code: int) -> dict:
    summary: dict = {
        "status": "SUCCESS" if code == 0 else "FAILED",
        "records_read": 0, "records_written": 0, "records_skipped": 0,
        "warning_count": 0, "error_count": 0,
    }
    pats = {
        "records_read": r"Read (\d+) rows",
        "records_written": {
            "sync_indicators": r"Upserted (\d+) indicator rows",
            "sync_surface_water": r"(\d+) inserted",
            "fetch_surface_water": r"Wrote (\d+) rows ->",
            "propagate_surface_water": r"Propagated (\d+) rows",
            "compute_spi": r"Updated (\d+) rows",
            "predict_weekly": r"Wrote (\d+) predictions",
            "run_risk_alerts": r"Wrote (\d+) alerts",
            "validate_preds": r"Validated (\d+) predictions",
            "gee_fetch": r"Wrote (\d+) rows ->",
        },
        "records_skipped": {"sync_indicators": r"Skipped (\d+) invalid rows"},
        "warning_count": {"sync_indicators": r"PARTIAL \(incomplete\) periods: (\d+)"},
    }
    for key, mapping in pats.items():
        if isinstance(mapping, str):
            m = re.search(mapping, output)
        else:
            m = re.search(mapping.get(stage, r"(?!x)x"), output)
        if m:
            summary[key] = int(m.group(1))
    if code != 0:
        summary["error_count"] = 1
    return summary


def fetch_features(run_pk: int, run_id: str, stage_results: list[dict],
                   warnings: list[str]) -> str | None:
    """Refresh the raw CSV from GEE. Returns the problem, or None on success."""
    before = csv_mtime()
    summary = run_stage(run_pk, run_id, "gee_fetch", module="gee.gee_fetch")
    fetched_at = datetime.now(timezone.utc)
    stage_results.append(summary)
    if summary["status"] == "FAILED":
        lines = [ln.strip() for ln in summary["output"].splitlines() if ln.strip()]
        return f"gee_fetch failed: {lines[-1][:200] if lines else 'no output'}"
    if csv_mtime() in (None, before):
        return "gee_fetch ran but did not refresh the CSV"

    # Extras: the CHIRPS/ERA5 refresh stands on its own without them.
    # Older soil moisture is already in the CSV; asking for all of it since 2021
    # took five minutes every week.
    header = RAW_CSV.open(encoding="utf-8").readline()
    recent = (fetched_at - timedelta(days=100)).strftime("%Y-%m-01")
    smap_env = {"GEE_START_DATE": recent} if "sm_rootzone" in header else None
    for stage, module, env, note in (
        ("fetch_smap", "gee.fetch_smap", smap_env, "soil moisture not refreshed"),
        ("fetch_fallbacks", "gee.fetch_fallbacks", {"FALLBACK_RECENT": "1"},
         "primary indicators still published"),
    ):
        extra = run_stage(run_pk, run_id, stage, module=module, env_extra=env)
        if extra["status"] == "FAILED":
            extra["error_count"] = 0
            warnings.append(f"{stage} failed; {note}")
        stage_results.append(extra)
    record_fetch(RAW_CSV, fetched_at)
    return None


def finalize(run_pk: int, run_id: str, stages: list[dict], data_period: str | None,
             warnings: list[str], errors: list[str]) -> str:
    written = sum(s["records_written"] for s in stages)
    skipped = sum(s["records_skipped"] for s in stages)
    read = sum(s["records_read"] for s in stages)
    warn_n = sum(s["warning_count"] for s in stages)
    err_n = sum(s["error_count"] for s in stages)

    if errors:
        status = "FAILED"
    elif warnings or warn_n > 0:
        status = "PARTIAL_SUCCESS"
    else:
        status = "SUCCESS"

    # keep notes appended earlier (e.g. SKIPPED stages) alongside hard errors
    existing = None
    with engine().connect() as conn:
        existing = conn.execute(
            text("SELECT error_message FROM aquavision.pipeline_runs WHERE id = :id"),
            {"id": run_pk},
        ).scalar()
    parts = [p for p in (existing, "; ".join(errors[:5])) if p]
    notes = [w for w in warnings if "STALE" in w]
    parts += notes
    error_message = " | ".join(parts) or None
    update_run(
        run_pk,
        status=status,
        completed_at=datetime.now(timezone.utc),
        error_message=error_message,
        log_path=str(LOG_DIR / run_id),
    )
    print(f"[pipeline:{run_id}] final status: {status} "
          f"(written={written} skipped={skipped} warnings={warn_n + len(warnings)} errors={err_n})")
    return status


def main() -> None:
    args = [a for a in sys.argv[1:]]
    with_fetch = "--with-fetch" in args
    single = None
    if "--stage" in args:
        single = args[args.index("--stage") + 1]
    trigger = "MANUAL"
    if "--trigger" in args:
        trigger = args[args.index("--trigger") + 1]
    elif os.getenv("PIPELINE_TRIGGER"):
        trigger = os.getenv("PIPELINE_TRIGGER")
    else:
        trigger = "SCHEDULED" if with_fetch else "BOOTSTRAP"

    # self-heal any previous run that got stuck in RUNNING
    stale = sweep_stale_runs()
    if stale:
        print(f"[pipeline] auto-failed {stale} stale RUNNING run(s)")

    # single global lock: refuse to start if another invocation is mid-run
    lock_conn = engine().connect()
    if not acquire_lock(lock_conn):
        print("[pipeline] another run is in progress; aborting this invocation")
        lock_conn.close()
        sys.exit(EXIT_BUSY)

    try:
        run_pk, run_id = create_run(trigger)
    except Exception as exc:  # noqa: BLE001
        print(f"[pipeline] could not create pipeline run: {exc}")
        release_lock(lock_conn)
        lock_conn.close()
        sys.exit(1)

    try:
        update_run(run_pk, status="RUNNING", log_path=str(LOG_DIR / run_id))
        print(f"[pipeline:{run_id}] queued -> running ({trigger})")

        stages = [single] if single else (["gee_fetch"] + STAGES if with_fetch else STAGES)
        stage_results: list[dict] = []
        warnings: list[str] = []
        errors: list[str] = []
        data_period: str | None = None

        def skip(stage: str, reason: str) -> None:
            log = LOG_DIR / run_id / f"{stage}.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(f"[{stage}] SKIPPED - {reason}\n", encoding="utf-8")
            record_skipped_stage(run_pk, run_id, stage, str(log), reason)

        blocked: str | None = None  # once set, no later stage runs
        surface_ok = True

        for stage in stages:
            if blocked:
                skip(stage, blocked)
                continue

            if stage == "gee_fetch":
                problem = credential_problem()
                if problem:
                    skip(stage, problem)
                else:
                    problem = fetch_features(run_pk, run_id, stage_results, warnings)
                if problem:
                    n = mark_latest_stale()
                    errors.append(f"STALE: {problem}; {n} newest WAI rows marked STALE, "
                                  "no values written")
                    blocked = "GEE data was not refreshed"
                continue

            if stage in FEATURE_STAGES:
                # also covers runs without --with-fetch and single stages
                problem = stale_reason()
                if problem:
                    n = mark_latest_stale()
                    errors.append(f"STALE: {problem}; {n} newest WAI rows marked STALE, "
                                  "no values written")
                    blocked = "GEE data is stale"
                    skip(stage, blocked)
                    continue

            if stage == "fetch_surface_water":
                problem = credential_problem()
                if problem:
                    skip(stage, problem)
                else:
                    sw = run_stage(run_pk, run_id, stage, module="gee.surface_water")
                    if sw["status"] == "FAILED":
                        sw["error_count"] = 0
                        problem = "fetch_surface_water failed"
                    stage_results.append(sw)
                if problem:
                    # WAI does not use this data, so the run goes on without it;
                    # the catch-up job retries because this stage did not succeed
                    surface_ok = False
                    n = mark_latest_stale("surface_water_weekly")
                    warnings.append(f"STALE: surface water: {problem}; {n} newest rows marked stale")
                continue

            if stage in SURFACE_STAGES and not surface_ok:
                skip(stage, "surface water was not refreshed")
                continue

            summary = run_stage(run_pk, run_id, stage, module=MODULE_OVERRIDES.get(stage))
            stage_results.append(summary)
            if stage == "validate_preds" and summary["status"] == "FAILED":
                # optional stage: a scoring failure must not fail a run whose
                # core outputs (indicators, predictions) are already written
                summary["error_count"] = 0
                warnings.append("validate_preds failed; closed-week scoring "
                                "skipped for this run")
                continue
            if stage == "sync_indicators":
                m = re.search(r"across (\d{4}-\d{2}-\d{2}) \.\. (\d{4}-\d{2}-\d{2})",
                              summary["output"])
                if m:
                    data_period = m.group(2)[:7]
            if summary["status"] == "FAILED":
                errors.append(f"{stage} failed (stage status {summary['status']})")
                blocked = f"{stage} failed"

        failed = finalize(run_pk, run_id, stage_results, data_period, warnings,
                          errors) == "FAILED"
    except Exception as exc:  # noqa: BLE001 - any failure must be observable
        print(f"[pipeline] unexpected failure: {exc}")
        try:
            update_run(run_pk, status="FAILED", completed_at=datetime.now(timezone.utc),
                       error_message=f"unexpected: {exc}")
        except Exception:  # noqa: BLE001 - DB may be down
            pass
        failed = True
    finally:
        release_lock(lock_conn)
        lock_conn.close()
    if failed:
        # non-zero exit so the scheduler wrapper records FAILED, not SUCCESS
        sys.exit(1)


if __name__ == "__main__":
    main()
