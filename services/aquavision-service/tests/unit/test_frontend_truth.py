"""Phase 4: what the dashboard says about age and totals must be true."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from application.use_cases.get_freshness import build_freshness
from application.use_cases.get_water_overview import GetWaterOverviewUseCase

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def _row(**changes):
    row = dict(
        irsa_date=date(2026, 12, 26), irsa_checked=NOW,
        ffd_date=date(2026, 12, 27), ffd_checked=NOW,
        wai_month=date(2026, 12, 1), wai_fetched=NOW - timedelta(hours=2),
        wai_marked_stale=False, wai_provisional=True,
        surface_week=date(2026, 12, 21), surface_marked_stale=False,
        surface_fetched=NOW,
    )
    return {**row, **changes}


def _sources(now=NOW, **changes):
    return {s.key: s for s in build_freshness(_row(**changes), now).sources}


@pytest.mark.parametrize("day, status", [
    (date(2026, 12, 26), "LIVE"),
    (date(2026, 12, 24), "DELAYED"),
    (date(2026, 12, 23), "STALE"),
    (None, "UNKNOWN"),
])
def test_irsa_status_follows_the_report_date(day, status):
    assert _sources(irsa_date=day)["irsa"].status == status


def test_an_october_bulletin_is_stale_even_if_checked_a_minute_ago():
    ffd = _sources(ffd_date=date(2026, 10, 15), ffd_checked=NOW)["ffd"]
    assert (ffd.status, ffd.period) == ("STALE", "bulletin 15 Oct 2026")


def test_today_is_counted_in_pakistan_time():
    # 20:00 UTC on the 26th is already the 27th in Pakistan
    now = datetime(2026, 12, 26, 20, 0, tzinfo=timezone.utc)
    assert _sources(now, irsa_date=date(2026, 12, 25))["irsa"].status == "DELAYED"


def test_wai_names_its_month_and_last_fetch():
    wai = _sources()["wai"]
    assert (wai.status, wai.period) == ("LIVE", "December 2026 (provisional)")
    assert wai.last_fetch_at == NOW - timedelta(hours=2)


@pytest.mark.parametrize("changes, status", [
    ({"wai_marked_stale": True}, "STALE"),
    ({"wai_fetched": NOW - timedelta(days=9)}, "STALE"),
    ({"wai_fetched": None}, "STALE"),
    ({"wai_month": date(2026, 11, 1)}, "DELAYED"),
    ({"wai_month": None}, "UNKNOWN"),
])
def test_wai_status(changes, status):
    assert _sources(**changes)["wai"].status == status


def test_surface_water_marked_stale_is_never_live():
    assert _sources()["surface_water"].status == "LIVE"
    assert _sources(surface_marked_stale=True)["surface_water"].status == "STALE"
    assert _sources(surface_week=None)["surface_water"].status == "UNKNOWN"


def _region(region_id, rain, anomaly, et=None, quality="PARTIAL"):
    return SimpleNamespace(
        region_id=region_id, week_start_date=date(2026, 12, 1), week_number=1, year=2026,
        surface_water_area_km2=None, rainfall_mm_30day=rain, rainfall_anomaly=anomaly,
        et_mm_8day=et, wai_score=50, severity="Stressed", updated_at=NOW,
        quality_status=quality,
    )


def _overview(rows):
    return GetWaterOverviewUseCase(
        SimpleNamespace(list_latest_week=lambda: rows),
        SimpleNamespace(count_by_status=lambda s: 0),
    ).execute()


def test_overview_rain_is_national_not_the_first_region():
    got = _overview([_region(1, 20.0, -10), _region(2, 0.0, -90), _region(3, 40.0, 5), _region(4, None, None)])
    assert (got.avg_rainfall_mm_30day, got.rainfall_regions, got.rainfall_below_normal_regions) == (20.0, 3, 2)
    assert got.avg_et_mm_8day is None and got.et_regions == 0
    assert got.is_provisional


def test_a_complete_month_is_not_provisional():
    assert not _overview([_region(1, 20.0, 0, et=8.0, quality="VALID")]).is_provisional


class _Session:
    """Records the statement and answers with fixed rows."""
    def __init__(self, rows=()):
        self.rows, self.sql = list(rows), ""

    def execute(self, statement):
        self.sql = str(statement)
        return self

    def __iter__(self):
        return iter(self.rows)

    def scalars(self):
        return self

    def all(self):
        return self.rows


def test_alert_summary_leaves_closed_alerts_out():
    from presentation.http.routers.operational import alert_summary
    got = alert_summary(_Session([
        ("NEW", "WATCH", 1), ("ESCALATED", "CRITICAL", 11), ("ACKNOWLEDGED", "CRITICAL", 1),
        ("RESOLVED", "WATCH", 93), ("AUTO_RESOLVED", "WATCH", 39), ("FALSE_OR_INVALID_DATA", "WATCH", 2),
    ]))
    assert got.open == 13
    assert got.open_by_severity == {"WATCH": 1, "CRITICAL": 12}
    assert got.by_status["AUTO_RESOLVED"] == 39


@pytest.mark.parametrize("kwargs, latest_only", [
    ({}, True), ({"asset_id": 3}, True), ({"history": True}, False),
    ({"target_date": "2026-10-06"}, False),
])
def test_ffd_returns_only_the_newest_bulletin_by_default(kwargs, latest_only):
    from presentation.http.routers.operational import list_ffd_observations
    session = _Session()
    list_ffd_observations(**{"asset_id": None, "target_date": None, "history": False, **kwargs}, session=session)
    assert ("max(" in session.sql) is latest_only


@pytest.mark.parametrize("open_only", [True, False])
def test_open_alerts_are_filtered_by_the_server(open_only):
    from presentation.http.routers.operational import list_alerts
    session = _Session()
    list_alerts(status=None, severity=None, asset_id=None, open_only=open_only, limit=50, session=session)
    assert (" IN " in session.sql) is open_only
