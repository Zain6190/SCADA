# ml/prediction_api_v2.py
# API endpoints for AquaVision Prediction Model v2.0
# GET  /water/v2/predict/{asset_id}          - Multi-lead prediction
# GET  /water/v2/predict/{asset_id}/{lead}   - Single lead prediction
# GET  /water/v2/national-overview            - NDMA dashboard view
# GET  /water/v2/asset/{asset_id}/forecast    - Chart data for frontend
# GET  /water/v2/verification                 - Predicted vs actual, live forecasts

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, datetime
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from infrastructure.db.engine import SessionLocal, get_session
from infrastructure.db.models import WaterAsset

logger = logging.getLogger(__name__)

router = APIRouter()


def _require_data(result) -> None:
    """Refuse to serve _empty_prediction placeholders (50/Moderate/0) as real
    forecasts — an asset with no observations gets an honest 404 instead."""
    if result.model_metadata.get("status") == "NO_DATA":
        raise HTTPException(
            status_code=404,
            detail=f"No observation data for asset {result.asset_id} yet — forecast unavailable",
        )


def is_placeholder_forecast(result) -> bool:
    """True for _empty_prediction rows (WAI 50 / Moderate / discharge 0)."""
    metadata = getattr(result, "model_metadata", None) or {}
    return metadata.get("status") == "NO_DATA"


def partition_real_forecasts(results):
    """Drop NO_DATA placeholders. WAI scores omit the unscored 'No Data' sentinel.

    Returns (real_results, wai_scores, alerts). An empty score list means
    there is no WAI to average — callers must not substitute 50.
    """
    real = []
    wai_scores = []
    alerts = []
    for result in results:
        if is_placeholder_forecast(result):
            continue
        real.append(result)
        forecast = (getattr(result, "predictions", None) or {}).get("7_day")
        stress = getattr(forecast, "water_stress", None) if forecast is not None else None
        if stress is not None and getattr(stress, "category", None) != "No Data":
            wai_scores.append(float(stress.value))
        alerts.extend(getattr(result, "alerts", None) or [])
    return real, wai_scores, alerts


def mean_wai(scores) -> Optional[float]:
    """Mean WAI, or None when there is nothing real to average."""
    if not scores:
        return None
    return sum(scores) / len(scores)


# ─── Pydantic Response Models ────────────────────────────────────────────────

class DischargeResponse(BaseModel):
    value_m3s: float
    confidence_lower_m3s: float
    confidence_upper_m3s: float
    value_cusecs: float
    confidence_lower_cusecs: float
    confidence_upper_cusecs: float
    unit: str = "m3/s"
    # Interval provenance: "quantile_q10_q90" | "residual_p90" | "r2_band" |
    # "physics_band" | "pct_heuristic"
    ci_method: Optional[str] = None


class WaterStressResponse(BaseModel):
    value: int
    category: str
    trend: int
    components: Dict[str, int]


class FloodRiskResponse(BaseModel):
    value: int
    category: str
    confidence: Optional[float] = None
    drivers: List[Dict[str, str]]


class RainfallResponse(BaseModel):
    value_mm: float
    probability: float
    unit: str = "mm"


class LeadTimeResponse(BaseModel):
    lead_time_days: int
    water_stress: WaterStressResponse
    flood_risk: FloodRiskResponse
    discharge: DischargeResponse
    rainfall: RainfallResponse
    confidence: Optional[float] = None
    model_status: Optional[str] = None


class AlertResponse(BaseModel):
    level: str
    type: str
    message: str
    action: str
    lead_time: str
    timestamp: str


class PredictionResponse(BaseModel):
    asset_id: int
    asset_name: str
    asset_type: str
    timestamp: str
    predictions: Dict[str, LeadTimeResponse]
    alerts: List[AlertResponse]
    model_metadata: Dict


class ProvincePrediction(BaseModel):
    province: str
    wai_score: Optional[int] = None
    category: Optional[str] = None
    assets: List[PredictionResponse]


class NationalOverviewResponse(BaseModel):
    timestamp: str
    national_wai: Optional[float] = None
    national_status: Optional[str] = None
    provinces: List[ProvincePrediction]
    critical_alerts: List[AlertResponse]
    assets_monitored: int


class ForecastChartResponse(BaseModel):
    dates: List[str]
    actual: List[Optional[float]]
    forecast_3d: List[Optional[float]]
    forecast_7d: List[Optional[float]]
    forecast_14d: List[Optional[float]]
    confidence_lower: List[Optional[float]]
    confidence_upper: List[Optional[float]]
    warning_level: Optional[float]
    danger_level: Optional[float]


class AssetReliabilityResponse(BaseModel):
    asset_id: int
    asset_name: str
    tier: str
    label: str
    tone: str
    n: int
    mape_pct: Optional[float] = None
    first_scored: Optional[str] = None
    last_scored: Optional[str] = None


class ReliabilityResponse(BaseModel):
    timestamp: str
    assets: Dict[str, AssetReliabilityResponse]


# ─── API Endpoints ───────────────────────────────────────────────────────────

@router.get("/v2/predict/{asset_id}", response_model=PredictionResponse)
def get_prediction(
    asset_id: int,
    lead_times: str = Query("3,7,14", description="Comma-separated lead times"),
    session: Session = Depends(get_session),
):
    """Get multi-lead prediction for an asset.

    Returns Water Stress (0-100), Flood Risk (0-100), Discharge (m3/s with CI),
    and Rainfall Alert (mm with probability) for each lead time.
    Cached until observations or a pipeline run change (see forecast_cache).
    """
    from infrastructure import forecast_cache

    fp = forecast_cache.data_fingerprint(session)
    key = ("v2", asset_id, lead_times.replace(" ", ""))
    cached = forecast_cache.get(key, fp)
    if cached is not None:
        return cached
    return forecast_cache.put(key, fp, _compute_prediction(asset_id, lead_times, session))


def _compute_prediction(asset_id: int, lead_times: str, session: Session) -> "PredictionResponse":
    asset = session.get(WaterAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    try:
        from ml.models.prediction_v2 import AquaVisionPredictionModel

        model = AquaVisionPredictionModel(session=session)
        lt_list = [int(l.strip()) for l in lead_times.split(",")]

        result = model.predict(
            asset_id=asset_id,
            asset_name=asset.canonical_name,
            asset_type=asset.asset_type or "barrage",
            lead_times=lt_list,
        )
        _require_data(result)

        return PredictionResponse(
            asset_id=result.asset_id,
            asset_name=result.asset_name,
            asset_type=result.asset_type,
            timestamp=result.timestamp,
            predictions={
                k: LeadTimeResponse(
                    lead_time_days=v.lead_time_days,
                    water_stress=WaterStressResponse(**v.water_stress.__dict__),
                    flood_risk=FloodRiskResponse(**v.flood_risk.__dict__),
                    discharge=DischargeResponse(**v.discharge.__dict__),
                    rainfall=RainfallResponse(**v.rainfall.__dict__),
                    confidence=v.confidence,
                    model_status=v.model_status,
                )
                for k, v in result.predictions.items()
            },
            alerts=[AlertResponse(**a) for a in result.alerts],
            model_metadata=result.model_metadata,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Prediction failed for asset {asset_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Prediction failed: {str(e)}")


@router.get("/v2/predict/{asset_id}/{lead_time}", response_model=LeadTimeResponse)
def get_single_lead_prediction(
    asset_id: int,
    lead_time: int,
    session: Session = Depends(get_session),
):
    """Get prediction for a single lead time."""
    asset = session.get(WaterAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    if lead_time not in [3, 7, 14]:
        raise HTTPException(status_code=400, detail="Lead time must be 3, 7, or 14 days")

    try:
        from ml.models.prediction_v2 import AquaVisionPredictionModel

        model = AquaVisionPredictionModel(session=session)
        result = model.predict(
            asset_id=asset_id,
            asset_name=asset.canonical_name,
            asset_type=asset.asset_type or "barrage",
            lead_times=[lead_time],
        )
        _require_data(result)

        forecast = result.predictions[f"{lead_time}_day"]
        return LeadTimeResponse(
            lead_time_days=forecast.lead_time_days,
            water_stress=WaterStressResponse(**forecast.water_stress.__dict__),
            flood_risk=FloodRiskResponse(**forecast.flood_risk.__dict__),
            discharge=DischargeResponse(**forecast.discharge.__dict__),
            rainfall=RainfallResponse(**forecast.rainfall.__dict__),
            confidence=forecast.confidence,
            model_status=forecast.model_status,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Prediction failed for asset {asset_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Prediction failed: {str(e)}")


_overview_cache: Dict[str, object] = {"data": None, "at": 0.0}
_overview_lock = threading.Lock()
_overview_refreshing = False
_OVERVIEW_TTL = 600.0


def _store_overview(built) -> None:
    _overview_cache["data"] = built
    _overview_cache["at"] = time.monotonic()


def _refresh_overview_background() -> None:
    global _overview_refreshing
    try:
        with SessionLocal() as s:
            _store_overview(_build_overview(s))
        logger.info("national-overview cache refreshed")
    except Exception:
        logger.exception("national-overview background refresh failed")
    finally:
        with _overview_lock:
            _overview_refreshing = False


def _spawn_overview_refresh() -> None:
    global _overview_refreshing
    with _overview_lock:
        if _overview_refreshing:
            return
        _overview_refreshing = True
    threading.Thread(target=_refresh_overview_background, daemon=True).start()


def _overview_predict(asset_id: int, asset_name: str, asset_type: str):
    try:
        with SessionLocal() as s:
            from ml.models.prediction_v2 import AquaVisionPredictionModel
            model = AquaVisionPredictionModel(session=s)
            result = model.predict(
                asset_id=asset_id,
                asset_name=asset_name,
                asset_type=asset_type,
                lead_times=[3, 7, 14],
            )
            forecast_7d = result.predictions.get("7_day")
            return {
                "pred": asdict(result),
                "wai": forecast_7d.water_stress.value if forecast_7d else None,
                # One alert per station: the other horizons repeat the same condition.
                "alerts": [a for a in result.alerts if a.get("lead_time") == "7_day"],
            }
    except Exception as e:
        logger.warning(f"Prediction failed for asset {asset_id}: {e}")
        return None


def _build_overview(session: Session):
    """National overview for NDMA dashboard: WAI scores and predictions for
    all provinces and assets. Assets predict in parallel (one session each)."""
    assets = session.query(WaterAsset).filter(WaterAsset.is_active == True).all()

    province_assets: Dict[str, list] = {}
    for asset in assets:
        province_assets.setdefault(asset.province or "Unknown", []).append(asset)

    jobs = [(a.id, a.canonical_name, a.asset_type or "barrage")
            for a in assets]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(
            lambda j: _overview_predict(j[0], j[1], j[2]), jobs))
    by_asset = {j[0]: r for j, r in zip(jobs, results) if r is not None}

    from domain.water_classifier import classify_severity

    provinces = []
    all_alerts = []
    assets_monitored = 0

    for province, prov_assets in province_assets.items():
        asset_predictions = []
        wai_scores = []
        alerts = []
        for asset in prov_assets:
            res = by_asset.get(asset.id)
            if res is None:
                continue
            pred = res["pred"]
            meta = pred.get("model_metadata") or {}
            if meta.get("status") == "NO_DATA":
                continue
            asset_predictions.append(pred)
            stress = ((pred.get("predictions") or {}).get("7_day") or {}).get("water_stress") or {}
            if res["wai"] is not None and stress.get("category") != "No Data":
                wai_scores.append(res["wai"])
            alerts.extend(res["alerts"] or [])

        if not asset_predictions:
            continue

        avg_wai = mean_wai(wai_scores)
        provinces.append(ProvincePrediction(
            province=province,
            wai_score=int(round(avg_wai)) if avg_wai is not None else None,
            category=classify_severity(avg_wai) if avg_wai is not None else None,
            assets=asset_predictions,
        ))
        all_alerts.extend(alerts)
        assets_monitored += len(asset_predictions)

    national_wai = mean_wai([p.wai_score for p in provinces if p.wai_score is not None])

    critical_alerts = [a for a in all_alerts if a.get("level") in ("CRITICAL", "HIGH")]

    return NationalOverviewResponse(
        timestamp=datetime.utcnow().isoformat(),
        national_wai=round(national_wai, 1) if national_wai is not None else None,
        national_status=classify_severity(national_wai) if national_wai is not None else None,
        provinces=provinces,
        critical_alerts=critical_alerts,
        assets_monitored=assets_monitored,
    )


@router.get("/v2/national-overview", response_model=NationalOverviewResponse)
def get_national_overview(
    session: Session = Depends(get_session),
):
    """NDMA dashboard view — cached (TTL 10 min) with background refresh."""
    data = _overview_cache["data"]
    if data is not None:
        if time.monotonic() - _overview_cache["at"] < _OVERVIEW_TTL:
            return data
        _spawn_overview_refresh()
        return data
    with _overview_lock:
        data = _overview_cache["data"]
        if data is not None and time.monotonic() - _overview_cache["at"] < _OVERVIEW_TTL:
            return data
        built = _build_overview(session)
        _store_overview(built)
        return built


@router.get("/v2/asset/{asset_id}/forecast-chart", response_model=ForecastChartResponse)
def get_forecast_chart_data(
    asset_id: int,
    session: Session = Depends(get_session),
):
    """Time series for the forecast chart (frontend).

    Runs the prediction first: which flow series the forecast refers to
    (discharge vs outflow vs inflow) comes from the loaded ML models, so
    actuals are plotted on the same series/unit as the forecast. Actuals are
    the last 30 calendar days at daily grain (the old LIMIT 30 grabbed 30
    raw rows — under a day of Soft OT ticks or an arbitrary slice of history).
    """
    asset = session.get(WaterAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    from sqlalchemy import text as sql_text

    from ml.models.prediction_v2 import AquaVisionPredictionModel

    model = AquaVisionPredictionModel(session=session)
    result = model.predict(
        asset_id=asset_id,
        asset_name=asset.canonical_name,
        asset_type=asset.asset_type or "barrage",
        lead_times=[3, 7, 14],
    )
    _require_data(result)

    from infrastructure.thresholds.engine import official_observation_sql

    # Same flow as the forecast and its score: IRSA reports barrage flow as inflow.
    if model._ml_target_fields.get(asset_id) == "outflow":
        flow_expr = "outflow_cusecs"
    else:
        flow_expr = "COALESCE(NULLIF(discharge_cusecs, 0), NULLIF(inflow_cusecs, 0), outflow_cusecs)"

    from datetime import timedelta

    cutoff = datetime.utcnow() - timedelta(days=30)
    rows = session.execute(
        sql_text(f"""
            SELECT d, AVG(flow) AS v
            FROM (
                SELECT to_char(observed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS d,
                       {flow_expr} AS flow
                FROM aquavision.water_observations
                WHERE asset_id = :aid AND observed_at >= :cutoff
                  AND {official_observation_sql()}
            ) s
            WHERE flow IS NOT NULL AND flow > 0
            GROUP BY d
            ORDER BY d
        """),
        {"aid": asset_id, "cutoff": cutoff},
    ).mappings().all()

    dates = []
    actual = []

    for row in rows:
        dates.append(row["d"])
        actual.append(round(float(row["v"]), 1))

    # Build forecast arrays
    forecast_3d = [None] * len(dates)
    forecast_7d = [None] * len(dates)
    forecast_14d = [None] * len(dates)
    conf_lower = [None] * len(dates)
    conf_upper = [None] * len(dates)

    # Add forecast points
    from datetime import timedelta

    today = datetime.utcnow().date()
    for lt_key, forecast in result.predictions.items():
        lt = forecast.lead_time_days
        forecast_date = today + timedelta(days=lt)
        date_str = forecast_date.strftime("%Y-%m-%d")

        if date_str not in dates:
            dates.append(date_str)
            actual.append(None)
            forecast_3d.append(None)
            forecast_7d.append(None)
            forecast_14d.append(None)
            conf_lower.append(None)
            conf_upper.append(None)

        idx = dates.index(date_str)
        if lt == 3:
            forecast_3d[idx] = forecast.discharge.value_cusecs
        elif lt == 7:
            forecast_7d[idx] = forecast.discharge.value_cusecs
        elif lt == 14:
            forecast_14d[idx] = forecast.discharge.value_cusecs
        # Interval belongs to this lead time's forecast point (all lead times)
        conf_lower[idx] = forecast.discharge.confidence_lower_cusecs
        conf_upper[idx] = forecast.discharge.confidence_upper_cusecs

    # Sort by date
    sorted_indices = sorted(range(len(dates)), key=lambda i: dates[i])
    dates = [dates[i] for i in sorted_indices]
    actual = [actual[i] for i in sorted_indices]
    forecast_3d = [forecast_3d[i] for i in sorted_indices]
    forecast_7d = [forecast_7d[i] for i in sorted_indices]
    forecast_14d = [forecast_14d[i] for i in sorted_indices]
    conf_lower = [conf_lower[i] for i in sorted_indices]
    conf_upper = [conf_upper[i] for i in sorted_indices]

    return ForecastChartResponse(
        dates=dates,
        actual=actual,
        forecast_3d=forecast_3d,
        forecast_7d=forecast_7d,
        forecast_14d=forecast_14d,
        confidence_lower=conf_lower,
        confidence_upper=conf_upper,
        # warning_level_ft / critical_level_ft are ELEVATION in feet — plotting
        # them against a cusecs axis would mix units. No rating curve ⇒ None.
        warning_level=None,
        danger_level=None,
    )


@router.get("/v2/reliability", response_model=ReliabilityResponse)
def get_reliability(
    series: Literal["dashboard", "xgboost"] = "dashboard",
    session: Session = Depends(get_session),
):
    """Per-asset forecast reliability for the UI badges.

    Tier + honest label for every active asset from its REAL scored
    forecasts, so a barrage model with one 700%-MAPE score never renders
    with the same confidence as a validated reservoir model.
    """
    from ml.models.reliability import fetch_reliability

    return ReliabilityResponse(
        timestamp=datetime.utcnow().isoformat(),
        assets=fetch_reliability(session, series),
    )


class VerifiedForecast(BaseModel):
    asset_id: int
    horizon: int
    issued_on: date
    target_date: date
    method: str
    model_version: str
    predicted: float
    lower: Optional[float] = None
    upper: Optional[float] = None
    baseline: Optional[float] = None
    actual: Optional[float] = None
    error: Optional[float] = None
    status: str  # SCORED | PENDING | AWAITING_READING


class VerificationSummary(BaseModel):
    asset_id: int
    asset_name: str
    horizon: int
    scored: int
    pending: int
    awaiting: int
    mae_cusecs: Optional[float] = None
    baseline_mae_cusecs: Optional[float] = None
    bias_cusecs: Optional[float] = None
    mape_pct: Optional[float] = None
    band_hit_rate: Optional[float] = None
    verdict: str  # BETTER | SAME | WORSE than persistence | TOO_FEW
    last_scored: Optional[date] = None


class VerificationResponse(BaseModel):
    series: str
    min_for_verdict: int
    summary: List[VerificationSummary]
    forecasts: List[VerifiedForecast]


@router.get("/v2/verification", response_model=VerificationResponse)
def get_verification(
    series: Literal["dashboard", "xgboost"] = "dashboard",
    days: int = Query(120, ge=7, le=400),
    session: Session = Depends(get_session),
):
    """Predicted vs actual for every stored forecast, with persistence beside it."""
    from ml.forecast_ledger import MIN_FOR_VERDICT, summarise, verify

    rows = verify(session, series, days=days)
    return VerificationResponse(
        series=series, min_for_verdict=MIN_FOR_VERDICT, summary=summarise(rows), forecasts=rows,
    )
