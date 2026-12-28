# Station readings outside their own last-30-day range. Official readings only.
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from domain.unusual_readings import RULE, WINDOW_DAYS, station_days
from infrastructure.db.engine import get_session

router = APIRouter(tags=["Unusual readings"])

LEVEL_STATIONS = {1, 2, 3}  # the reports print a level only for these
RIVER_GAUGES = {9}  # one flow figure, no separate inflow and outflow

# One row per station and day: IRSA before FFD, the latest correction first.
# Simulator, scenario, synthetic and reanalysis rows never enter.
OFFICIAL_DAYS = text("""
    SELECT DISTINCT ON (o.asset_id, day)
           o.asset_id, a.canonical_name AS asset_name,
           (o.observed_at AT TIME ZONE 'UTC')::date AS day,
           o.water_level_ft, o.inflow_cusecs, o.outflow_cusecs, o.discharge_cusecs, o.source_authority
    FROM aquavision.water_observations o
    JOIN aquavision.water_assets a ON a.id = o.asset_id
    WHERE o.data_origin = 'REAL' AND o.source_authority IN ('IRSA', 'FFD/PMD')
      AND o.observed_at >= (
          SELECT MAX(observed_at) FROM aquavision.water_observations
          WHERE data_origin = 'REAL' AND source_authority IN ('IRSA', 'FFD/PMD')
      ) - make_interval(days => :days)
    ORDER BY o.asset_id, day, o.source_priority, o.id DESC
""")


def metrics_for(asset_id: int) -> list:
    if asset_id in RIVER_GAUGES:
        return ["outflow_cusecs"]
    flows = ["inflow_cusecs", "outflow_cusecs"]
    return ["level_ft", *flows] if asset_id in LEVEL_STATIONS else flows


def _number(value):
    return None if value is None else float(value)


def build(rows, days: int) -> dict:
    """Response from official rows ordered by station and day."""
    by_station: dict = {}
    for r in rows:
        outflow = r["outflow_cusecs"] if r["outflow_cusecs"] is not None else r["discharge_cusecs"]
        entry = by_station.setdefault(r["asset_id"], {"name": r["asset_name"], "rows": []})
        entry["rows"].append({
            "day": r["day"],
            "level_ft": _number(r["water_level_ft"]),
            "inflow_cusecs": _number(r["inflow_cusecs"]),
            "outflow_cusecs": _number(outflow),
            "source": "IRSA" if r["source_authority"] == "IRSA" else "FFD",
        })
    latest = max((e["rows"][-1]["day"] for e in by_station.values()), default=None)
    stations = []
    for asset_id, entry in sorted(by_station.items()):
        metrics = metrics_for(asset_id)
        judged = station_days(entry["rows"], metrics)
        stations.append({
            "asset_id": asset_id,
            "asset_name": entry["name"],
            "metrics": metrics,
            "days": [d for d in judged if d["day"] > latest - timedelta(days=days)],
        })
    return {"latest_day": latest, "rule": RULE, "stations": stations}


@router.get("/unusual-readings")
def unusual_readings(days: int = Query(30, ge=1, le=365), session: Session = Depends(get_session)):
    """Each station's official days, each judged against the 30 days before it."""
    rows = session.execute(OFFICIAL_DAYS, {"days": days + WINDOW_DAYS}).mappings().all()
    return build(rows, days)
