# config/settings.py
# AquaVision service configuration - env-driven, no hard-coded secrets.
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Service
    APP_NAME: str = "aquavision-service"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False

    # Database
    DATABASE_URL: str = ""
    DB_ECHO: bool = False

    # Ping the database every DB_KEEPALIVE_SECONDS so a serverless Postgres
    # (Neon) never auto-suspends underneath us — waking a suspended compute
    # costs ~65s, paid by whoever opens the dashboard first.
    # Set DB_KEEPALIVE=false where the compute should be allowed to sleep,
    # e.g. a host left running 24/7 on a metered free tier.
    DB_KEEPALIVE: bool = True
    DB_KEEPALIVE_SECONDS: int = 120

    # Soft OT background ticking. Off by default: the twin keeps its state in
    # process memory, so every API instance pointed at the same database (a
    # teammate's laptop, a hosted copy) ran its own twin and they kept undoing
    # each other's scenario alerts. Ticks are driven by the "Run tick" button
    # unless a single designated instance turns this on.
    SOFT_OT_AUTO_TICK: bool = False
    SOFT_OT_TICK_SECONDS: int = 60

    # API-instance background ingestion (IRSA/FFD loop inside main.py).
    # Off by default and must stay off in the cloud: the local scheduler
    # (scheduler/main.py) is the single ingestion owner. Every API instance
    # running its own unlocked loop caused duplicate ingestion and advisory
    # locks held by cloud connections blocking the local scheduler.
    # Only turn this on for a lone local API with no scheduler running.
    API_BACKGROUND_INGESTION: bool = False

    # Deployment environment label surfaced by /health/live (e.g. local,
    # railway). Never put secrets here.
    ENVIRONMENT: str = ""

    # Schemas
    AQUAVISION_SCHEMA: str = "aquavision"
    SHARED_SCHEMA: str = "shared"
    SYSTEM_SCHEMA: str = "system"

    # CORS - accepts comma-separated string or JSON array
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000,https://ibcp-scada.vercel.app,https://scada-m6gxe16px-odywk.vercel.app,https://scada-mu.vercel.app,https://scada-swart.vercel.app"

    @property
    def cors_origin_list(self) -> list[str]:
        import json
        try:
            parsed = json.loads(self.CORS_ORIGINS)
            if isinstance(parsed, list):
                return parsed
        except (json.JSONDecodeError, TypeError):
            pass
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    # JWT Auth
    JWT_SECRET: str = "change-me-in-production-use-openssl-rand-hex-32"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 480  # 8 hours

    # Rate Limiting (requests per minute per IP)
    RATE_LIMIT_PER_MINUTE: int = 120
    RATE_LIMIT_AUTH_PER_MINUTE: int = 10

    # Notifications - Email
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_USE_TLS: bool = True
    ALERT_RECIPIENTS: str = ""  # Comma-separated email addresses

    # Notifications - Slack
    SLACK_WEBHOOK_URL: str = ""

    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"  # "json" or "text"


settings = Settings()
