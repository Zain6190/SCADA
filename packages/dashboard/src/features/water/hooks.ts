// packages/dashboard/src/features/water/hooks.ts
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { waterApi } from '@/features/water/api'
import {
  mapIndicatorList,
  mapPredictionList,
  mapMapFeatureList,
  mapAssetSummaryList,
  mapAssetReadingsList,
  mapOperationalNoteList,
} from '@/features/water/mappers'
import type { IndicatorParams, IndicatorIngestPayload } from '@/features/water/api'
import { REFRESH_INTERVAL } from '@/lib/config'

export const waterKeys = {
  all: ['water'] as const,
  overview: () => [...waterKeys.all, 'overview'] as const,
  freshness: () => [...waterKeys.all, 'freshness'] as const,
  alertSummary: () => [...waterKeys.all, 'operational-alerts', 'summary'] as const,
  surfaceWater: () => [...waterKeys.all, 'surface-water'] as const,
  indicators: (params: IndicatorParams) => [...waterKeys.all, 'indicators', params] as const,
  predictions: () => [...waterKeys.all, 'predictions'] as const,
  alerts: (params: Record<string, unknown> = {}) => [...waterKeys.all, 'alerts', params] as const,
  stressAlerts: (params: Record<string, unknown> = {}) => [...waterKeys.all, 'stress-alerts', params] as const,
  operationalAlerts: (params: Record<string, unknown> = {}) => [...waterKeys.all, 'operational-alerts', params] as const,
  map: () => [...waterKeys.all, 'map'] as const,
  regions: () => [...waterKeys.all, 'regions'] as const,
  reports: () => [...waterKeys.all, 'reports'] as const,
  assets: () => [...waterKeys.all, 'assets'] as const,
  operationalAssets: () => [...waterKeys.all, 'operational-assets'] as const,
  observations: (assetId: number | null | undefined, days: number) =>
    [...waterKeys.all, 'assets', assetId, 'observations', days] as const,
  assetReadings: (assetId: number | null | undefined) =>
    [...waterKeys.all, 'assets', assetId, 'readings'] as const,
  assetNotes: (assetId: number | null | undefined) =>
    [...waterKeys.all, 'assets', assetId, 'notes'] as const,
  waiThresholds: () => [...waterKeys.all, 'wai', 'thresholds'] as const,
}

export function useWaterOverview() {
  return useQuery({
    queryKey: waterKeys.all,
    queryFn: waterApi.getOverview,
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useFreshness() {
  return useQuery({
    queryKey: waterKeys.freshness(),
    queryFn: waterApi.getFreshness,
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useAlertSummary() {
  return useQuery({
    queryKey: waterKeys.alertSummary(),
    queryFn: waterApi.getAlertSummary,
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useSurfaceWater() {
  return useQuery({
    queryKey: waterKeys.surfaceWater(),
    queryFn: waterApi.getSurfaceWater,
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useWaiThresholds() {
  return useQuery({
    queryKey: waterKeys.waiThresholds(),
    queryFn: waterApi.getWaiThresholds,
    staleTime: 10 * 60 * 1000,
  })
}

export function useWaterIndicators(params: IndicatorParams = {}) {
  return useQuery({
    queryKey: waterKeys.indicators(params),
    queryFn: async () => mapIndicatorList(await waterApi.getIndicators(params)),
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useWaterPredictions() {
  return useQuery({
    queryKey: waterKeys.predictions(),
    queryFn: async () => mapPredictionList(await waterApi.getPredictions()),
    refetchInterval: REFRESH_INTERVAL,
  })
}

// ─── Operational Alerts ─────────────────────────────────────────────────────

export function useOperationalAlerts(params: { open_only?: boolean; status?: string; severity?: string; asset_id?: number; limit?: number } = {}) {
  return useQuery({
    queryKey: waterKeys.operationalAlerts(params),
    queryFn: () => waterApi.getOperationalAlerts(params),
    refetchInterval: REFRESH_INTERVAL,
  })
}

// Alias: legacy pages that still call useWaterAlerts
export function useWaterAlerts(params: { open_only?: boolean; status?: string; severity?: string; limit?: number } = {}) {
  return useQuery({
    queryKey: waterKeys.alerts(params),
    queryFn: () => waterApi.getOperationalAlerts(params),
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useStressAlerts(params: { status?: string; severity?: string; region_id?: number; limit?: number } = {}) {
  return useQuery({
    queryKey: waterKeys.stressAlerts(params),
    queryFn: () => waterApi.getStressAlerts(params),
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useAckOperationalAlert() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: { alertId: number; performedBy?: string; notes?: string }) =>
      waterApi.ackOperationalAlert(payload.alertId, payload.performedBy ?? 'Admin', payload.notes),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: waterKeys.all })
    },
  })
}

export function useResolveOperationalAlert() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: { alertId: number; performedBy?: string; notes?: string }) =>
      waterApi.resolveOperationalAlert(payload.alertId, payload.performedBy ?? 'Admin', payload.notes),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: waterKeys.all })
    },
  })
}

export function useInvestigateOperationalAlert() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: { alertId: number; performedBy?: string; notes?: string }) =>
      waterApi.investigateOperationalAlert(payload.alertId, payload.performedBy ?? 'Admin', payload.notes),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: waterKeys.all })
    },
  })
}

export function useEscalateOperationalAlert() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: { alertId: number; performedBy?: string; notes?: string }) =>
      waterApi.escalateOperationalAlert(payload.alertId, payload.performedBy ?? 'Admin', payload.notes),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: waterKeys.all })
    },
  })
}

// ─── Assets & Observations (overview charts) ─────────────────────────────────

export function useOperationalAssets() {
  return useQuery({
    queryKey: waterKeys.operationalAssets(),
    queryFn: () => waterApi.getOperationalAssets(),
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useAssetObservations(assetId: number | null | undefined, days = 30) {
  return useQuery({
    queryKey: waterKeys.observations(assetId, days),
    queryFn: () => waterApi.getOperationalObservations(assetId as number, days),
    enabled: !!assetId,
    refetchInterval: REFRESH_INTERVAL,
  })
}

// ─── Map Data ───────────────────────────────────────────────────────────────

export function useWaterMapData(params: { week?: string; region_type?: string } = {}) {
  return useQuery({
    queryKey: waterKeys.map(),
    queryFn: async () => mapMapFeatureList((await waterApi.getMapData(params)).features),
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useWaterRegions() {
  return useQuery({
    queryKey: waterKeys.regions(),
    queryFn: waterApi.getRegions,
    staleTime: 5 * 60 * 1000,
  })
}

export function useWaterReports() {
  return useQuery({
    queryKey: waterKeys.reports(),
    queryFn: async () => waterApi.getReports(),
  })
}

export function useGenerateReport() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => waterApi.generateReport(),
    onSuccess: (report) => {
      qc.invalidateQueries({ queryKey: waterKeys.reports() })
      return report
    },
  })
}

export function useDownloadReport() {
  return useMutation({
    mutationFn: waterApi.downloadReport,
  })
}

export function useWaterAssets() {
  return useQuery({
    queryKey: waterKeys.assets(),
    queryFn: async () => mapAssetSummaryList(await waterApi.getAssets()),
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useAssetReadings(assetId: number | null | undefined) {
  return useQuery({
    queryKey: waterKeys.assetReadings(assetId),
    queryFn: async () => mapAssetReadingsList(await waterApi.getAssetReadings(assetId as number)),
    enabled: !!assetId,
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useAssetNotes(assetId: number | null | undefined) {
  return useQuery({
    queryKey: waterKeys.assetNotes(assetId),
    queryFn: async () => mapOperationalNoteList(await waterApi.getAssetNotes(assetId as number)),
    enabled: !!assetId,
    refetchInterval: REFRESH_INTERVAL,
  })
}

export function useAddAssetNote() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: { assetId: number; note: string }) =>
      waterApi.addAssetNote(payload.assetId, payload.note),
    onSuccess: (_data, vars) => {
      qc.invalidateQueries({ queryKey: waterKeys.assetNotes(vars.assetId) })
    },
  })
}

export function useCreateIndicator() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: IndicatorIngestPayload) => waterApi.createIndicator(payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: waterKeys.all })
    },
  })
}

// ─── Admin Hooks ──────────────────────────────────────────────────────────

export const adminKeys = {
  pipelineHealth: () => [...waterKeys.all, 'admin', 'pipeline-health'] as const,
}

export function usePipelineHealth() {
  return useQuery({
    queryKey: adminKeys.pipelineHealth(),
    queryFn: waterApi.getPipelineHealth,
    refetchInterval: REFRESH_INTERVAL,
  })
}
