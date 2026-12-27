# application/use_cases/get_freshness.py
# How old each source's data really is, judged by the source's own timestamp
# (bulletin date, satellite month), never by when a page or a job last ran.
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from application.dtos import FreshnessResponse, SourceFreshness
from application.use_cases.get_wai_today import fetch_is_stale

LIVE, DELAYED, STALE, UNKNOWN = "LIVE", "DELAYED", "STALE", "UNKNOWN"
PKT = timezone(timedelta(hours=5))

# (live up to, delayed up to) in days; older is STALE. IRSA and FFD publish
# daily and yesterday's bulletin is the newest one for most of the day.
DAILY_LIMITS = (1, 3)
# Counted from the Monday a satellite week starts on.
WEEKLY_LIMITS = (14, 21)

QUERY = text(
    """
    WITH w AS (
        SELECT week_start_date, source_snapshot_mtime, quality_status
        FROM aquavision.water_indicators_weekly
        WHERE week_start_date = (SELECT max(week_start_date)
                                 FROM aquavision.water_indicators_weekly)
    ), s AS (
        SELECT week_start_date, data_status
        FROM aquavision.surface_water_weekly
        WHERE week_start_date = (SELECT max(week_start_date)
                                 FROM aquavision.surface_water_weekly)
    )
    SELECT
        (SELECT max((observed_at AT TIME ZONE 'UTC')::date)
           FROM aquavision.water_observations
          WHERE source_authority = 'IRSA' AND data_origin = 'REAL') AS irsa_date,
        (SELECT max(completed_at) FROM aquavision.pipeline_runs
          WHERE pipeline_type IN ('IRSA', 'IRSA_CATCHUP') AND status = 'SUCCESS') AS irsa_checked,
        (SELECT max(observed_at) FROM aquavision.water_ffd_observations) AS ffd_date,
        (SELECT max(completed_at) FROM aquavision.pipeline_runs
          WHERE pipeline_type = 'FFD' AND status = 'SUCCESS') AS ffd_checked,
        (SELECT max(week_start_date) FROM w) AS wai_month,
        (SELECT max(source_snapshot_mtime) FROM w) AS wai_fetched,
        (SELECT bool_or(quality_status = 'STALE') FROM w) AS wai_marked_stale,
        (SELECT bool_or(quality_status IS DISTINCT FROM 'VALID') FROM w) AS wai_provisional,
        (SELECT max(week_start_date) FROM s) AS surface_week,
        (SELECT bool_or(lower(data_status) = 'stale') FROM s) AS surface_marked_stale,
        (SELECT max(completed_at) FROM aquavision.pipeline_run_stages
          WHERE stage_name = 'fetch_surface_water' AND status = 'SUCCESS') AS surface_fetched
    """
)


def _utc(moment: Optional[datetime]) -> Optional[datetime]:
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def status_by_age(observed: Optional[date], today: date, limits: tuple[int, int]) -> str:
    if observed is None:
        return UNKNOWN
    age = (today - observed).days
    return LIVE if age <= limits[0] else DELAYED if age <= limits[1] else STALE


def _day(value: date) -> str:
    return f"{value.day} {value:%b %Y}"


def build_freshness(row, now: datetime) -> FreshnessResponse:
    """Turn the raw timestamps into one honest status per source."""
    today = now.astimezone(PKT).date()

    def daily(key: str, label: str, noun: str, observed, checked) -> SourceFreshness:
        return SourceFreshness(
            key=key, label=label,
            status=status_by_age(observed, today, DAILY_LIMITS),
            observed_on=observed, last_fetch_at=_utc(checked),
            period=f"{noun} {_day(observed)}" if observed else f"no {noun} on record",
        )

    month, wai_fetched = row["wai_month"], _utc(row["wai_fetched"])
    if month is None:
        wai_status, wai_period = UNKNOWN, "no month on record"
    else:
        provisional = bool(row["wai_provisional"])
        wai_period = f"{month:%B %Y}" + (" (provisional)" if provisional else "")
        if fetch_is_stale(wai_fetched, "STALE" if row["wai_marked_stale"] else None, now):
            wai_status = STALE
        elif month < today.replace(day=1):
            wai_status = DELAYED  # fetched on time, but the satellites lag
        else:
            wai_status = LIVE

    week = row["surface_week"]
    surface_status = status_by_age(week, today, WEEKLY_LIMITS)
    if week is not None and row["surface_marked_stale"]:
        surface_status = STALE

    return FreshnessResponse(
        checked_at=now,
        sources=[
            daily("irsa", "IRSA", "report", row["irsa_date"], row["irsa_checked"]),
            daily("ffd", "FFD", "bulletin", row["ffd_date"], row["ffd_checked"]),
            SourceFreshness(
                key="wai", label="WAI", status=wai_status, observed_on=month,
                last_fetch_at=wai_fetched, period=wai_period,
            ),
            SourceFreshness(
                key="surface_water", label="Surface water", status=surface_status,
                observed_on=week, last_fetch_at=_utc(row["surface_fetched"]),
                period=f"week of {_day(week)}" if week else "no week on record",
            ),
        ],
    )


class GetFreshnessUseCase:
    def __init__(self, session: Session):
        self._db = session

    def execute(self) -> FreshnessResponse:
        row = self._db.execute(QUERY).mappings().one()
        return build_freshness(row, datetime.now(timezone.utc))
