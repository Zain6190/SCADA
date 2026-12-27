"""Per-asset forecast reliability, scored from live forecasts.

A model with one scored forecast or a 700% MAPE must never render with the
same confidence as a validated one — the dashboard badges come from here.
Tiers are deliberately conservative: without a track record a model is
"not yet validated", not "good".
"""
from typing import Dict, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

VALIDATED = "VALIDATED"
TRACKING = "TRACKING"
LOW_CONFIDENCE = "LOW_CONFIDENCE"
UNRELIABLE = "UNRELIABLE"
UNPROVEN = "UNPROVEN"

MIN_FOR_TIERS = 5
MIN_FOR_VALIDATED = 14
LOW_MAPE = 40.0
HIGH_MAPE = 100.0

VALID_TONES = {"neutral", "info", "ok", "warn", "crit"}


def assess_reliability(n: int, mape: Optional[float]) -> Dict[str, str]:
    """Tier one asset's scored-forecast history (pure).

    Args:
        n: number of live scored forecasts on record.
        mape: mean absolute percentage error, or None when unscored.

    Returns:
        dict with tier, label and badge tone (tone matches ui/badge TONES).
    """
    if n < MIN_FOR_TIERS or mape is None:
        return {"tier": UNPROVEN, "label": "Not yet validated", "tone": "neutral"}
    if mape > HIGH_MAPE:
        return {"tier": UNRELIABLE, "label": "High error", "tone": "crit"}
    if mape > LOW_MAPE:
        return {"tier": LOW_CONFIDENCE, "label": "Low accuracy", "tone": "warn"}
    if n < MIN_FOR_VALIDATED:
        return {"tier": TRACKING, "label": "Early tracking", "tone": "info"}
    return {"tier": VALIDATED, "label": "Validated", "tone": "ok"}


def fetch_reliability(session: Session, series: str = "dashboard") -> Dict[str, dict]:
    """Reliability record for every active asset, keyed by asset id string.

    Counts live forecasts of one series only (see ml.forecast_ledger); backtest
    rows never enter the track record.
    """
    from ml.forecast_ledger import SCORED, verify

    scored: Dict[int, list] = {}
    for r in verify(session, series):
        if r["status"] == SCORED and r["actual"] > 0:
            scored.setdefault(r["asset_id"], []).append(r)

    assets: Dict[str, dict] = {}
    for asset_id, name in session.execute(text(
        "SELECT id, canonical_name FROM aquavision.water_assets WHERE is_active ORDER BY id"
    )).all():
        rows = scored.get(asset_id, [])
        n = len(rows)
        mape = round(sum(abs(r["error"]) / r["actual"] for r in rows) / n * 100, 1) if n else None
        days = [r["target_date"] for r in rows]
        assets[str(asset_id)] = {
            "asset_id": asset_id,
            "asset_name": name,
            "n": n,
            "mape_pct": mape,
            "first_scored": min(days).isoformat() if days else None,
            "last_scored": max(days).isoformat() if days else None,
            **assess_reliability(n, mape),
        }
    return assets
