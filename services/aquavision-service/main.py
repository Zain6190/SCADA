# main.py
# AquaVision Service - FastAPI entrypoint.
# Exposes /water/* endpoints (gateway routes /water/* -> this service).
import logging
import sys
import time
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from config.settings import settings

# ─── Structured JSON Logging ───────────────────────────────────────────────
if settings.LOG_FORMAT == "json":
    try:
        from pythonjsonlogger.json import JsonFormatter
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter(
            fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
            rename_fields={"asctime": "timestamp", "levelname": "level", "name": "logger"},
        ))
        logging.basicConfig(level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO), handlers=[handler])
    except ImportError:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
else:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

logger = logging.getLogger("aquavision")

# ─── Rate Limiter ──────────────────────────────────────────────────────────
from presentation.http.rate_limit import limiter  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Verify DB connectivity + fill demo data if tables are empty.
    from infrastructure.db.engine import engine
    from infrastructure.db.seed import seed_if_empty

    with engine.connect():
        logger.info("DB connection OK")
    try:
        seed_if_empty()
    except Exception as exc:  # pragma: no cover - non-fatal for startup
        logger.warning("Seeding skipped: %s", exc)

    try:
        from infrastructure.ot.persist import seed_ot_catalog
        n = seed_ot_catalog()
        logger.info("Soft OT catalog ready (%s devices)", n)
    except Exception as exc:
        logger.warning("Soft OT catalog seed skipped: %s", exc)

    # Wire notification dispatcher
    from infrastructure.notifications.dispatcher import NotificationDispatcher
    from infrastructure.notifications.email_notifier import EmailNotifier
    from infrastructure.notifications.slack_notifier import SlackNotifier
    from infrastructure.db.engine import SessionLocal

    notifiers = []
    if settings.SMTP_HOST and settings.SMTP_USERNAME:
        notifiers.append(EmailNotifier(
            smtp_host=settings.SMTP_HOST,
            smtp_port=settings.SMTP_PORT,
            username=settings.SMTP_USERNAME,
            password=settings.SMTP_PASSWORD,
            from_addr=settings.SMTP_FROM or settings.SMTP_USERNAME,
            use_tls=settings.SMTP_USE_TLS,
        ))
        logger.info(f"Email notifier configured: {settings.SMTP_HOST}:{settings.SMTP_PORT}")

    if settings.SLACK_WEBHOOK_URL:
        notifiers.append(SlackNotifier(webhook_url=settings.SLACK_WEBHOOK_URL))
        logger.info("Slack notifier configured")

    if not notifiers:
        logger.warning("No notification channels configured (set SMTP_* or SLACK_WEBHOOK_URL env vars)")

    # Store dispatcher on app state for use by threshold engine
    db_session = SessionLocal()
    app.state.notification_dispatcher = NotificationDispatcher(db_session, notifiers)
    app.state.notification_notifiers = notifiers

    # Start background ingestion task (IRSA every 2 hours, FFD every 6 hours)
    async def background_ingestion():
        while True:
            try:
                from infrastructure.ingestion.irsa_downloader import auto_ingest_irsa
                logger.info("Background: Starting IRSA ingestion")
                # Downloads a PDF and writes rows synchronously. Run it on a
                # worker thread: on the event loop it froze every request for
                # the whole ingestion (~40s against a network database).
                result = await asyncio.to_thread(auto_ingest_irsa)
                logger.info("Background: IRSA ingestion complete: %s", result)
            except Exception as e:
                logger.warning("Background: IRSA ingestion failed: %s", e)

            await asyncio.sleep(2 * 3600)  # 2 hours

            try:
                from infrastructure.ingestion.ffd_ingest import ingest_ffd_bulletin
                logger.info("Background: Starting FFD ingestion")
                result = await asyncio.to_thread(ingest_ffd_bulletin)
                logger.info("Background: FFD ingestion complete: %s", result)
            except Exception as e:
                logger.warning("Background: FFD ingestion failed: %s", e)

    ingestion_task = None
    if settings.API_BACKGROUND_INGESTION:
        ingestion_task = asyncio.create_task(background_ingestion())
        logger.warning(
            "API background ingestion ON (API_BACKGROUND_INGESTION=true): this "
            "API instance will ingest IRSA/FFD itself. Do not run the local "
            "scheduler at the same time."
        )
    else:
        logger.info(
            "API background ingestion off (API_BACKGROUND_INGESTION=false); "
            "the local scheduler is the single ingestion owner"
        )

    async def background_ot_ticks():
        interval = max(15, int(settings.SOFT_OT_TICK_SECONDS))
        await asyncio.sleep(2)
        while True:
            try:
                from infrastructure.ot.persist import run_ot_tick
                # Worker thread: the tick touches the database, so on the loop
                # it stalled requests on a fixed cadence.
                result = await asyncio.to_thread(run_ot_tick, evaluate_thresholds=True)
                logger.info("Soft OT tick %s published=%s", result.get("ticks"), (result.get("publish") or {}).get("accepted"))
            except Exception as e:
                logger.warning("Soft OT tick failed: %s", e)
            await asyncio.sleep(interval)

    ot_task = None
    if settings.SOFT_OT_AUTO_TICK:
        ot_task = asyncio.create_task(background_ot_ticks())
        logger.info("Soft OT auto-tick on (every %ss wall / 15 min simulated)", settings.SOFT_OT_TICK_SECONDS)
    else:
        logger.info("Soft OT auto-tick off (SOFT_OT_AUTO_TICK=false); ticks run from the dashboard")

    async def keep_db_awake():
        """Hold the pooled connections open and the Neon compute running.

        Neon suspends an idle compute, and the next connection then pays ~65s
        to wake it — which lands on whoever opens the dashboard first. A cheap
        SELECT 1 every two minutes keeps both the socket and the compute warm.
        """
        from sqlalchemy import text

        def _ping() -> None:
            if engine is None:
                return
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))

        while True:
            await asyncio.sleep(settings.DB_KEEPALIVE_SECONDS)
            try:
                await asyncio.to_thread(_ping)
            except Exception as exc:  # pragma: no cover - diagnostics only
                logger.warning("DB keepalive failed: %s", exc)

    keepalive_task = None
    if settings.DB_KEEPALIVE:
        keepalive_task = asyncio.create_task(keep_db_awake())
        logger.info("DB keepalive started (SELECT 1 every %ss)", settings.DB_KEEPALIVE_SECONDS)
    else:
        logger.info("DB keepalive disabled (DB_KEEPALIVE=false); the compute may auto-suspend")

    yield

    if keepalive_task is not None:
        keepalive_task.cancel()
    if ingestion_task is not None:
        ingestion_task.cancel()
    if ot_task is not None:
        ot_task.cancel()
    db_session.close()


app = FastAPI(
    title=settings.APP_NAME,
    description="AquaVision AI - Water Monitoring & Early Warning (IBCP-SCADA)",
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

# ─── Middleware ─────────────────────────────────────────────────────────────
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

import re

_cors_origins = settings.cors_origin_list
_allow_all_vercel = bool(re.match(r"https://.*\.vercel\.app", _cors_origins[0])) if _cors_origins else False

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=r"https://.*\.vercel\.app|http://localhost:\d+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Request logging middleware
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.time()
    response = await call_next(request)
    duration_ms = round((time.time() - start) * 1000, 1)
    logger.info(
        "%s %s %s %sms",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    return response


# ─── Routers ───────────────────────────────────────────────────────────────
from presentation.http.routers import (  # noqa: E402
    alert_workflow,
    auth,
    channels,
    demo,
    flood_map,
    health,
    impact,
    indicators,
    map_data,
    operational,
    overview,
    predictions,
    regions,
    registry,
    reports,
    sensors,
    ot,
    stream,
    surface_water,
    validation,
    wai,
)
from ml.prediction_api import router as ml_router
from ml.prediction_api_v2 import router as ml_v2_router
from presentation.http.routers.prediction_pipeline import router as prediction_pipeline_router
from presentation.http.routers.stress_alerts import router as stress_alerts_router
from presentation.http.routers.ml_api import router as ml_api_router

WATER_PREFIX = "/water"
TAG = ["AquaVision"]

app.include_router(auth.router)
app.include_router(health.router)
app.include_router(validation.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(registry.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(overview.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(map_data.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(indicators.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(predictions.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(wai.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(demo.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(reports.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(operational.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(regions.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(ml_router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(ml_v2_router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(stress_alerts_router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(impact.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(flood_map.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(sensors.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(ot.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(channels.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(prediction_pipeline_router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(ml_api_router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(alert_workflow.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(stream.router, prefix=WATER_PREFIX, tags=TAG)
app.include_router(surface_water.router, prefix=WATER_PREFIX, tags=TAG)

# Workflow domain errors -> HTTP status codes
from infrastructure.alerts.workflow import WorkflowError  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402


@app.exception_handler(WorkflowError)
async def _workflow_error_handler(request: Request, exc: WorkflowError):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.get("/")
async def root():
    return {
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "status": "operational",
        "docs": "/docs",
    }
