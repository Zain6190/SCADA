# application/dtos.py
# Use-case input/output DTOs. These also serve as the View (serialization)
# contract for the HTTP layer (FastAPI response_model).
from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Output DTOs
# ---------------------------------------------------------------------------
class WaterOverviewResponse(BaseModel):
    week_start_date: Optional[date]
    regions_monitored: int
    avg_wai_score: float
    critical_regions: int
    active_alerts: int
    national_status: str
    # When the latest period's indicators were last written by the pipeline
    # (week_start_date is the period start, not the refresh time).
    last_updated_at: Optional[datetime] = None
    # National aggregates over the monitored regions. `*_regions` says how many
    # of them reported, so a partial month cannot pass for a complete one.
    is_provisional: bool = False
    avg_rainfall_mm_30day: Optional[float] = None
    rainfall_regions: int = 0
    rainfall_below_normal_regions: int = 0
    avg_et_mm_8day: Optional[float] = None
    et_regions: int = 0


class SourceFreshness(BaseModel):
    key: str
    label: str
    status: str  # LIVE | DELAYED | STALE | UNKNOWN
    period: str  # what the newest data covers, in words
    observed_on: Optional[date] = None
    last_fetch_at: Optional[datetime] = None


class FreshnessResponse(BaseModel):
    checked_at: datetime
    sources: List[SourceFreshness]


class WaterIndicatorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    region_id: int
    week_start_date: date
    week_number: Optional[int] = None
    year: Optional[int] = None
    surface_water_area_km2: Optional[float] = None
    surface_water_change_pct: Optional[float] = None
    rainfall_mm_30day: Optional[float] = None
    rainfall_anomaly: Optional[float] = None
    et_mm_8day: Optional[float] = None
    et_anomaly: Optional[float] = None
    wai_score: Optional[float] = None
    severity: Optional[str] = None
    data_source_version: Optional[str] = None
    data_status: Optional[str] = None
    data_quality: Optional[str] = None
    data_provider: Optional[str] = None
    wai_model_version: Optional[str] = None
    quality_status: Optional[str] = None
    is_complete_period: Optional[bool] = None


class WaterPredictionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    region_id: int
    target_week_start_date: date
    model_type: Optional[str] = None
    model_version: str
    predicted_severity: Optional[str] = None
    predicted_wai_score: Optional[float] = None
    confidence: Optional[float] = None
    lower_bound: Optional[float] = None
    upper_bound: Optional[float] = None
    region_name: Optional[str] = None
    actual_wai_score: Optional[float] = None
    actual_severity: Optional[str] = None
    absolute_error: Optional[float] = None


class WaiComponentStatus(BaseModel):
    key: str
    label: str
    weight: float
    present: bool
    value: Optional[float] = None
    note: Optional[str] = None


class WaiRegionToday(BaseModel):
    region_id: int
    region_name: Optional[str] = None
    wai_score: Optional[float] = None
    severity: Optional[str] = None
    quality_status: Optional[str] = None
    is_complete_period: Optional[bool] = None
    components: List[WaiComponentStatus]
    severity_consistent: bool
    score_in_range: bool


class WaiRawRegionCheck(BaseModel):
    region_id: int
    region_name: Optional[str] = None
    db_wai: Optional[float] = None
    raw_wai: Optional[float] = None
    delta: Optional[float] = None
    matched: Optional[bool] = None
    reason: Optional[str] = None


class WaiCrossCheck(BaseModel):
    status: str
    source: str
    source_version: Optional[str] = None
    source_latest_month: Optional[date] = None
    tolerance: float
    compared: int
    matched: int
    max_abs_delta: Optional[float] = None
    mean_delta: Optional[float] = None
    regions: List[WaiRawRegionCheck]
    note: str


class WaiCrossCheckSummary(BaseModel):
    week_start_date: date
    status: str
    compared: int
    matched: int
    max_abs_delta: Optional[float] = None


class WaiProvenance(BaseModel):
    table: str
    week_start_date: date
    source_observed_at: Optional[datetime] = None
    last_validated_at: Optional[datetime] = None
    data_source_version: Optional[str] = None
    wai_model_version: Optional[str] = None
    data_provider: Optional[str] = None
    quality_status: Optional[str] = None
    is_complete_period: Optional[bool] = None
    missing_components: List[str]
    freshness_days: Optional[int] = None
    last_fetch_at: Optional[datetime] = None
    is_stale: bool = False
    source_observed_in_future: bool = False
    source_snapshot_sha256: Optional[str] = None
    source_snapshot_mtime: Optional[datetime] = None
    recorded_snapshot_sha256: Optional[str] = None
    source_snapshot_matches: Optional[bool] = None


class WaiCheck(BaseModel):
    key: str
    label: str
    status: str
    detail: str


class WaiTodayResponse(BaseModel):
    as_of: datetime
    week_start_date: date
    national_avg_wai: Optional[float] = None
    national_severity: Optional[str] = None
    regions_monitored: int
    regions: List[WaiRegionToday]
    provenance: WaiProvenance
    checks: List[WaiCheck]
    cross_check: WaiCrossCheck
    recent_checks: List[WaiCrossCheckSummary]
    last_verified_week: Optional[date] = None
    latest_complete_week: Optional[date] = None
    verdict: str
    verdict_label: str
    verdict_detail: str


class WaiThresholdsResponse(BaseModel):
    wai_critical_min: float
    wai_severe_min: float
    wai_stressed_min: float
    wai_moderate_min: float
    source: str


class DemoSummaryResponse(BaseModel):
    generated_at: datetime
    regions_monitored: int
    active_assets: int
    model_versions: int
    weekly_rows: int
    weeks_covered: int
    latest_week: Optional[date] = None
    regions_current: int
    punjab_change_pct: Optional[float] = None
    sindh_change_pct: Optional[float] = None
    scored_predictions: int
    forecast_period_start: Optional[date] = None
    forecast_period_end: Optional[date] = None
    live_forecast_rows: int
    validation_reports: int
    models_in_production: int
    models_in_shadow: int
    latest_production_signed: Optional[date] = None
    alerts_open: int
    alerts_escalated: int
    alerts_new: int
    alerts_resolved: int
    alerts_total: int
    roles: int
    irsa_runs_success: int
    ml_runs_success: int
    surface_water_rows: int


class WaiReliabilityResponse(BaseModel):
    tier: str
    label: str
    tone: str


class WaiValidationWeek(BaseModel):
    target_week_start_date: date
    model_version: str
    n: int
    n_scored: int
    n_pending: int
    predicted_avg: Optional[float] = None
    actual_avg: Optional[float] = None
    mae: Optional[float] = None
    mape: Optional[float] = None
    bias: Optional[float] = None
    hit_rate_10: Optional[float] = None
    mean_confidence: Optional[float] = None
    status: str


class WaiValidationRegion(BaseModel):
    region_id: int
    region_name: Optional[str] = None
    target_week_start_date: date
    model_version: str
    predicted: Optional[float] = None
    actual: Optional[float] = None
    error: Optional[float] = None
    abs_error: Optional[float] = None
    confidence: Optional[float] = None
    in_band: Optional[bool] = None
    actual_quality: Optional[str] = None


class WaiValidationResponse(BaseModel):
    as_of: datetime
    n_scored: int
    n_pending: int
    n_regions: int
    mae: Optional[float] = None
    rmse: Optional[float] = None
    mape: Optional[float] = None
    bias: Optional[float] = None
    hit_rate_10: Optional[float] = None
    mean_confidence: Optional[float] = None
    band_coverage_80: Optional[float] = None
    calibration_gap: Optional[float] = None
    severity_n: int = 0
    severity_accuracy: Optional[float] = None
    severity_within_one: Optional[float] = None
    reliability: WaiReliabilityResponse
    latest_scored_week: Optional[date] = None
    latest_scored_model: Optional[str] = None
    latest_pending_week: Optional[date] = None
    weeks: List[WaiValidationWeek]
    regions: List[WaiValidationRegion]
    note: str


class WaterReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    week_start_date: date
    title: str
    scope: str
    region_id: Optional[int] = None
    file_path: Optional[str] = None
    generated_by_user_id: Optional[int] = None
    generated_at: datetime
    status: str


class RegionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: Optional[str] = None
    type: str
    parent_region_id: Optional[int] = None


class MapFeatureResponse(BaseModel):
    type: str = "Feature"
    geometry: dict
    properties: dict


class WaterMapResponse(BaseModel):
    type: str = "FeatureCollection"
    week: Optional[str] = None
    features: List[MapFeatureResponse] = Field(default_factory=list)


class SurfaceWaterRegionRow(BaseModel):
    region_id: int
    region_name: str
    region_type: str
    parent_region_id: Optional[int] = None
    parent_region_name: Optional[str] = None
    water_area_km2: Optional[float] = None
    prev_water_area_km2: Optional[float] = None
    change_pct: Optional[float] = None
    ndwi_mean: Optional[float] = None
    mndwi_mean: Optional[float] = None
    cloud_pct: Optional[float] = None
    wai_score: Optional[float] = None
    severity: Optional[str] = None
    wai_week: Optional[date] = None


class SurfaceWaterPoint(BaseModel):
    week_start_date: date
    water_area_km2: Optional[float] = None
    change_pct: Optional[float] = None
    avg_cloud_pct: Optional[float] = None


class SurfaceWaterCoverage(BaseModel):
    surface_rows: int = 0
    surface_regions: int = 0
    weeks: int = 0
    first_week: Optional[date] = None
    last_week: Optional[date] = None
    last_complete_week: Optional[date] = None
    as_of_date: Optional[date] = None
    is_partial_week: bool = False
    province_count: int = 0
    district_count: int = 0
    source_version: Optional[str] = None
    data_status: Optional[str] = None


class SurfaceWaterPartialWeek(BaseModel):
    week_start_date: date
    water_area_km2: Optional[float] = None
    change_pct: Optional[float] = None
    avg_cloud_pct: Optional[float] = None
    observed_days: int = 0
    total_days: int = 7


class SurfaceWaterWaiContext(BaseModel):
    week_start_date: Optional[date] = None
    regions: int = 0
    avg_wai: Optional[float] = None
    critical: int = 0
    severe: int = 0
    stressed: int = 0
    moderate: int = 0
    normal: int = 0
    source_version: Optional[str] = None
    model_version: Optional[str] = None


class SurfaceWaterResponse(BaseModel):
    latest_week: Optional[date] = None
    latest_observed_week: Optional[date] = None
    previous_week: Optional[date] = None
    surface_water_area_km2: Optional[float] = None
    surface_water_change_pct: Optional[float] = None
    partial_week: Optional[SurfaceWaterPartialWeek] = None
    coverage: SurfaceWaterCoverage
    provinces: List[SurfaceWaterRegionRow] = Field(default_factory=list)
    districts: List[SurfaceWaterRegionRow] = Field(default_factory=list)
    series: List[SurfaceWaterPoint] = Field(default_factory=list)
    wai_context: SurfaceWaterWaiContext


# ---------------------------------------------------------------------------
# Input DTOs
# ---------------------------------------------------------------------------
class WaterIndicatorCreate(BaseModel):
    region_id: int
    week_start_date: date
    surface_water_area_km2: Optional[float] = None
    surface_water_change_pct: Optional[float] = None
    rainfall_mm_30day: Optional[float] = None
    rainfall_anomaly: Optional[float] = None
    et_mm_8day: Optional[float] = None
    et_anomaly: Optional[float] = None
    wai_score: Optional[float] = Field(default=None, ge=0, le=100)
    data_source_version: Optional[str] = None


class ReportGenerateInput(BaseModel):
    week_start_date: Optional[date] = None
    title: Optional[str] = None
    scope: str = Field("National", pattern="^(National|Province|District)$")
    region_id: Optional[int] = None
