"""Fetch labelled fallback rainfall and ET for months CHIRPS/ERA5 lag.

Primary source of record remains CHIRPS rainfall and ERA5-Land ET in
region_features.csv. This script adds two clearly separated columns:

  rainfall_mm_fallback  GPM IMERG (NASA/GPM_L3/IMERG_MONTHLY_V07 for the
                        historical baseline, NASA/GPM_L3/IMERG_V07 for
                        months the monthly product has not published yet)
  et_mm_fallback        MODIS MOD16A2 ET (monthly sum of 8-day composites)

The values are never written into the primary rainfall_mm / et_mm columns.
scripts.sync_indicators uses them only for display/provenance when the primary
value is missing, and leaves WAI/SPI on the primary source.

Usage:
    python -m gee.fetch_fallbacks                 # full baseline + recent
    FALLBACK_RECENT=1 python -m gee.fetch_fallbacks  # scheduled recent-only
"""
from __future__ import annotations

import csv
import os
from datetime import date
from pathlib import Path

import ee

from gee.gee_fetch import load_regions, month_ranges

PROJECT = os.getenv("GEE_PROJECT", "ibcp-scada-504513")
SERVICE_ACCOUNT_KEY = Path(__file__).resolve().parent / "service-account.json"
RAW_CSV = Path(__file__).resolve().parent.parent / "Data" / "raw" / "region_features.csv"

IMERG_MONTHLY = "NASA/GPM_L3/IMERG_MONTHLY_V07"
IMERG_HOURLY = "NASA/GPM_L3/IMERG_V07"
MOD16A2 = "MODIS/061/MOD16A2"

FALLBACK_START = os.getenv("FALLBACK_START", "2021-01-01")
FALLBACK_HOURLY_START = os.getenv(
    "FALLBACK_HOURLY_START", f"{date.today().year}-10-01"
)
FALLBACK_END = os.getenv("FALLBACK_END", date.today().isoformat())
# Weekly scheduled runs only need the newest months; the historical baseline
# and old fallback values are already in region_features.csv.
RECENT_ONLY = os.getenv("FALLBACK_RECENT", "").strip().lower() in {"1", "true", "yes"}


def _reduce_mean(img: ee.Image, regions_fc: ee.FeatureCollection) -> dict[int, float | None]:
    feats = img.reduceRegions(
        collection=regions_fc,
        reducer=ee.Reducer.mean(),
        scale=1000,
    ).getInfo()["features"]
    out: dict[int, float | None] = {}
    for f in feats:
        rid = int(f["id"])
        out[rid] = f.get("properties", {}).get("mean")
    return out


def _accumulate(
    updates: dict[tuple[int, str], dict[str, float]],
    values: dict[int, float | None],
    month: str,
    field: str,
) -> None:
    for rid, value in values.items():
        if value is None:
            continue
        updates.setdefault((rid, month), {})[field] = round(float(value), 2)


def fetch_imerg_monthly(
    regions_fc: ee.FeatureCollection,
    updates: dict[tuple[int, str], dict[str, float]],
) -> None:
    """Historical baseline from the monthly IMERG product (mm/hour * hours)."""
    months = month_ranges(FALLBACK_START, "2025-09-30")
    print(f"[fetch_fallbacks] IMERG monthly baseline: {len(months)} months")
    for index, (start, end) in enumerate(months, 1):
        coll = (
            ee.ImageCollection(IMERG_MONTHLY)
            .select("precipitation")
            .filterDate(start, end)
        )
        if coll.size().getInfo() == 0:
            print(f"[fetch_fallbacks]   {start[:7]}: no monthly image")
            continue
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
        img = coll.first().multiply(days * 24)
        _accumulate(updates, _reduce_mean(img, regions_fc), start[:7], "rainfall_mm_fallback")
        print(f"[fetch_fallbacks]   {index}/{len(months)} {start[:7]} done")


def fetch_imerg_hourly(
    regions_fc: ee.FeatureCollection,
    updates: dict[tuple[int, str], dict[str, float]],
) -> None:
    """Recent months from half-hourly IMERG (mm/hour * 0.5 h)."""
    months = month_ranges(FALLBACK_HOURLY_START, FALLBACK_END)
    print(f"[fetch_fallbacks] IMERG half-hourly recent: {len(months)} months")
    for index, (start, end) in enumerate(months, 1):
        coll = (
            ee.ImageCollection(IMERG_HOURLY)
            .select("precipitation")
            .filterDate(start, end)
        )
        count = coll.size().getInfo()
        if count == 0:
            print(f"[fetch_fallbacks]   {start[:7]}: no half-hourly images")
            continue
        print(f"[fetch_fallbacks]   {index}/{len(months)} {start[:7]} ({count} images)")
        img = coll.sum().multiply(0.5)
        _accumulate(updates, _reduce_mean(img, regions_fc), start[:7], "rainfall_mm_fallback")
        print(f"[fetch_fallbacks]   {index}/{len(months)} {start[:7]} done")


def fetch_modis_et(
    regions_fc: ee.FeatureCollection,
    updates: dict[tuple[int, str], dict[str, float]],
    months: list[tuple[str, str]] | None = None,
) -> None:
    """MOD16A2 ET is kg/m2/8-day; scale 0.1 -> mm per composite."""
    months = months or month_ranges(FALLBACK_START, FALLBACK_END)
    print(f"[fetch_fallbacks] MODIS ET fallback: {len(months)} months")
    for index, (start, end) in enumerate(months, 1):
        coll = (
            ee.ImageCollection(MOD16A2)
            .select("ET")
            .filterDate(start, end)
        )
        if coll.size().getInfo() == 0:
            print(f"[fetch_fallbacks]   {start[:7]}: no MOD16A2 image")
            continue
        img = coll.sum().multiply(0.1)
        _accumulate(updates, _reduce_mean(img, regions_fc), start[:7], "et_mm_fallback")
        print(f"[fetch_fallbacks]   {index}/{len(months)} {start[:7]} done")


def merge_into_csv(updates: dict[tuple[int, str], dict[str, float]]) -> None:
    with open(RAW_CSV, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    for column in ("rainfall_mm_fallback", "et_mm_fallback"):
        if column not in fieldnames:
            fieldnames.append(column)

    for row in rows:
        key = (int(row["region_id"]), row["month"][:7])
        fallback = updates.get(key)
        if not fallback:
            row.setdefault("rainfall_mm_fallback", "")
            row.setdefault("et_mm_fallback", "")
            continue
        if "rainfall_mm_fallback" in fallback:
            row["rainfall_mm_fallback"] = fallback["rainfall_mm_fallback"]
        if "et_mm_fallback" in fallback:
            row["et_mm_fallback"] = fallback["et_mm_fallback"]

    with open(RAW_CSV, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, restval="")
        writer.writeheader()
        writer.writerows(rows)

    rain_months = sorted(
        {month for (_rid, month), value in updates.items() if "rainfall_mm_fallback" in value}
    )
    et_months = sorted(
        {month for (_rid, month), value in updates.items() if "et_mm_fallback" in value}
    )
    print(f"[fetch_fallbacks] Merged into {RAW_CSV}")
    print(f"[fetch_fallbacks] Rainfall fallback months: {rain_months[0]}..{rain_months[-1]} ({len(rain_months)})")
    print(f"[fetch_fallbacks] ET fallback months: {et_months[0]}..{et_months[-1]} ({len(et_months)})")


def main() -> None:
    credentials = ee.ServiceAccountCredentials(
        None,
        key_data=SERVICE_ACCOUNT_KEY.read_text(),
    )
    ee.Initialize(credentials, project=PROJECT)
    print(f"[fetch_fallbacks] Authenticated with service account for project {PROJECT}")

    regions = load_regions()
    regions_fc = ee.FeatureCollection({"type": "FeatureCollection", "features": regions})
    updates: dict[tuple[int, str], dict[str, float]] = {}

    if RECENT_ONLY:
        print("[fetch_fallbacks] Recent-only mode (scheduled refresh)")
        fetch_imerg_hourly(regions_fc, updates)
        fetch_modis_et(
            regions_fc,
            updates,
            months=month_ranges(FALLBACK_HOURLY_START, FALLBACK_END),
        )
    else:
        fetch_imerg_monthly(regions_fc, updates)
        fetch_imerg_hourly(regions_fc, updates)
        fetch_modis_et(regions_fc, updates)
    merge_into_csv(updates)


if __name__ == "__main__":
    main()
