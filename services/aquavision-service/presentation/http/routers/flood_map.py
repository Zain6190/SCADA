# GET /water/flood-map/territory
# District polygons painted from the latest asset flood prediction, plus
# region alerts for moderate severity and above.
import logging
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import and_, desc, func, select, text
from sqlalchemy.orm import Session

from infrastructure.db.engine import get_session
from infrastructure import territory_cache
from infrastructure.db.models import WaterAsset, WaterAssetThreshold, WaterDownstreamImpact, WaterObservation, WaterOperationalAlert, WaterOtDevice
from infrastructure.flood.district_forecast import (
    ForecastRow,
    RegionLite,
    build_district_forecast,
    geometry_from_geojson,
    match_region_by_text,
)
from infrastructure.thresholds.engine import official_observation_clause
from infrastructure.thresholds.flood_class import MODEL_MAX_AGE_HOURS, river_flow
from infrastructure.flood.territories import (
    AssetFlood,
    LocatedPoint,
    SegmentImpact,
    build_flood_territory,
    threshold_flood_classification,
)

logger = logging.getLogger("aquavision.api.flood_map")

router = APIRouter()


FLOOD_OBSERVATION_MAX_AGE_DAYS = 3


def _f(value) -> float | None:
    return float(value) if value is not None else None


def _age_hours(moment) -> float | None:
    if moment is None:
        return None
    if isinstance(moment, datetime):
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return round((datetime.now(timezone.utc) - moment).total_seconds() / 3600, 1)
    if isinstance(moment, date):
        return round((date.today() - moment).days * 24.0, 1)
    return None


def _attach_ages(payload: dict, ages: dict[int, float]) -> dict:
    for feature in payload.get("features") or []:
        props = feature.get("properties") or {}
        age = ages.get(props.get("source_asset_id"))
        if age is not None:
            props["data_age_hours"] = age
    for alert in payload.get("alerts") or []:
        age = ages.get(alert.get("source_asset_id"))
        if age is not None:
            alert["data_age_hours"] = age
    return payload


def _threshold_kw(thr) -> dict:
    if thr is None:
        return {}
    return {
        "warning_level_ft": _f(thr.warning_level_ft),
        "critical_level_ft": _f(thr.critical_level_ft),
        "warning_discharge": _f(thr.warning_discharge),
        "danger_discharge": _f(thr.danger_discharge),
    }


def load_flood_territory(session: Session) -> dict:
    assets = session.execute(select(WaterAsset).where(WaterAsset.is_active == True)).scalars().all()
    asset_names = {asset.id: asset.canonical_name for asset in assets}
    thresholds = {
        int(t.asset_id): t
        for t in session.execute(select(WaterAssetThreshold)).scalars().all()
    }

    alert_cutoff = datetime.now(timezone.utc) - timedelta(hours=MODEL_MAX_AGE_HOURS)
    alerts = session.execute(
        select(WaterOperationalAlert)
        .where(
            WaterOperationalAlert.flood_probability.isnot(None),
            WaterOperationalAlert.created_at >= alert_cutoff,
        )
        .order_by(desc(WaterOperationalAlert.created_at))
    ).scalars().all()

    ages: dict[int, float] = {}
    classifications: dict[int, AssetFlood] = {}
    for alert in alerts:
        if alert.asset_id in classifications:
            continue
        classifications[alert.asset_id] = AssetFlood(
            asset_id=alert.asset_id,
            name=asset_names.get(alert.asset_id, f"Asset {alert.asset_id}"),
            probability=float(alert.flood_probability or 0.0),
            severity=(alert.flood_severity or "NONE").upper(),
            recommendation=alert.flood_recommendation or "",
        )
        age = _age_hours(alert.created_at)
        if age is not None:
            ages[alert.asset_id] = age

    latest_obs = (
        select(
            WaterObservation.asset_id,
            func.max(WaterObservation.observed_at).label("observed_at"),
        )
        .where(official_observation_clause())
        .group_by(WaterObservation.asset_id)
        .subquery()
    )
    observations = session.execute(
        select(WaterObservation).join(
            latest_obs,
            and_(
                WaterObservation.asset_id == latest_obs.c.asset_id,
                WaterObservation.observed_at == latest_obs.c.observed_at,
            ),
        )
    ).scalars().all()
    obs_by_asset = {obs.asset_id: obs for obs in observations}

    for asset in assets:
        obs = obs_by_asset.get(asset.id)
        if obs is None:
            continue
        obs_age_hours = _age_hours(obs.observed_at)
        if obs_age_hours is None:
            continue
        ages.setdefault(asset.id, obs_age_hours)
        if obs_age_hours > FLOOD_OBSERVATION_MAX_AGE_DAYS * 24:
            continue
        # A crossed limit wins over the model, which may still say "no high flow".
        crossed = threshold_flood_classification(
            discharge=river_flow(obs.discharge_cusecs, obs.inflow_cusecs, obs.outflow_cusecs),
            inflow=_f(obs.inflow_cusecs),
            level=_f(obs.water_level_ft),
            **_threshold_kw(thresholds.get(asset.id)),
        )
        if crossed is None:
            continue
        ages[asset.id] = obs_age_hours
        probability, severity, recommendation = crossed
        classifications[asset.id] = AssetFlood(
            asset_id=asset.id,
            name=asset.canonical_name,
            probability=probability,
            severity=severity,
            recommendation=recommendation,
            basis="limit",
        )

    impacts: dict[tuple[int, int], SegmentImpact] = {}
    rows = session.execute(select(WaterDownstreamImpact)).scalars().all()
    for row in rows:
        if row.downstream_asset_id is None:
            continue
        key = (row.source_asset_id, row.downstream_asset_id)
        candidate = SegmentImpact(
            population=int(row.affected_population_est or 0),
            bridges=int(row.bridges_count or 0),
            hospitals=int(row.hospitals_count or 0),
        )
        current = impacts.get(key)
        if current is None or candidate.population > current.population:
            impacts[key] = candidate

    located = [
        LocatedPoint(asset.canonical_name, "asset", float(asset.latitude), float(asset.longitude))
        for asset in assets
        if asset.latitude is not None and asset.longitude is not None
    ]
    payload = build_flood_territory(classifications, impacts, asset_names, located)
    payload = _apply_process_view(session, payload, thresholds)
    return _attach_ages(payload, ages)


def _scenario_alert(props: dict) -> dict:
    """Sidebar entry for a district that only a Soft OT scenario puts at risk."""
    keys = ("district", "province", "flood_probability", "flood_basis", "population_exposed", "bridges", "hospitals",
            "recommendation", "source_asset_id", "source_asset_name", "inside")
    return {k: props.get(k) for k in keys} | {
        "severity": props["flood_severity"], "inside_count": len(props.get("inside") or [])}


def _apply_process_view(session: Session, payload: dict, thresholds: dict) -> dict:
    """Scenario discharges repaint the district. Track mode keeps the official classification."""
    try:
        from infrastructure.ot.persist import get_runtime
        from ot_runtime.series import flood_discharge
        runtime = get_runtime(db=session, auto_anchor=True)
    except Exception as exc:
        logger.warning("Soft OT process view unavailable; territory keeps official classifications: %s", exc)
        return payload
    if not runtime.series_loaded:
        logger.debug("Soft OT series not loaded; territory keeps official classifications")
        return payload
    by_asset = {int(row["asset_id"]): row for row in runtime.process_view()}
    try:
        devices = {d.asset_id: d.id for d in session.execute(select(WaterOtDevice)).scalars().all()}
    except Exception:
        devices = {}
    listed = {alert.get("district") for alert in payload.get("alerts") or []}
    for feature in payload.get("features") or []:
        props = feature.get("properties") or {}
        row = by_asset.get(props.get("source_asset_id"))
        if row is None:
            props["ot_source"] = "OFFICIAL"
            continue
        official = (row.get("official") or {}).get("discharge_cusecs")
        scenario = (row.get("ot") or {}).get("discharge_cusecs")
        _discharge, source = flood_discharge(row.get("mode") or "TRACK", official, scenario)
        props["ot_source"] = source
        props["ot_mode"] = row.get("mode")
        props["ot_device_code"] = row.get("device_code")
        props["ot_device_id"] = devices.get(props.get("source_asset_id"))
        if source != "SOFT_OT_SCENARIO":
            continue
        aid = props.get("source_asset_id")
        classified = threshold_flood_classification(
            discharge=river_flow(_discharge, *((row.get("ot") or {}).get(k) for k in ("inflow_cusecs", "outflow_cusecs"))),
            inflow=(row.get("ot") or {}).get("inflow_cusecs"),
            level=(row.get("ot") or {}).get("level_ft"),
            **_threshold_kw(thresholds.get(aid)),
        )
        if classified is None:
            props["recommendation"] = (
                (props.get("recommendation") or "")
                + " Scenario discharge from the Soft OT twin."
            ).strip()
            continue
        _, severity, recommendation = classified
        props["flood_probability"], props["flood_basis"] = None, "limit"
        props["flood_severity"] = severity
        props["recommendation"] = recommendation
        props["alert"] = severity in {"MODERATE", "HIGH", "EXTREME", "CRITICAL"}
        if props["alert"] and props.get("district") not in listed:
            payload.setdefault("alerts", []).insert(0, _scenario_alert(props))
    for alert in payload.get("alerts") or []:
        row = by_asset.get(alert.get("source_asset_id"))
        if row and row.get("mode") == "SCENARIO":
            alert["ot_source"] = "SOFT_OT_SCENARIO"
            alert["ot_device_code"] = row.get("device_code")
        else:
            alert["ot_source"] = "OFFICIAL"
    return payload


@router.get("/flood-map/territory")
def get_flood_territory(session: Session = Depends(get_session)):
    """GeoJSON districts colored by flood prediction, with region alerts.

    Served from a 30s TTL cache; Soft OT fault/setpoint commands invalidate
    it so injected scenarios repaint immediately.
    """
    cached = territory_cache.get_flood_territory()
    if cached is not None:
        return cached
    return territory_cache.set_flood_territory(load_flood_territory(session))


def load_district_forecast(session: Session) -> dict:
    """Aggregate stored per-asset probabilities onto shared.regions polygons.

    Assets link by point-in-polygon (smallest containing region wins), then by
    district/province name text; forecasts come from the latest batch per
    asset/model within 24 hours, horizons parsed from model_version.
    """
    region_rows = session.execute(
        text(
            """
            SELECT r.id, r.name, r.type, p.name AS parent_name,
                   ST_AsGeoJSON(r.geom) AS geom
            FROM shared.regions r
            LEFT JOIN shared.regions p ON p.id = r.parent_region_id
            WHERE r.geom IS NOT NULL
            ORDER BY r.id
            """
        )
    ).mappings().all()
    regions: list[RegionLite] = []
    for row in region_rows:
        geometry = geometry_from_geojson(row["geom"])
        if geometry is None:
            continue
        regions.append(
            RegionLite(
                region_id=int(row["id"]),
                name=row["name"],
                region_type=row["type"],
                parent_name=row["parent_name"],
                geometry=geometry,
            )
        )

    assets = session.execute(
        text(
            """
            SELECT id, canonical_name, district, province, latitude, longitude
            FROM aquavision.water_assets
            WHERE is_active = TRUE
            """
        )
    ).mappings().all()

    located = session.execute(
        text(
            """
            SELECT DISTINCT ON (a.id) a.id AS asset_id, r.id AS region_id
            FROM aquavision.water_assets a
            JOIN shared.regions r
              ON r.geom IS NOT NULL
             AND ST_Contains(
                    r.geom,
                    ST_SetSRID(ST_MakePoint(a.longitude, a.latitude), 4326)
                 )
            WHERE a.is_active = TRUE
              AND a.latitude IS NOT NULL
              AND a.longitude IS NOT NULL
            ORDER BY a.id, ST_Area(r.geom)
            """
        )
    ).mappings().all()
    asset_region = {int(row["asset_id"]): int(row["region_id"]) for row in located}

    asset_names: dict[int, str] = {}
    unmapped: list[str] = []
    for asset in assets:
        asset_id = int(asset["id"])
        asset_names[asset_id] = asset["canonical_name"]
        if asset_id in asset_region:
            continue
        matched = match_region_by_text(asset["district"], asset["province"], regions)
        if matched is not None:
            asset_region[asset_id] = matched
        else:
            unmapped.append(asset["canonical_name"])

    forecast_rows = session.execute(
        text(
            """
            SELECT DISTINCT ON (asset_id, model_version)
                   asset_id, model_version, flood_probability, highflow_probability
            FROM aquavision.water_asset_forecasts
            WHERE created_at > now() - interval '24 hours'
            ORDER BY asset_id, model_version, created_at DESC
            """
        )
    ).mappings().all()
    forecasts = [
        ForecastRow(
            asset_id=int(row["asset_id"]),
            model_version=row["model_version"],
            flood_probability=_f(row["flood_probability"]),
            highflow_probability=_f(row["highflow_probability"]),
        )
        for row in forecast_rows
    ]

    meta = {
        "assets_total": len(assets),
        "assets_mapped": len(asset_region),
        "assets_unmapped": len(assets) - len(asset_region),
        "unmapped_asset_names": sorted(unmapped)[:10],
        "regions_total": len(regions),
    }
    generated_at = datetime.now(timezone.utc).isoformat()
    return build_district_forecast(
        regions, asset_region, asset_names, forecasts, generated_at, meta
    )


@router.get("/flood-map/district-forecast")
def get_district_forecast(session: Session = Depends(get_session)):
    """GeoJSON regions colored by the worst flood/high-flow outlook (7/14/30 days)."""
    cached = territory_cache.get_district_forecast()
    if cached is not None:
        return cached
    return territory_cache.set_district_forecast(load_district_forecast(session))
