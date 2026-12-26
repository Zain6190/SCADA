"""
scripts/sync_indicators.py
AquaVision - Populate aquavision.water_indicators_weekly from REAL GEE data.

This is the missing link that makes the live app serve actual satellite-derived
indicators instead of the seed_if_empty() demo rows:

  * Reads Data/raw/region_features.csv (CHIRPS rain, ERA5-Land ET, JRC water,
    Sentinel-2 NDVI) produced by gee.gee_fetch.
  * Computes WAI + severity with the SAME transparent composite as
    gee/build_labels.py (per-region min-max normalize -> weighted mean ->
    severity buckets), so dashboard numbers equal the model's training labels.
  * Computes rainfall_anomaly / et_anomaly vs each region's own historical mean
    (same proxy as scripts.run_risk_alerts).
  * When the primary value is missing, can display a clearly labelled fallback
    from gee.fetch_fallbacks (IMERG rainfall / MOD16A2 ET). WAI remains on the
    primary source and fallback rows stay PARTIAL.
  * Upserts into water_indicators_weekly keyed on (region_id, week_start_date)
    with honest provenance (data_provider, data_source_version, status).

The app's seed_if_empty() only seeds tables that are empty, so once real rows
exist the demo generator is bypassed automatically.

Usage:
    python -m scripts.sync_indicators   (run from services/ml-pipeline)
"""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import numpy as np
from sqlalchemy import create_engine, text

from gee.build_labels import compute_wai, classify
from gee.fetch_state import last_fetch

ML_ROOT = Path(__file__).resolve().parent.parent
RAW_CSV = ML_ROOT / "Data" / "raw" / "region_features.csv"
DB_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg2://postgres:1234@localhost:5433/ibcp_scada"
)
SOURCE_VERSION = os.getenv("GEE_SOURCE_VERSION", "GEE-CHIRPS/ERA5-JRC-2026.8")
MODEL_VERSION = os.getenv("GEE_WAI_VERSION", "composite-v1.0")

_engine = None


def engine():
    global _engine
    if _engine is None:
        _engine = create_engine(DB_URL)
    return _engine


def district_ids() -> list[int]:
    with engine().connect() as conn:
        rows = conn.execute(
            text("SELECT id FROM shared.regions WHERE geom IS NOT NULL ORDER BY id")
        ).fetchall()
    return [int(r.id) for r in rows]


def _num(value) -> float | None:
    """Coerce a value to a rounded float, or None when NaN/Inf (Postgres
    NUMERIC rejects NaN and the API's JSON encoder chokes on it)."""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if np.isnan(f) or np.isinf(f):
        return None
    return round(f, 2)


def anomaly_pct(series: pd.Series, value: float) -> float | None:
    """% deviation of a value from its series mean (None if no history)."""
    if value is None or np.isnan(value):
        return None
    clean = series.dropna()
    if clean.empty:
        return None
    mean = clean.mean()
    if not mean or np.isnan(mean):
        return 0.0
    return float((value - mean) / mean * 100.0)


def _month_days(month: pd.Timestamp) -> int:
    return int(month.days_in_month)


# Physical-range validation gates. Out-of-range values are quarantined (never
# published to the dashboard) and counted as skipped.
BOUNDS = {
    "rainfall_mm": (0.0, 2000.0),
    "et_mm": (0.0, 500.0),
    "ndvi": (-1.0, 1.0),
    "water_extent": (0.0, 1.0),
    "sm_rootzone": (0.0, 1.0),
    "sm_surface": (0.0, 1.0),
}


def _in_bounds(value, lo, hi) -> bool:
    if value is None or np.isnan(value):
        return True  # missing is handled by completeness, not by bounds
    return lo <= float(value) <= hi


def build_rows(
    feats: pd.DataFrame, districts: list[int], fetched_at: datetime | None = None
) -> tuple[list[dict], int]:
    """Per district-month -> indicator row with WAI, severity, anomalies and
    completeness/quality. Returns (valid_rows, skipped_count).

    A month is COMPLETE only when both rainfall and ET are present (CHIRPS and
    ERA5-Land finalized). A trailing month with missing rainfall is PARTIAL and
    is published with quality_status='PARTIAL' + is_complete_period=False so it
    is never interpreted as 'no rain'. Rows failing physical bounds are
    quarantined (skipped) rather than published.
    """
    labeled = compute_wai(feats)
    labeled = labeled[labeled["region_id"].isin(districts)].copy()
    labeled["month"] = pd.to_datetime(labeled["month"])

    observed_until = pd.Timestamp((fetched_at or datetime.now(timezone.utc)).date())
    rows: list[dict] = []
    skipped = 0
    for _, r in labeled.sort_values(["region_id", "month"]).iterrows():
        rainfall = None if np.isnan(r["rainfall_mm"]) else float(r["rainfall_mm"])
        et = float(r["et_mm"]) if (not np.isnan(r["et_mm"]) and r["et_mm"] > 0) else None
        rainfall_fb = _num(r.get("rainfall_mm_fallback", float("nan")))
        et_fb = _num(r.get("et_mm_fallback", float("nan")))
        rainfall_value = rainfall if rainfall is not None else rainfall_fb
        et_value = et if et is not None else (et_fb if (et_fb is not None and et_fb > 0) else None)
        rain_fb_used = rainfall is None and rainfall_fb is not None
        et_fb_used = et is None and et_value is not None
        used_fallback = rain_fb_used or et_fb_used
        ndvi = None if np.isnan(r["ndvi"]) else float(r["ndvi"])
        water_extent = None if (r["water_extent"] == -1 or np.isnan(r["water_extent"])) else float(r["water_extent"])
        sm_rootzone = None if np.isnan(r.get("sm_rootzone", float("nan"))) else float(r["sm_rootzone"])
        sm_surface = None if np.isnan(r.get("sm_surface", float("nan"))) else float(r["sm_surface"])

        # ---- validation gates: quarantine out-of-range rows ----
        if not _in_bounds(rainfall_value, *BOUNDS["rainfall_mm"]):
            skipped += 1
            continue
        if et_value is not None and not _in_bounds(et_value, *BOUNDS["et_mm"]):
            skipped += 1
            continue
        if ndvi is not None and not _in_bounds(ndvi, *BOUNDS["ndvi"]):
            skipped += 1
            continue
        if water_extent is not None and not _in_bounds(water_extent, *BOUNDS["water_extent"]):
            skipped += 1
            continue
        if sm_rootzone is not None and not _in_bounds(sm_rootzone, *BOUNDS["sm_rootzone"]):
            skipped += 1
            continue
        if sm_surface is not None and not _in_bounds(sm_surface, *BOUNDS["sm_surface"]):
            skipped += 1
            continue

        # ---- completeness: complete only when rain + ET finalized ----
        complete = rainfall is not None and et is not None
        expected = _month_days(r["month"])

        hist = labeled[labeled["region_id"] == r["region_id"]]
        hist_rain = hist["rainfall_mm"]
        hist_et = hist.loc[hist["et_mm"] > 0, "et_mm"]
        if rain_fb_used and "rainfall_mm_fallback" in hist.columns:
            hist_rain = hist["rainfall_mm_fallback"]
        if et_fb_used and "et_mm_fallback" in hist.columns:
            hist_et = hist.loc[hist["et_mm_fallback"] > 0, "et_mm_fallback"]
        prev = labeled[
            (labeled["region_id"] == r["region_id"])
            & (labeled["month"] == r["month"] - pd.DateOffset(months=1))
        ]
        sw_change = None
        if not prev.empty and prev.iloc[0]["water_extent"] != -1 and r["water_extent"] != -1 \
                and not np.isnan(prev.iloc[0]["water_extent"]) and not np.isnan(r["water_extent"]):
            sw_change = _num((r["water_extent"] - prev.iloc[0]["water_extent"]) * 100.0)

        fallback_sources = []
        if rain_fb_used:
            fallback_sources.append("IMERG")
        if et_fb_used:
            fallback_sources.append("MOD16A2")
        row_source_version = SOURCE_VERSION
        if fallback_sources:
            row_source_version = f"{SOURCE_VERSION}+{'+'.join(fallback_sources)}"

        rows.append(
            dict(
                region_id=int(r["region_id"]),
                week_start_date=r["month"],
                week_number=int(r["month"].isocalendar()[1]),
                year=int(r["month"].year),
                period_start=r["month"],
                period_end=r["month"] + pd.offsets.MonthEnd(0),
                surface_water_area_km2=None,
                surface_water_change_pct=sw_change,
                rainfall_mm_30day=_num(rainfall_value),
                rainfall_anomaly=(
                    _num(anomaly_pct(hist_rain, rainfall_value))
                    if rainfall_value is not None
                    else None
                ),
                et_mm_8day=_num(et_value),
                et_anomaly=(
                    _num(anomaly_pct(hist_et, et_value))
                    if et_value is not None
                    else None
                ),
                sm_rootzone=_num(sm_rootzone),
                sm_surface=_num(sm_surface),
                wai_score=_num(r["wai_score"]),
                severity=classify(float(r["wai_score"])),
                is_complete_period=complete,
                coverage_percent=_num(100.0) if complete else None,
                observation_count=expected if complete else None,
                expected_observation_count=expected,
                quality_status="VALID" if complete else "PARTIAL",
                data_status="Actual",
                data_quality="Fallback" if fallback_sources else "Good",
                data_provider="GEE+NASA" if fallback_sources else "GEE",
                source_version=row_source_version,
                # a month still in progress is observed up to the fetch, not
                # up to a month end that has not happened yet
                source_observed_at=min(r["month"] + pd.offsets.MonthEnd(0), observed_until),
            )
        )
    return rows, skipped


def upsert_rows(rows: list[dict]) -> None:
    snapshot_sha = hashlib.sha256(RAW_CSV.read_bytes()).hexdigest()
    # the real fetch time when known; the file's own time otherwise
    snapshot_mtime = last_fetch(RAW_CSV) or datetime.fromtimestamp(
        RAW_CSV.stat().st_mtime, tz=timezone.utc)
    eng = engine()
    with eng.begin() as conn:
        for r in rows:
            conn.execute(
                text(
                    """
                    INSERT INTO aquavision.water_indicators_weekly AS cur
                        (region_id, week_start_date, week_number, year,
                         period_start, period_end, is_complete_period,
                         coverage_percent, observation_count,
                         expected_observation_count, quality_status,
                         surface_water_area_km2, surface_water_change_pct,
                         rainfall_mm_30day, rainfall_anomaly, et_mm_8day, et_anomaly,
                         sm_rootzone, sm_surface,
                         wai_score, severity, data_source_version, data_status,
                         data_quality, data_provider, wai_model_version,
                         source_observed_at, source_snapshot_sha256,
                         source_snapshot_mtime, last_validated_at)
                    VALUES
                        (:region_id, :week, :week_number, :year,
                         :period_start, :period_end, :complete,
                         :coverage, :observation_count, :expected_count, :quality,
                         :sw_area, :sw_change, :rain, :rain_anom, :et, :et_anom,
                         :sm_root, :sm_surf,
                         :wai, :severity, :source_version, :data_status,
                         :data_quality, :data_provider,
                         :model_version, :observed_at, :snapshot_sha,
                         :snapshot_mtime, now())
                    ON CONFLICT (region_id, week_start_date)
                    DO UPDATE SET
                        week_number = EXCLUDED.week_number,
                        year = EXCLUDED.year,
                        period_start = EXCLUDED.period_start,
                        period_end = EXCLUDED.period_end,
                        is_complete_period = EXCLUDED.is_complete_period,
                        coverage_percent = EXCLUDED.coverage_percent,
                        observation_count = EXCLUDED.observation_count,
                        expected_observation_count = EXCLUDED.expected_observation_count,
                        quality_status = EXCLUDED.quality_status,
                        rainfall_mm_30day = EXCLUDED.rainfall_mm_30day,
                        rainfall_anomaly = EXCLUDED.rainfall_anomaly,
                        et_mm_8day = EXCLUDED.et_mm_8day,
                        et_anomaly = EXCLUDED.et_anomaly,
                        sm_rootzone = EXCLUDED.sm_rootzone,
                        sm_surface = EXCLUDED.sm_surface,
                        wai_score = EXCLUDED.wai_score,
                        severity = EXCLUDED.severity,
                        data_source_version = EXCLUDED.data_source_version,
                        data_status = EXCLUDED.data_status,
                        data_quality = EXCLUDED.data_quality,
                        data_provider = EXCLUDED.data_provider,
                        wai_model_version = EXCLUDED.wai_model_version,
                        source_observed_at = EXCLUDED.source_observed_at,
                        source_snapshot_sha256 = EXCLUDED.source_snapshot_sha256,
                        source_snapshot_mtime = EXCLUDED.source_snapshot_mtime,
                        last_validated_at = now(),
                        -- only when the numbers changed: re-publishing the same
                        -- data must not look like an update
                        updated_at = CASE WHEN
                            (cur.rainfall_mm_30day, cur.et_mm_8day, cur.sm_rootzone,
                             cur.sm_surface, cur.wai_score, cur.severity,
                             cur.is_complete_period)
                            IS DISTINCT FROM
                            (EXCLUDED.rainfall_mm_30day, EXCLUDED.et_mm_8day,
                             EXCLUDED.sm_rootzone, EXCLUDED.sm_surface,
                             EXCLUDED.wai_score, EXCLUDED.severity,
                             EXCLUDED.is_complete_period)
                            THEN now() ELSE cur.updated_at END
                    """
                ),
                {
                    "region_id": r["region_id"],
                    "week": r["week_start_date"].strftime("%Y-%m-%d"),
                    "week_number": r["week_number"],
                    "year": r["year"],
                    "period_start": r["period_start"].strftime("%Y-%m-%d"),
                    "period_end": r["period_end"].strftime("%Y-%m-%d"),
                    "complete": r["is_complete_period"],
                    "coverage": r["coverage_percent"],
                    "observation_count": r["observation_count"],
                    "expected_count": r["expected_observation_count"],
                    "quality": r["quality_status"],
                    "sw_area": r["surface_water_area_km2"],
                    "sw_change": r["surface_water_change_pct"],
                    "rain": r["rainfall_mm_30day"],
                    "rain_anom": r["rainfall_anomaly"],
                    "et": r["et_mm_8day"],
                    "et_anom": r["et_anomaly"],
                    "sm_root": r["sm_rootzone"],
                    "sm_surf": r["sm_surface"],
                    "wai": r["wai_score"],
                    "severity": r["severity"],
                    "source_version": r["source_version"],
                    "data_status": r["data_status"],
                    "data_quality": r["data_quality"],
                    "data_provider": r["data_provider"],
                    "model_version": MODEL_VERSION,
                    "observed_at": r["source_observed_at"].strftime("%Y-%m-%d"),
                    "snapshot_sha": snapshot_sha,
                    "snapshot_mtime": snapshot_mtime,
                },
            )
    print(f"[sync_indicators] Upserted {len(rows)} indicator rows")


def run() -> dict:
    """Execute the sync and return an observable summary (for the orchestrator)."""
    feats = pd.read_csv(RAW_CSV)
    feats["month"] = pd.to_datetime(feats["month"])
    districts = district_ids()
    if not districts:
        raise RuntimeError("No districts found in shared.regions")

    rows, skipped = build_rows(feats, districts, last_fetch(RAW_CSV))
    if not rows:
        raise RuntimeError("No valid district-months to sync")

    print(f"[sync_indicators] Read {len(feats)} rows")
    upsert_rows(rows)

    span = (min(r["week_start_date"] for r in rows), max(r["week_start_date"] for r in rows))
    incomplete = [r for r in rows if not r["is_complete_period"]]
    complete_periods = [r["week_start_date"] for r in rows if r["is_complete_period"]]
    if complete_periods:
        last_complete = max(complete_periods)
        gaps = sum(1 for r in incomplete if r["week_start_date"] < last_complete)
        lag = len(incomplete) - gaps
    else:
        gaps = len(incomplete)
        lag = 0
    sev = pd.Series([r["severity"] for r in rows]).value_counts()
    fallback_rows = [r for r in rows if r["data_quality"] == "Fallback"]
    print(f"[sync_indicators] {len(rows)} rows across {span[0].date()} .. {span[1].date()}")
    print(f"[sync_indicators] Fallback-labelled rows: {len(fallback_rows)}")
    if lag:
        print(f"[sync_indicators] Trailing data-lag incomplete periods: {lag} "
              "(newer than last complete month - expected)")
    print(f"[sync_indicators] PARTIAL (incomplete) periods: {gaps}")
    print(f"[sync_indicators] Skipped {skipped} invalid rows")
    print(f"[sync_indicators] Severity distribution:\n{sev.to_string()}")
    return {
        "records_read": len(feats),
        "records_written": len(rows),
        "records_skipped": skipped,
        "warning_count": gaps,
        "span": f"{span[0].date()}..{span[1].date()}",
    }


def main() -> None:
    run()


if __name__ == "__main__":
    main()