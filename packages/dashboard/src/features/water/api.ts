// packages/dashboard/src/features/water/api.ts
// Typed HTTP client for the AquaVision service (/water/* endpoints).
import axios from 'axios'
import { API_BASE_URL } from '@/lib/config'
import type {
  AlertSummary,
  Freshness,
  WaterOverview,
  WaterIndicator,
  WaterPrediction,
  WaterReport,
  Region,
  WaterMap,
  SurfaceWaterResponse,
  AssetSummaryVM as AssetSummary,
  AssetTelemetryVM as AssetReading,
  OperationalNoteVM as AssetOperationalNote,
  OperationalAsset,
  OperationalObservation,
  OperationalAlert,
  OperationalThreshold,
  DownstreamImpact,
  FFDObservation,
  FFDIngestResult,
  MLPrediction,
  MLTrainResult,
  MLAnomaly,
  MLAnomalyTrainResult,
  MLAnomalyHistory,
  MLAnomalySummary,
  PipelineHealth,
  AssetWeeklySummary,
  ModelPerformance,
  V2AssetPrediction,
  V2NationalOverview,
  V2ForecastChart,
  V2Reliability,
  ForecastSeries,
  Verification,
  AlertQueue,
  TimelineItem,
  EscalationsBoard,
  AlertKpis,
  AssignableUser,
  InstructionTemplate,
  WorkflowInstruction,
  StressAlertRow,
  WaiTodayResponse,
  WaiThresholdsResponse,
  WaiValidationResponse,
} from '@/features/water/types'

export const waterClient = axios.create({
  baseURL: `${API_BASE_URL}/water`,
  headers: { 'Content-Type': 'application/json' },
})

waterClient.interceptors.request.use((config) => {
  const token = typeof window !== 'undefined' ? sessionStorage.getItem('access_token') : null
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

export interface IndicatorParams {
  region_id?: number
  severity?: string
  week_start_date?: string
  limit?: number
}

export interface IndicatorIngestPayload {
  region_id: number
  week_start_date: string
  surface_water_area_km2?: number | null
  surface_water_change_pct?: number | null
  rainfall_mm_30day?: number | null
  rainfall_anomaly?: number | null
  et_mm_8day?: number | null
  et_anomaly?: number | null
  wai_score: number
  data_source_version?: string | null
  data_status?: string | null
  data_quality?: string | null
  data_provider?: string | null
  wai_model_version?: string | null
}

export interface EpisodeRollupRow {
  id: number
  episode_key: string
  title: string
  severity: string
  status: string
  asset_id: number | null
  asset_name: string | null
  started_at: string
  resolved_at: string | null
  duration_hours: number
  alert_count: number
  open_alert_count: number
  peak_severity: string
  worst_impact_population: number | null
  notes: string | null
}

export interface ModelVersionRow {
  id: number
  model_type: string
  asset_id: number | null
  version: string
  status: 'EXPERIMENTAL' | 'SHADOW' | 'APPROVED' | 'REJECTED' | 'PRODUCTION'
  metrics: Record<string, number | boolean | null>
  validation_report_id: number | null
  validation_recommendation: string | null
  trained_at: string | null
  approved_at: string | null
  approved_by: string | null
  notes: string | null
  allowed_transitions: string[]
}

export const waterApi = {
  getFreshness: async (): Promise<Freshness> => {
    const { data } = await waterClient.get('/freshness')
    return data
  },

  getAlertSummary: async (): Promise<AlertSummary> => {
    const { data } = await waterClient.get('/operational/alerts/summary')
    return data
  },

  getOverview: async (): Promise<WaterOverview> => {
    const { data } = await waterClient.get('/overview')
    return data
  },

  getSurfaceWater: async (): Promise<SurfaceWaterResponse> => {
    const { data } = await waterClient.get('/surface-water')
    return data
  },

  getIndicators: async (params: IndicatorParams = {}): Promise<WaterIndicator[]> => {
    const { data } = await waterClient.get('/indicators', { params })
    return data
  },

  getPredictions: async (
    params: { region_id?: number; include_actual?: boolean } = {},
  ): Promise<WaterPrediction[]> => {
    const { data } = await waterClient.get('/predictions', { params })
    return data
  },

  getWaiToday: async (): Promise<WaiTodayResponse> => {
    const { data } = await waterClient.get('/wai/today')
    return data
  },

  getWaiThresholds: async (): Promise<WaiThresholdsResponse> => {
    const { data } = await waterClient.get('/wai/thresholds')
    return data
  },

  getWaiValidation: async (): Promise<WaiValidationResponse> => {
    const { data } = await waterClient.get('/wai/validation')
    return data
  },

  getAlerts: async (params: { status?: string; severity?: string; limit?: number } = {}): Promise<any[]> => {
    const { data } = await waterClient.get('/operational/alerts', { params })
    return data
  },

  getMapData: async (params: { week?: string; region_type?: string } = {}): Promise<WaterMap> => {
    const { data } = await waterClient.get('/map-data', { params })
    return data
  },

  getRegions: async (): Promise<Region[]> => {
    const { data } = await waterClient.get('/regions')
    return data
  },

  getReports: async (params: { scope?: string } = {}): Promise<any[]> => {
    const { data } = await waterClient.get('/reports', { params })
    return data
  },

  generateReport: async (): Promise<WaterReport> => {
    const { data } = await waterClient.post('/reports/generate')
    return data
  },

  downloadReport: async (reportId: number): Promise<Blob> => {
    const { data } = await waterClient.get(`/reports/${reportId}/download`, { responseType: 'blob' })
    return data
  },

  exportIndicatorsCsv: async (params: IndicatorParams = {}): Promise<Blob> => {
    const { data } = await waterClient.get('/export/indicators.csv', { params, responseType: 'blob' })
    return data
  },

  exportIndicatorsGeoJson: async (params: IndicatorParams = {}): Promise<Blob> => {
    const { data } = await waterClient.get('/export/indicators.geojson', { params, responseType: 'blob' })
    return data
  },

  exportRegionsGeoJson: async (): Promise<Blob> => {
    const { data } = await waterClient.get('/export/regions.geojson', { responseType: 'blob' })
    return data
  },

  createIndicator: async (payload: IndicatorIngestPayload): Promise<WaterIndicator> => {
    const { data } = await waterClient.post('/indicators', payload)
    return data
  },

  getAssets: async (): Promise<OperationalAsset[]> => {
    const { data } = await waterClient.get('/operational/assets')
    return data
  },

  getAssetReadings: async (assetId: number, limit = 60): Promise<AssetReading[]> => {
    const { data } = await waterClient.get(`/operational/assets/${assetId}/readings`, { params: { limit } })
    return data
  },

  getAssetNotes: async (assetId: number): Promise<AssetOperationalNote[]> => {
    const { data } = await waterClient.get(`/operational/assets/${assetId}/notes`)
    return data
  },

  addAssetNote: async (assetId: number, note: string): Promise<AssetOperationalNote> => {
    const { data } = await waterClient.post(`/operational/assets/${assetId}/notes`, { note })
    return data
  },

  // ─── Operational (IRSA-based) API ──────────────────────────────────────

  getOperationalAssets: async (params: { asset_type?: string } = {}): Promise<OperationalAsset[]> => {
    const { data } = await waterClient.get('/operational/assets', { params })
    return data
  },

  getOperationalAsset: async (assetId: number): Promise<OperationalAsset> => {
    const { data } = await waterClient.get(`/operational/assets/${assetId}`)
    return data
  },

  getOperationalObservations: async (assetId: number, days = 7): Promise<OperationalObservation[]> => {
    const { data } = await waterClient.get(`/operational/assets/${assetId}/observations`, { params: { days } })
    return data
  },

  getOperationalAlerts: async (params: { open_only?: boolean; status?: string; severity?: string; asset_id?: number; limit?: number } = {}): Promise<OperationalAlert[]> => {
    const { data } = await waterClient.get('/operational/alerts', { params })
    return data
  },

  ackOperationalAlert: async (alertId: number, performedBy = 'Operator', notes?: string): Promise<OperationalAlert> => {
    const { data } = await waterClient.post(`/operational/alerts/${alertId}/ack`, { performed_by: performedBy, notes })
    return data
  },

  resolveOperationalAlert: async (alertId: number, performedBy = 'Operator', notes?: string): Promise<OperationalAlert> => {
    const { data } = await waterClient.post(`/operational/alerts/${alertId}/resolve`, { performed_by: performedBy, notes })
    return data
  },

  investigateOperationalAlert: async (alertId: number, performedBy = 'Operator', notes?: string): Promise<OperationalAlert> => {
    const { data } = await waterClient.post(`/operational/alerts/${alertId}/investigate`, { performed_by: performedBy, notes })
    return data
  },

  escalateOperationalAlert: async (alertId: number, performedBy = 'Operator', notes?: string): Promise<OperationalAlert> => {
    const { data } = await waterClient.post(`/operational/alerts/${alertId}/escalate`, { performed_by: performedBy, notes })
    return data
  },

  getOperationalThresholds: async (): Promise<OperationalThreshold[]> => {
    const { data } = await waterClient.get('/operational/thresholds')
    return data
  },

  updateOperationalThreshold: async (thresholdId: number, payload: Partial<OperationalThreshold>): Promise<OperationalThreshold> => {
    const { data } = await waterClient.put(`/operational/thresholds/${thresholdId}`, payload)
    return data
  },

  evaluateThresholds: async (): Promise<{ assets_checked: number; new_alerts: number; alerts: Record<string, any[]> }> => {
    const { data } = await waterClient.post('/operational/evaluate')
    return data
  },

  getDownstreamImpact: async (assetId: number): Promise<DownstreamImpact> => {
    const { data } = await waterClient.get(`/operational/impact/${assetId}`)
    return data
  },

  // ─── FFD/PMD Flood Bulletin ─────────────────────────────────────────────

  getFFDObservations: async (params: { asset_id?: number; target_date?: string } = {}): Promise<FFDObservation[]> => {
    const { data } = await waterClient.get('/operational/ffd', { params })
    return data
  },

  triggerFFDIngest: async (targetDate?: string): Promise<FFDIngestResult> => {
    const params: Record<string, string> = {}
    if (targetDate) params.target_date = targetDate
    const { data } = await waterClient.post('/operational/ffd/ingest', null, { params })
    return data
  },

  // ─── ML Predictions ────────────────────────────────────────────────────────

  getMLPredictions: async (assetId: number, horizons = '7'): Promise<MLPrediction[]> => {
    const { data } = await waterClient.get(`/ml/predictions/${assetId}`, { params: { horizons } })
    return data
  },

  // ─── AquaVision v2 Predictions ────────────────────────────────────────────

  getV2Prediction: async (assetId: number): Promise<V2AssetPrediction> => {
    const { data } = await waterClient.get(`/v2/predict/${assetId}`)
    return data
  },

  getV2NationalOverview: async (): Promise<V2NationalOverview> => {
    const { data } = await waterClient.get('/v2/national-overview')
    return data
  },

  getV2ForecastChart: async (assetId: number): Promise<V2ForecastChart> => {
    const { data } = await waterClient.get(`/v2/asset/${assetId}/forecast-chart`)
    return data
  },

  getV2Reliability: async (series: ForecastSeries = 'dashboard'): Promise<V2Reliability> => {
    const { data } = await waterClient.get('/v2/reliability', { params: { series } })
    return data
  },

  getVerification: async (series: ForecastSeries): Promise<Verification> => {
    const { data } = await waterClient.get('/v2/verification', { params: { series } })
    return data
  },

  triggerMLTrain: async (horizons: number[] = [7]): Promise<MLTrainResult> => {
    const { data } = await waterClient.post('/ml/train', { horizons })
    return data
  },

  // ─── ML Anomaly Detection ──────────────────────────────────────────────────

  getMLAnomalies: async (assetId: number, topN = 5): Promise<MLAnomaly[]> => {
    const { data } = await waterClient.get(`/ml/anomalies/${assetId}`, { params: { top_n: topN } })
    return data
  },

  trainAnomalyDetectors: async (): Promise<MLAnomalyTrainResult> => {
    const { data } = await waterClient.post('/ml/anomalies/train')
    return data
  },

  getMLAnomalySummary: async (days = 30): Promise<MLAnomalySummary> => {
    const { data } = await waterClient.get('/ml/anomalies/summary', { params: { days } })
    return data
  },

  getMLAnomalyHistory: async (assetId: number, days = 90): Promise<MLAnomalyHistory> => {
    const { data } = await waterClient.get(`/ml/anomalies/${assetId}/history`, { params: { days } })
    return data
  },

  // ─── Admin: Pipeline Health ───────────────────────────────────────────────

  getPipelineHealth: async (): Promise<PipelineHealth> => {
    const { data } = await axios.get(`${API_BASE_URL}/api/v1/admin/pipeline-health`)
    return data
  },

  // ─── Weekly Observation Summary (Analyst) ────────────────────────────────

  getWeeklySummary: async (weeks = 16, assetId?: number): Promise<AssetWeeklySummary[]> => {
    const params: Record<string, any> = { weeks }
    if (assetId) params.asset_id = assetId
    const { data } = await waterClient.get('/operational/weekly-summary', { params })
    return data
  },

  // ─── Model Performance (Analyst) ─────────────────────────────────────────

  getModelPerformance: async (): Promise<ModelPerformance[]> => {
    const { data } = await waterClient.get('/ml/model-performance')
    return data
  },

  // ─── WAI Stress Alerts ───────────────────────────────────────────────────

  getStressAlerts: async (params: { status?: string; severity?: string; region_id?: number; limit?: number } = {}): Promise<StressAlertRow[]> => {
    const { data } = await waterClient.get('/stress-alerts', { params })
    return data
  },

  ackStressAlert: async (id: number, performedBy = 'Operator'): Promise<any> => {
    const { data } = await waterClient.post(`/stress-alerts/${id}/ack`, { performed_by: performedBy })
    return data
  },

  resolveStressAlert: async (id: number, performedBy = 'Operator'): Promise<any> => {
    const { data } = await waterClient.post(`/stress-alerts/${id}/resolve`, { performed_by: performedBy })
    return data
  },

  // ─── ML Model Management ──────────────────────────────────────────────

  getModelMetadata: async (): Promise<any> => {
    const { data } = await waterClient.get('/ml/model-metadata')
    return data
  },

  getModelStatus: async (): Promise<any> => {
    const { data } = await waterClient.get('/ml/model-status')
    return data
  },

  trainAllModels: async (): Promise<any> => {
    const { data } = await waterClient.post('/ml/train-all')
    return data
  },

  validateAllModels: async (): Promise<any> => {
    const { data } = await waterClient.post('/ml/validate-all')
    return data
  },

  getValidationReports: async (params: { asset_id?: number; model_type?: string; limit?: number } = {}): Promise<any> => {
    const { data } = await waterClient.get('/ml/validation-reports', { params })
    return data
  },

  // ─── Model Registry (lifecycle: EXPERIMENTAL → SHADOW → APPROVED → PRODUCTION) ─

  getRegistryModels: async (params: { model_type?: string; status?: string; asset_id?: number; limit?: number } = {}): Promise<ModelVersionRow[]> => {
    const { data } = await waterClient.get('/registry/models', { params })
    return data
  },

  transitionModel: async (modelVersionId: number, action: 'approve' | 'promote' | 'reject', notes?: string): Promise<ModelVersionRow> => {
    const { data } = await waterClient.post(`/registry/models/${modelVersionId}/${action}`, notes ? { notes } : {})
    return data
  },

  // ─── Alert workflow (instructions / queue / timeline / KPIs) ────────────

  getAlertQueue: async (scope = 'auto'): Promise<AlertQueue> => {
    const { data } = await waterClient.get('/alerts/queue', { params: { scope } })
    return data
  },

  getAlertTimeline: async (alertId: number): Promise<TimelineItem[]> => {
    const { data } = await waterClient.get(`/alerts/${alertId}/timeline`)
    return data
  },

  getEscalations: async (): Promise<EscalationsBoard> => {
    const { data } = await waterClient.get('/alerts/escalations')
    return data
  },

  getEpisodeRollups: async (params: { status?: string; limit?: number } = {}): Promise<EpisodeRollupRow[]> => {
    const { data } = await waterClient.get('/alerts/episodes', { params })
    return data
  },

  getAlertKpis: async (): Promise<AlertKpis> => {
    const { data } = await waterClient.get('/alerts/kpis')
    return data
  },

  getInstructionTemplates: async (): Promise<Record<string, InstructionTemplate>> => {
    const { data } = await waterClient.get('/alerts/instruction-templates')
    return data
  },

  getAssignables: async (role = 'field_officer'): Promise<AssignableUser[]> => {
    const { data } = await waterClient.get('/workflow/assignables', { params: { role } })
    return data
  },

  assignAlert: async (alertId: number, assignedTo: string, assignedToUserId?: number): Promise<any> => {
    const { data } = await waterClient.post(`/alerts/${alertId}/assign`, {
      assigned_to: assignedTo,
      assigned_to_user_id: assignedToUserId,
    })
    return data
  },

  // ─── Soft OT (software PLC / RTU) ────────────────────────────────────────

  getOtStatus: async (): Promise<any> => {
    const { data } = await waterClient.get('/ot/status')
    return data
  },

  getOtProcessView: async (): Promise<any> => {
    const { data } = await waterClient.get('/ot/process-view')
    return data
  },

  getOtReportSection: async (): Promise<any> => {
    const { data } = await waterClient.get('/reports/ot-section')
    return data
  },

  getOtDevices: async (): Promise<any[]> => {
    const { data } = await waterClient.get('/ot/devices')
    return data
  },

  getOtDevice: async (id: number): Promise<any> => {
    const { data } = await waterClient.get(`/ot/devices/${id}`)
    return data
  },

  getOtCommands: async (limit = 50): Promise<any[]> => {
    const { data } = await waterClient.get('/ot/commands', { params: { limit } })
    return data
  },

  runOtTick: async (): Promise<any> => {
    const { data } = await waterClient.post('/ot/tick')
    return data
  },

  gotoOtDay: async (day: string): Promise<any> => {
    const { data } = await waterClient.post('/ot/replay/goto', { day })
    return data
  },

  /** One station, or every station when no id is given, back on the official day. */
  resetOt: async (assetId?: number): Promise<any> => {
    const { data } = await waterClient.post('/ot/reset', { asset_id: assetId ?? null })
    return data
  },

  otSetpoint: async (assetId: number, value: number, tag = 'AO.gate_cmd_pct'): Promise<any> => {
    const { data } = await waterClient.post('/ot/hmi/setpoint', {
      asset_id: assetId,
      tag,
      value,
      actor: 'virtual-hmi',
    })
    return data
  },

  issueInstruction: async (
    alertId: number,
    payload: {
      instruction_text: string
      assigned_to: string
      assigned_to_user_id?: number
      due_at?: string
      template_key?: string
    },
  ): Promise<WorkflowInstruction> => {
    const { data } = await waterClient.post(`/alerts/${alertId}/instructions`, payload)
    return data
  },

  acceptInstruction: async (id: number): Promise<WorkflowInstruction> => {
    const { data } = await waterClient.post(`/instructions/${id}/accept`)
    return data
  },

  progressInstruction: async (id: number): Promise<WorkflowInstruction> => {
    const { data } = await waterClient.post(`/instructions/${id}/progress`)
    return data
  },

  reportInstruction: async (
    id: number,
    reportText: string,
    reportData?: Record<string, unknown>,
  ): Promise<WorkflowInstruction> => {
    const { data } = await waterClient.post(`/instructions/${id}/report`, {
      report_text: reportText,
      report_data: reportData,
    })
    return data
  },

  otFault: async (assetId: number, kind: string): Promise<any> => {
    const { data } = await waterClient.post('/ot/hmi/fault', {
      asset_id: assetId,
      kind,
      actor: 'virtual-hmi',
    })
    return data
  },

  verifyInstruction: async (id: number, note: string): Promise<WorkflowInstruction> => {
    const { data } = await waterClient.post(`/instructions/${id}/verify`, { note })
    return data
  },

  rejectInstruction: async (id: number, reason: string): Promise<WorkflowInstruction> => {
    const { data } = await waterClient.post(`/instructions/${id}/reject`, { reason })
    return data
  },

  waiveInstruction: async (id: number, reason: string): Promise<WorkflowInstruction> => {
    const { data } = await waterClient.post(`/instructions/${id}/waive`, { reason })
    return data
  },

  sendTestAlert: async (): Promise<{ alert_id: number; channels_configured: boolean; dispatch: Record<string, number> | null; recipients: string[] }> => {
    const { data } = await waterClient.post('/alerts/test')
    return data
  },
}