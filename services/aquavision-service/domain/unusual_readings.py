"""Is a station's reading outside what it has been in the last 30 days?

This replaced an Isolation Forest per station. That model was trained on
simulator, reanalysis and official rows mixed together, read a missing level as
0 ft, and flagged 45 of Chashma's 45 readings in a month. 138 official days are
too few for a model; a range anyone can check is enough.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional

WINDOW_DAYS = 30
MIN_READINGS = 10
# A reading must be clearly outside the range, not one step past its edge.
FLOW_MARGIN = 0.20
MIN_FLOW_MARGIN_CUSECS = 2_000.0
LEVEL_MARGIN_FT = 2.0

RULE = {
    "window_days": WINDOW_DAYS,
    "min_readings": MIN_READINGS,
    "flow_margin_pct": round(FLOW_MARGIN * 100),
    "min_flow_margin_cusecs": MIN_FLOW_MARGIN_CUSECS,
    "level_margin_ft": LEVEL_MARGIN_FT,
}


def _margin(metric: str, edge: float) -> float:
    if metric == "level_ft":
        return LEVEL_MARGIN_FT
    return max(MIN_FLOW_MARGIN_CUSECS, FLOW_MARGIN * edge)


def judge(metric: str, value: Optional[float], earlier: List[float]) -> Dict[str, Any]:
    """Compare one value with the earlier ones. `low`/`high` are what was actually seen."""
    if value is None:
        return {"value": None, "low": None, "high": None, "status": "NOT_REPORTED"}
    if len(earlier) < MIN_READINGS:
        return {"value": value, "low": None, "high": None, "status": "TOO_FEW"}
    low, high = min(earlier), max(earlier)
    status = "USUAL"
    if value > high + _margin(metric, high):
        status = "HIGH"
    elif value < low - _margin(metric, low):
        status = "LOW"
    return {"value": value, "low": low, "high": high, "status": status}


def station_days(rows: Iterable[Dict[str, Any]], metrics: List[str]) -> List[Dict[str, Any]]:
    """Judge every day of one station. `rows`: one official reading per day, oldest first.

    A day is compared only with the 30 calendar days before it, never with
    itself or a later day.
    """
    days: List[Dict[str, Any]] = []
    history: List[Dict[str, Any]] = []
    for row in rows:
        day: date = row["day"]
        history = [h for h in history if h["day"] >= day - timedelta(days=WINDOW_DAYS)]
        readings = {
            m: judge(m, row.get(m), [h[m] for h in history if h.get(m) is not None])
            for m in metrics
        }
        days.append({"day": day, "source": row.get("source"), "readings": readings})
        history.append(row)
    return days
