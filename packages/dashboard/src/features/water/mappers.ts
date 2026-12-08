// packages/dashboard/src/features/water/mappers.ts
// Pure functions converting raw API contracts to safe view models.
import { normalizeSeverity, worstOf, SEVERITY_RANK, type SeverityLevel } from '@/lib/severity'
import type {
  WaterIndicator,
  WaterPrediction,
  MapFeature,
  IndicatorVM,
  PredictionVM,
  MapFeatureVM,
  AssetSummaryVM,
  AssetTelemetryVM,
  OperationalNoteVM,
} from '@/features/water/types'

export function mapIndicator(raw: WaterIndicator): IndicatorVM {
  return {
    id: raw.id,
    regionId: raw.region_id,
    weekStart: raw.week_start_date,
    waiScore: raw.wai_score,
    severity: normalizeSeverity(raw.severity),
    surfaceWaterAreaKm2: raw.surface_water_area_km2,
    surfaceWaterChangePct: raw.surface_water_change_pct,
    rainfallMm30day: raw.rainfall_mm_30day,
    rainfallAnomaly: raw.rainfall_anomaly,
    etMm8day: raw.et_mm_8day,
    etAnomaly: raw.et_anomaly,
    dataSourceVersion: raw.data_source_version,
    dataStatus: raw.data_status,
    dataQuality: raw.data_quality,
    dataProvider: raw.data_provider,
    waiModelVersion: raw.wai_model_version,
    sourceObservedAt: raw.source_observed_at,
    lastValidatedAt: raw.last_validated_at,
    qualityStatus: raw.quality_status ?? null,
  }
}

export function mapIndicatorList(raw: WaterIndicator[]): IndicatorVM[] {
  return (raw ?? []).map(mapIndicator)
}

export function mapPrediction(raw: any): PredictionVM {
  return {
    id: raw.id,
    regionId: raw.region_id,
    targetWeekStart: raw.target_week_start_date,
    modelType: raw.model_type,
    modelVersion: raw.model_version,
    predictedSeverity: normalizeSeverity(raw.predicted_severity),
    predictedWaiScore: raw.predicted_wai_score,
    confidence: raw.confidence,
    lowerBound: raw.lower_bound ?? null,
    upperBound: raw.upper_bound ?? null,
  }
}

export function mapPredictionList(raw: any[]): PredictionVM[] {
  return (raw ?? []).map(mapPrediction)
}

export function mapMapFeature(raw: MapFeature): MapFeatureVM {
  return {
    regionId: raw.properties.region_id,
    name: raw.properties.name,
    regionType: raw.properties.region_type,
    waiScore: raw.properties.wai_score,
    severity: normalizeSeverity(raw.properties.severity),
    rainfallMm30day: raw.properties.rainfall_mm_30day,
    etMm8day: raw.properties.et_mm_8day,
    geometry: raw.geometry,
  }
}

export function mapMapFeatureList(raw: MapFeature[]): MapFeatureVM[] {
  return (raw ?? []).map(mapMapFeature)
}

export function worstSeverityOf(levels: Array<SeverityLevel | null | undefined>): SeverityLevel {
  return worstOf(levels)
}

export function rankOf(level: SeverityLevel): number {
  return SEVERITY_RANK[level]
}

export function sortBySeverity<T>(
  items: T[],
  severityOf: (item: T) => SeverityLevel | null | undefined = (i: any) => i.severity,
  desc = true
): T[] {
  return [...items].sort((a, b) => {
    const diff =
      rankOf(severityOf(a) ?? 'Normal') - rankOf(severityOf(b) ?? 'Normal')
    return desc ? -diff : diff
  })
}

export function regionNameById(
  regions: Array<{ id: number; name: string }>,
  id: number | undefined
): string {
  if (!id) return '—'
  return regions.find((r) => r.id === id)?.name ?? `Region #${id}`
}

// The operational API reports official IRSA/FFD units (feet, cusecs); the
// operator console displays metres and m³/s, so convert at the boundary.
const FT_TO_M = 0.3048
const CUSEC_TO_CUMEC = 0.0283168

function ftToM(v: unknown): number | null {
  return v == null ? null : Math.round(Number(v) * FT_TO_M * 100) / 100
}

function cusecToCumec(v: unknown): number | null {
  return v == null ? null : Math.round(Number(v) * CUSEC_TO_CUMEC * 10) / 10
}

function officialStatus(status: unknown): string | null {
  if (status == null) return null
  const s = String(status)
  return /OFFICIAL/i.test(s) ? 'Official' : s
}

export function mapAssetTelemetry(raw: any): AssetTelemetryVM {
  // Operational reading: { observed_at, water_level_ft, inflow_cusecs, ... }
  if (raw && ('observed_at' in raw || 'water_level_ft' in raw)) {
    return {
      id: raw.id,
      assetId: raw.asset_id,
      recordedAt: raw.observed_at,
      reservoirLevelM: ftToM(raw.water_level_ft),
      storagePct: raw.storage_percent ?? null,
      inflowCumecs: cusecToCumec(raw.inflow_cusecs),
      outflowCumecs: cusecToCumec(raw.outflow_cusecs),
      dischargeCumecs: cusecToCumec(raw.discharge_cusecs),
      dataStatus: officialStatus(raw.data_status),
      source: raw.source ?? null,
    }
  }
  return {
    id: raw.id,
    assetId: raw.asset_id,
    recordedAt: raw.recorded_at,
    reservoirLevelM: raw.reservoir_level_m,
    storagePct: raw.storage_pct,
    inflowCumecs: raw.inflow_cumecs,
    outflowCumecs: raw.outflow_cumecs,
    dischargeCumecs: raw.discharge_cumecs,
    dataStatus: raw.data_status,
    source: raw.source,
  }
}

export function mapAssetSummary(raw: any): AssetSummaryVM {
  // /operational/assets carries the latest official reading inline
  // (current_level_ft, current_inflow, ...) instead of a nested `latest`.
  const operationalLatest: AssetTelemetryVM | null =
    raw.last_observed_at != null
      ? {
          id: raw.id,
          assetId: raw.id,
          recordedAt: raw.last_observed_at,
          reservoirLevelM: ftToM(raw.current_level_ft),
          storagePct: null,
          inflowCumecs: cusecToCumec(raw.current_inflow),
          outflowCumecs: cusecToCumec(raw.current_outflow),
          dischargeCumecs: cusecToCumec(raw.current_discharge),
          dataStatus: 'Official',
          source: raw.latest_source ?? null,
        }
      : null
  return {
    id: raw.id,
    name: raw.name ?? raw.canonical_name,
    assetType: raw.asset_type,
    regionId: raw.region_id,
    latest: raw.latest ? mapAssetTelemetry(raw.latest) : operationalLatest,
  }
}

export function mapAssetSummaryList(raw: any[]): AssetSummaryVM[] {
  return (raw ?? []).map(mapAssetSummary)
}

export function mapAssetReadingsList(raw: any[]): AssetTelemetryVM[] {
  return (raw ?? []).map(mapAssetTelemetry)
}

export function mapOperationalNote(raw: any): OperationalNoteVM {
  return {
    id: raw.id,
    assetId: raw.asset_id,
    note: raw.note,
    createdByUserId: raw.created_by_user_id,
    createdByName: raw.created_by_name ?? null,
    createdAt: raw.created_at,
  }
}

export function mapOperationalNoteList(raw: any[]): OperationalNoteVM[] {
  return (raw ?? []).map(mapOperationalNote)
}
