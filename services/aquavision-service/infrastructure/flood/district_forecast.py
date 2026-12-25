"""District/region rollup of per-asset flood and high-flow probabilities.

WP3: aggregates the latest stored forecasts (horizons 7/14/30) onto
shared.regions polygons so the flood map can paint a district-level outlook.
Linkage is point-in-polygon at query time with a district/province name
fallback; rollup is worst-asset (max probability) plus contributing counts.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Iterable, Optional

from infrastructure.flood.territories import SEVERITY_RANK

SERVED_HORIZONS: tuple[int, ...] = (7, 14, 30)

HIGHFLOW_ALERT_THRESHOLD = 0.6

_SEVERITY_CUTOFFS: tuple[tuple[float, str], ...] = (
    (0.8, "EXTREME"),
    (0.6, "HIGH"),
    (0.4, "MODERATE"),
    (0.2, "LOW"),
)

_HORIZON_RE = re.compile(r"_(\d+)d$")


@dataclass(frozen=True)
class RegionLite:
    region_id: int
    name: str
    region_type: str
    parent_name: Optional[str]
    geometry: dict


@dataclass(frozen=True)
class ForecastRow:
    asset_id: int
    model_version: str
    flood_probability: Optional[float]
    highflow_probability: Optional[float]


def horizon_from_model_version(version: Optional[str]) -> Optional[int]:
    match = _HORIZON_RE.search(version or "")
    if not match:
        return None
    return int(match.group(1))


def severity_for_probability(probability: Optional[float]) -> Optional[str]:
    if probability is None:
        return None
    for cutoff, name in _SEVERITY_CUTOFFS:
        if probability >= cutoff:
            return name
    return "NONE"


def match_region_by_text(
    district: Optional[str],
    province: Optional[str],
    regions: list[RegionLite],
) -> Optional[int]:
    district_name = (district or "").strip().lower()
    province_name = (province or "").strip().lower()
    if district_name:
        for region in regions:
            if region.name.lower() == district_name and region.region_type == "district":
                return region.region_id
        for region in regions:
            if region.name.lower() == district_name:
                return region.region_id
    if province_name:
        for region in regions:
            if region.name.lower() == province_name and region.region_type == "province":
                return region.region_id
        for region in regions:
            if region.name.lower() == province_name:
                return region.region_id
    return None


def _horizon_properties(
    horizon: int,
    rows: list[ForecastRow],
    asset_names: dict[int, str],
) -> dict:
    flood_rows = [row for row in rows if row.flood_probability is not None]
    highflow_rows = [row for row in rows if row.highflow_probability is not None]
    worst_flood = max(flood_rows, key=lambda row: row.flood_probability) if flood_rows else None
    worst_highflow = max(highflow_rows, key=lambda row: row.highflow_probability) if highflow_rows else None

    flood_probability = worst_flood.flood_probability if worst_flood else None
    highflow_probability = worst_highflow.highflow_probability if worst_highflow else None
    flood_severity = severity_for_probability(flood_probability)
    highflow_severity = severity_for_probability(highflow_probability)

    flood_alert = flood_severity is not None and SEVERITY_RANK[flood_severity] >= SEVERITY_RANK["MODERATE"]
    highflow_alert = highflow_probability is not None and highflow_probability >= HIGHFLOW_ALERT_THRESHOLD

    return {
        "horizon_days": horizon,
        "flood_probability": flood_probability,
        "flood_severity": flood_severity,
        "flood_asset_id": worst_flood.asset_id if worst_flood else None,
        "flood_asset_name": asset_names.get(worst_flood.asset_id) if worst_flood else None,
        "highflow_probability": highflow_probability,
        "highflow_severity": highflow_severity,
        "highflow_asset_id": worst_highflow.asset_id if worst_highflow else None,
        "highflow_asset_name": asset_names.get(worst_highflow.asset_id) if worst_highflow else None,
        "asset_count": len({row.asset_id for row in rows}),
        "alert": bool(flood_alert or highflow_alert),
    }


def build_district_forecast(
    regions: list[RegionLite],
    asset_region: dict[int, int],
    asset_names: dict[int, str],
    forecasts: Iterable[ForecastRow],
    generated_at: str,
    meta: Optional[dict] = None,
) -> dict:
    region_by_id = {region.region_id: region for region in regions}

    by_region: dict[int, dict[int, list[ForecastRow]]] = {}
    for row in forecasts:
        horizon = horizon_from_model_version(row.model_version)
        if horizon not in SERVED_HORIZONS:
            continue
        region_id = asset_region.get(row.asset_id)
        if region_id is None or region_id not in region_by_id:
            continue
        if row.flood_probability is None and row.highflow_probability is None:
            continue
        by_region.setdefault(region_id, {}).setdefault(horizon, []).append(row)

    features = []
    for region_id in sorted(by_region):
        region = region_by_id[region_id]
        horizons_map = by_region[region_id]
        horizon_props = [
            _horizon_properties(horizon, horizons_map[horizon], asset_names)
            for horizon in sorted(horizons_map)
        ]

        asset_ids: set[int] = set()
        max_flood_probability: Optional[float] = None
        max_severity: Optional[str] = None
        alert = False
        for props in horizon_props:
            asset_ids.update(
                row.asset_id
                for row in horizons_map[props["horizon_days"]]
            )
            probability = props["flood_probability"]
            severity = props["flood_severity"]
            if probability is not None and (
                max_flood_probability is None or probability > max_flood_probability
            ):
                max_flood_probability = probability
            if severity is not None and (
                max_severity is None or SEVERITY_RANK[severity] > SEVERITY_RANK[max_severity]
            ):
                max_severity = severity
            alert = alert or props["alert"]

        if region.region_type == "province":
            province = region.name
        else:
            province = region.parent_name

        features.append(
            {
                "type": "Feature",
                "geometry": region.geometry,
                "properties": {
                    "region_id": region.region_id,
                    "name": region.name,
                    "region_type": region.region_type,
                    "province": province,
                    "asset_count": len(asset_ids),
                    "max_flood_probability": max_flood_probability,
                    "max_flood_severity": max_severity,
                    "alert": bool(alert),
                    "horizons": horizon_props,
                },
            }
        )

    payload = {
        "type": "FeatureCollection",
        "features": features,
        "generated_at": generated_at,
        "horizons": list(SERVED_HORIZONS),
    }
    if meta is not None:
        payload["meta"] = meta
    return payload


def geometry_from_geojson(value) -> Optional[dict]:
    if not value:
        return None
    if isinstance(value, dict):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None
