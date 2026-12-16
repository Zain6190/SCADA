"""Independent re-derivation of the published weekly WAI from raw GEE features.

The published WAI is produced by ``gee/build_labels.compute_wai``: per-region
min-max normalisation of six features, a weighted mean with renormalisation
over the features present, then a 0-100 score. This module re-runs that exact
formula against ``region_features.csv`` so the API can compare the raw-source
result with the stored ``water_indicators_weekly.wai_score``.

It is intentionally independent of the database write path: if the CSV and the
published row disagree, the API reports the mismatch instead of hiding it.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger("aquavision.ml.wai_source_check")

FEATURE_COLS = ["rainfall_mm", "et_mm", "water_extent", "ndvi", "sm_rootzone", "sm_surface"]
WEIGHTS = {
    "rainfall_mm": 0.25,
    "ndvi": 0.20,
    "water_extent": 0.15,
    "et_mm": 0.15,
    "sm_rootzone": 0.15,
    "sm_surface": 0.10,
}
TOLERANCE = 0.5


@dataclass(frozen=True)
class RawWaiSource:
    available: bool
    path: Optional[str] = None
    earliest_month: Optional[date] = None
    latest_month: Optional[date] = None
    regions: int = 0
    rows: int = 0
    lookup: Dict[Tuple[int, date], float] = field(default_factory=dict)
    sha256: Optional[str] = None
    mtime: Optional[datetime] = None
    reason: Optional[str] = None


_CACHE: Dict[str, object] = {"key": None, "value": None}


def _source_candidates():
    root = os.getenv("ML_PIPELINE_ROOT")
    if root:
        yield Path(root) / "Data" / "raw" / "region_features.csv"
    yield Path("/ml-pipeline/Data/raw/region_features.csv")
    yield Path(__file__).resolve().parents[3] / "ml-pipeline" / "Data" / "raw" / "region_features.csv"


def resolve_source_path() -> Optional[Path]:
    for candidate in _source_candidates():
        if candidate.is_file():
            return candidate
    return None


def _minmax(series: pd.Series) -> pd.Series:
    lo, hi = series.min(), series.max()
    if pd.isna(lo) or pd.isna(hi) or hi == lo:
        return pd.Series(0.5, index=series.index)
    return (series - lo) / (hi - lo)


def _build(path: Path) -> RawWaiSource:
    raw_bytes = path.read_bytes()
    stat = path.stat()
    df = pd.read_csv(io.BytesIO(raw_bytes))
    missing = [c for c in ["region_id", "month", *FEATURE_COLS] if c not in df.columns]
    if missing:
        return RawWaiSource(False, str(path), reason=f"missing columns: {', '.join(missing)}")

    df["month"] = pd.to_datetime(df["month"])
    df["region_id"] = pd.to_numeric(df["region_id"], errors="coerce").astype("Int64")
    for col in FEATURE_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df.loc[df["water_extent"] == -1, "water_extent"] = float("nan")

    for col in FEATURE_COLS:
        norm = _minmax(df[col])
        df[col + "_norm"] = 1.0 - norm if col == "et_mm" else norm

    norm_cols = [c + "_norm" for c in FEATURE_COLS]
    present = df[norm_cols].notna()
    weights = pd.Series([WEIGHTS[c] for c in FEATURE_COLS], index=norm_cols)
    weight_available = present.multiply(weights, axis=1)
    weight_sum = weight_available.sum(axis=1).replace(0, np.nan)
    df["wai_recomputed"] = (
        df[norm_cols].fillna(0).multiply(weight_available, axis=1).sum(axis=1) / weight_sum
    ) * 100.0

    lookup: Dict[Tuple[int, date], float] = {}
    for row in df.itertuples(index=False):
        if pd.isna(row.region_id) or pd.isna(row.month) or pd.isna(row.wai_recomputed):
            continue
        lookup[(int(row.region_id), row.month.date())] = float(row.wai_recomputed)

    months = df["month"].dropna()
    return RawWaiSource(
        available=True,
        path=str(path),
        earliest_month=months.min().date() if len(months) else None,
        latest_month=months.max().date() if len(months) else None,
        regions=int(df["region_id"].dropna().nunique()),
        rows=len(df),
        lookup=lookup,
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
        mtime=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
    )


def load_raw_source() -> RawWaiSource:
    path = resolve_source_path()
    if path is None:
        return RawWaiSource(False, reason="region_features.csv not found")
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime, stat.st_size)
        if _CACHE.get("key") == key and isinstance(_CACHE.get("value"), RawWaiSource):
            return _CACHE["value"]  # type: ignore[return-value]
        value = _build(path)
        _CACHE["key"] = key
        _CACHE["value"] = value
        return value
    except Exception as exc:  # noqa: BLE001 - a missing/stale source must not 500 the API
        logger.warning("Could not load raw WAI source %s: %s", path, exc)
        return RawWaiSource(False, str(path), reason=str(exc))
