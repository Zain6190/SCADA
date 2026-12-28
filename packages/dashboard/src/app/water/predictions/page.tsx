// packages/dashboard/src/app/water/predictions/page.tsx
// AquaVision Predictions - Flood (XGBoost per-asset) + Water Stress (WAI per-region).
'use client'

import { useState, useEffect } from 'react'
import { Cpu, RefreshCw, AlertTriangle, FlaskConical, TrendingUp, Activity, Zap, Waves, ClipboardCheck } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Spinner, ErrorState, EmptyState } from '@/components/ui/state'
import { waterApi } from '@/features/water/api'
import { ReliabilityBadge } from '@/features/water/reliability-badge'
import type {
  MLPrediction, OperationalAsset, V2AssetPrediction, V2AssetReliability,
} from '@/features/water/types'
import { FORECAST_METHOD, todayFlow } from '@/features/water/forecast-method'
import { fmtNumber } from '@/lib/format'
import { useQuery, useMutation, useQueryClient, useQueries } from '@tanstack/react-query'
import V2PredictionsTab from './v2-tab'
import VerificationTab from './verification-tab'
import { REFRESH_INTERVAL } from '@/lib/config'

const RISK_COLORS: Record<string, string> = {
  NORMAL: 'bg-ok-soft text-ok border-ok/25',
  WATCH: 'bg-brand-soft text-brand border-brand/25',
  WARNING: 'bg-warn-soft text-warn border-warn/25',
  CRITICAL: 'bg-crit-soft text-crit border-crit/25',
}

const RISK_DOT: Record<string, string> = {
  NORMAL: 'bg-ok',
  WATCH: 'bg-brand',
  WARNING: 'bg-warn',
  CRITICAL: 'bg-crit',
}

const SEVERITY_TONE: Record<string, 'red' | 'amber' | 'sky' | 'emerald' | 'slate'> = {
  Critical: 'red',
  Severe: 'amber',
  Stressed: 'sky',
  Moderate: 'emerald',
  Normal: 'emerald',
}

const ASSET_IDS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]

function statusTone(status?: string | null): 'red' | 'amber' | 'sky' | 'emerald' | 'slate' {
  switch (status) {
    case 'REJECTED':
      return 'red'
    case 'EXPERIMENTAL':
      return 'amber'
    case 'SHADOW':
      return 'sky'
    case 'APPROVED':
    case 'PRODUCTION':
      return 'emerald'
    default:
      return 'slate'
  }
}

interface WAIPrediction {
  id: number
  region_id: number
  target_week_start_date: string
  model_type: string
  model_version: string
  predicted_severity: string
  predicted_wai_score: number
  confidence: number | null
  lower_bound: number | null
  upper_bound: number | null
}

export default function PredictionsPage() {
  const [tab, setTab] = useState<'forecasts' | 'verify' | 'advanced'>('forecasts')
  const [advancedTab, setAdvancedTab] = useState<'v2' | 'flood' | 'wai'>('v2')

  const tabClass = (active: boolean) =>
    `rounded-lg px-4 py-2 text-sm font-medium transition-colors ${
      active ? 'bg-brand-soft text-brand' : 'text-ink-muted hover:text-ink'
    }`

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Predictions"
          sources={['irsa', 'wai']}
          description="Forecasts with the method named, and proof of how good they were."
          icon={<TrendingUp className="h-6 w-6" />}
        />

        {/* Tabs */}
        <div className="flex gap-1 rounded-xl border border-line-strong bg-surface-alt p-1 w-fit flex-wrap">
          <button onClick={() => setTab('forecasts')} className={tabClass(tab === 'forecasts')}>
            <Waves className="mr-1.5 inline h-4 w-4" />
            Forecasts
          </button>
          <button onClick={() => setTab('verify')} className={tabClass(tab === 'verify')}>
            <ClipboardCheck className="mr-1.5 inline h-4 w-4" />
            Predicted vs Actual
          </button>
          <button onClick={() => setTab('advanced')} className={tabClass(tab === 'advanced')}>
            <Cpu className="mr-1.5 inline h-4 w-4" />
            Advanced
          </button>
        </div>

        {tab === 'forecasts' && <ForecastTableTab />}
        {tab === 'verify' && <VerificationTab />}
        {tab === 'advanced' && (
          <div className="space-y-4">
            <p className="text-sm text-ink-muted">
              Model internals: per-station v2 detail, flood classifier and WAI model output.
              The headline forecasts and their track record are on the first two tabs.
            </p>
            <div className="flex gap-1 rounded-xl border border-line-strong bg-surface-alt p-1 w-fit flex-wrap">
              <button onClick={() => setAdvancedTab('v2')} className={tabClass(advancedTab === 'v2')}>
                <Zap className="mr-1.5 inline h-4 w-4" />
                AquaVision v2 detail
              </button>
              <button onClick={() => setAdvancedTab('flood')} className={tabClass(advancedTab === 'flood')}>
                <Cpu className="mr-1.5 inline h-4 w-4" />
                Flood Predictions
              </button>
              <button onClick={() => setAdvancedTab('wai')} className={tabClass(advancedTab === 'wai')}>
                <TrendingUp className="mr-1.5 inline h-4 w-4" />
                Water Stress Predictions
              </button>
            </div>
            {advancedTab === 'v2' && <V2PredictionsTab />}
            {advancedTab === 'flood' && <FloodPredictionsTab />}
            {advancedTab === 'wai' && <WAIPredictionsTab />}
          </div>
        )}
      </div>
    </AppShell>
  )
}

// ─── Forecasts tab (default): one table, method named ──────────────────────

function MethodPill({ method }: { method?: string | null }) {
  if (!method) return <span className="text-ink-subtle">—</span>
  const made = FORECAST_METHOD[method]
  return (
    <span
      title={made?.hint}
      className={`inline-block rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
        method === 'persistence'
          ? 'border-line-strong bg-surface-sunken text-ink-muted'
          : 'border-brand/25 bg-brand-soft text-brand'
      }`}
    >
      {made?.label ?? method}
    </span>
  )
}

// Method can differ per horizon (skill gate). One pill when it is the same
// everywhere; otherwise each horizon is labelled so nothing is hidden.
function MethodCell({ prediction }: { prediction: V2AssetPrediction }) {
  const byLead = prediction.model_metadata.method_by_lead ?? {}
  const methods = [3, 7, 14].map(d => byLead[String(d)] ?? null)
  const unique = Array.from(new Set(methods.filter(Boolean)))
  if (unique.length <= 1) return <MethodPill method={unique[0]} />
  return (
    <span className="flex flex-col items-start gap-1">
      {[3, 7, 14].map((d, i) => (
        <span key={d} className="flex items-center gap-1.5">
          <span className="text-xs text-ink-subtle">{d}d</span>
          <MethodPill method={methods[i]} />
        </span>
      ))}
    </span>
  )
}

function ForecastTableTab() {
  const overviewQuery = useQuery({
    queryKey: ['v2-national-overview'],
    queryFn: () => waterApi.getV2NationalOverview(),
    staleTime: 5 * 60_000,
    retry: 1,
  })
  const assetsQuery = useQuery<OperationalAsset[]>({
    queryKey: ['operational-assets'],
    queryFn: () => waterApi.getAssets(),
    staleTime: 5 * 60_000,
  })

  if (overviewQuery.isPending) return <Spinner label="Loading forecasts" />
  if (overviewQuery.isError || !overviewQuery.data) {
    return (
      <ErrorState
        title="Forecasts unavailable"
        message="The forecast service did not return station forecasts. Per-station detail is under Advanced."
        onRetry={() => void overviewQuery.refetch()}
      />
    )
  }

  const overview = overviewQuery.data
  const todayById = new Map<number, OperationalAsset>()
  for (const asset of assetsQuery.data ?? []) todayById.set(asset.id, asset)

  const stations = overview.provinces
    .flatMap(province => province.assets)
    .sort((a, b) => a.asset_name.localeCompare(b.asset_name))

  const cell = (prediction: V2AssetPrediction, days: number) => {
    const value = prediction.predictions[`${days}_day`]?.discharge?.value_cusecs
    return value != null ? fmtNumber(value, 0) : '—'
  }

  return (
    <div className="space-y-4">
      {overview.critical_alerts.length > 0 && (
        <div className="space-y-2">
          {overview.critical_alerts.map((alert, i) => (
            <div
              key={i}
              className={`rounded-lg border px-3 py-2 text-sm ${
                alert.level === 'CRITICAL'
                  ? 'border-crit/25 bg-crit-soft text-crit'
                  : 'border-warn/25 bg-warn-soft text-warn'
              }`}
            >
              <span className="font-semibold">{alert.level}</span>
              <span className="text-ink-muted"> · {alert.type} · {alert.lead_time}</span>
              <p className="mt-1 text-ink-muted">{alert.message}</p>
            </div>
          ))}
        </div>
      )}

      <div className="overflow-hidden rounded-xl border border-line bg-surface">
        <div className="border-b border-line px-4 py-3">
          <h2 className="text-base font-semibold text-ink">What will flow be?</h2>
          <p className="text-sm text-ink-subtle">
            One number per station and horizon (cusecs), with the method named. Where XGBoost loses to
            “flow stays as today” (persistence), persistence is shown instead — skill gate.
            Updated {overview.timestamp.slice(0, 16).replace('T', ' ')} UTC.
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line">
                <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Station</th>
                <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Today</th>
                <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">3 days</th>
                <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">7 days</th>
                <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">14 days</th>
                <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Method</th>
              </tr>
            </thead>
            <tbody>
              {stations.map(prediction => {
                const asset = todayById.get(prediction.asset_id)
                const today = todayFlow(asset)
                return (
                  <tr key={prediction.asset_id} className="border-b border-line last:border-0 hover:bg-surface-alt transition-colors">
                    <td className="px-4 py-2.5 font-medium text-ink">
                      {prediction.asset_name}
                      {asset?.last_observed_at && (
                        <span className="block text-xs font-normal text-ink-subtle">
                          observed {asset.last_observed_at.slice(0, 10)}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-2.5 text-right font-semibold tabular-nums text-ink">
                      {today != null ? fmtNumber(today, 0) : '—'}
                    </td>
                    <td className="px-4 py-2.5 text-right tabular-nums text-ink-muted">{cell(prediction, 3)}</td>
                    <td className="px-4 py-2.5 text-right tabular-nums text-ink-muted">{cell(prediction, 7)}</td>
                    <td className="px-4 py-2.5 text-right tabular-nums text-ink-muted">{cell(prediction, 14)}</td>
                    <td className="px-4 py-2.5"><MethodCell prediction={prediction} /></td>
                  </tr>
                )
              })}
              {stations.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-6 text-center text-ink-subtle">
                    No station forecasts returned.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <p className="border-t border-line px-4 py-2.5 text-sm text-ink-subtle">
          Today = latest official reading of the flow being forecast: outflow at Tarbela and Mangla, river flow elsewhere.
          Every shown forecast is stored in the append-only ledger and scored when the day arrives —
          backtest and live ledger are kept apart under Predicted vs Actual.
        </p>
      </div>
    </div>
  )
}

// ─── Flood Predictions Tab ──────────────────────────────────────────────────

function FloodPredictionsTab() {
  const queryClient = useQueryClient()
  const [expanded, setExpanded] = useState<number | null>(null)

  const trainMutation = useMutation({
    mutationFn: () => waterApi.triggerMLTrain([7]),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['ml-predictions'] }),
  })

  const { data: metadata } = useQuery({
    queryKey: ['ml-model-metadata'],
    queryFn: () => waterApi.getModelMetadata(),
    staleTime: 30 * 60_000,
  })

  const { data: modelStatus } = useQuery({
    queryKey: ['ml-model-status'],
    queryFn: () => waterApi.getModelStatus(),
    staleTime: 5 * 60_000,
  })

  const { data: reliability } = useQuery({
    queryKey: ['v2-reliability', 'xgboost'],
    queryFn: () => waterApi.getV2Reliability('xgboost'),
    staleTime: 5 * 60_000,
    retry: 1,
  })

  const { data: validation } = useQuery({
    queryKey: ['ml-validation-reports', 'flood_predictor'],
    queryFn: () => waterApi.getValidationReports({ model_type: 'flood_predictor', limit: 100 }),
    staleTime: 5 * 60_000,
    retry: 1,
  })

  const statusByAsset = new Map<number, string>()
  for (const r of validation?.reports ?? []) {
    if (r.horizon === 7 && !statusByAsset.has(r.asset_id)) {
      statusByAsset.set(r.asset_id, r.recommendation)
    }
  }

  const statusCounts: Record<string, number> = {}
  for (const s of Array.from(statusByAsset.values())) {
    statusCounts[s] = (statusCounts[s] ?? 0) + 1
  }
  const precedence = ['REJECTED', 'EXPERIMENTAL', 'SHADOW', 'APPROVED', 'PRODUCTION']
  const worstStatus = precedence.find((s) => statusCounts[s])
  const headerLabel = worstStatus
    ? precedence.filter((s) => statusCounts[s]).map((s) => `${s} ${statusCounts[s]}`).join(' · ')
    : 'UNVALIDATED'

  return (
    <>
      {trainMutation.isSuccess && (
        <div className="rounded-xl border border-ok/25 bg-ok-soft px-4 py-3 text-sm text-ok">
          Training complete: {trainMutation.data.models_trained} models trained.
        </div>
      )}

      {/* Model Health Summary */}
      {metadata && (
        <div className="grid gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-line-strong bg-surface-alt p-3">
            <div className="text-xs font-semibold uppercase text-ink-subtle">Model Version</div>
            <div className="mt-1 font-mono text-sm font-bold text-ink">{metadata.model_version}</div>
          </div>
          <div className="rounded-xl border border-line-strong bg-surface-alt p-3">
            <div className="text-xs font-semibold uppercase text-ink-subtle">Total Model Files</div>
            <div className="mt-1 text-sm font-bold text-ink">{modelStatus?.total_files ?? '—'}</div>
          </div>
          <div className="rounded-xl border border-line-strong bg-surface-alt p-3">
            <div className="text-xs font-semibold uppercase text-ink-subtle">Weather Features</div>
            <div className="mt-1">
              <Badge tone={metadata.weather_features ? 'emerald' : 'slate'}>
                {metadata.weather_features ? 'Enabled' : 'Disabled'}
              </Badge>
            </div>
          </div>
          <div className="rounded-xl border border-line-strong bg-surface-alt p-3">
            <div className="text-xs font-semibold uppercase text-ink-subtle">Log Transform</div>
            <div className="mt-1">
              <Badge tone={metadata.log_transform ? 'emerald' : 'slate'}>
                {metadata.log_transform ? 'Active' : 'Off'}
              </Badge>
            </div>
          </div>
        </div>
      )}

      <div className="flex items-center gap-3">
        <Badge tone={statusTone(worstStatus)}>
          <FlaskConical className="mr-1 inline h-3 w-3" />
          {headerLabel}
        </Badge>
        <button
          onClick={() => trainMutation.mutate()}
          disabled={trainMutation.isPending}
          className="flex items-center gap-1.5 rounded-lg bg-brand-soft px-3 py-1.5 text-sm font-medium text-brand border border-brand/25 hover:bg-brand-soft transition disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${trainMutation.isPending ? 'animate-spin' : ''}`} />
          {trainMutation.isPending ? 'Training...' : 'Retrain Models'}
        </button>
      </div>

      <FloodOutlookCard />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {ASSET_IDS.map((id) => (
          <PredictionCard
            key={id}
            assetId={id}
            isExpanded={expanded === id}
            onToggle={() => setExpanded(expanded === id ? null : id)}
            metadata={metadata}
            reliability={reliability?.assets?.[String(id)]}
            status={statusByAsset.get(id)}
          />
        ))}
      </div>
    </>
  )
}

function FloodOutlookCard() {
  const results = useQueries({
    queries: ASSET_IDS.map((id) => ({
      queryKey: ['ml-predictions', id],
      queryFn: () => waterApi.getMLPredictions(id, '7'),
      staleTime: 5 * 60_000,
      refetchInterval: REFRESH_INTERVAL,
    })),
  })

  const rows = ASSET_IDS.map((id, i) => {
    const pred = results[i].data?.[0]
    if (!pred) return null
    return {
      id,
      name: pred.asset_name,
      flood: pred.flood_probability,
      highflow: pred.highflow_probability,
      risk: pred.risk_level,
    }
  })
    .filter((r): r is NonNullable<typeof r> => r !== null)
    .sort((a, b) => (b.highflow ?? -1) - (a.highflow ?? -1))

  const loading = results.some((r) => r.isPending)
  const allErrored = results.length > 0 && results.every((r) => r.isError)

  if (rows.length === 0) {
    if (loading) return <Spinner label="Loading flood outlook" />
    if (allErrored) return <ErrorState title="Flood outlook unavailable" message="Predictions could not be loaded." />
    return null
  }

  return (
    <Card>
      <CardHeader
        title="Flood Outlook"
        subtitle="Chance that flow reaches the station’s highest 10% in 7 days. Not the chance of a flood."
        icon={<Waves className="h-5 w-5" />}
        accent="bg-crit-soft text-crit"
      />
      <CardBody>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs uppercase text-ink-subtle">
                <th className="pb-2 pr-4 font-semibold">Asset</th>
                <th className="pb-2 pr-4 font-semibold">High-flow chance</th>
                <th className="pb-2 pr-4 font-semibold">High-Flow Readiness</th>
                <th className="pb-2 font-semibold">Forecast Risk</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} className="border-t border-line">
                  <td className="py-2 pr-4 font-medium text-ink">{row.name}</td>
                  <td className="py-2 pr-4 font-mono text-ink-muted">
                    {row.flood != null ? `${(row.flood * 100).toFixed(0)}%` : '—'}
                  </td>
                  <td className="py-2 pr-4">
                    {row.highflow != null ? (
                      <span
                        className={`font-mono font-semibold ${
                          row.highflow >= 0.6 ? 'text-crit' : 'text-ink-muted'
                        }`}
                      >
                        {(row.highflow * 100).toFixed(0)}%
                        {row.highflow >= 0.6 && (
                          <AlertTriangle className="ml-1 inline h-3 w-3 text-crit" />
                        )}
                      </span>
                    ) : (
                      <span className="text-ink-subtle">—</span>
                    )}
                  </td>
                  <td className="py-2">
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
                        RISK_COLORS[row.risk] ?? 'bg-surface-sunken text-ink-muted'
                      }`}
                    >
                      {row.risk}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardBody>
    </Card>
  )
}

function PredictionCard({
  assetId,
  isExpanded,
  onToggle,
  metadata,
  reliability,
  status,
}: {
  assetId: number
  isExpanded: boolean
  onToggle: () => void
  metadata?: any
  reliability?: V2AssetReliability
  status?: string
}) {
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ['ml-predictions', assetId],
    queryFn: () => waterApi.getMLPredictions(assetId, '7'),
    staleTime: 5 * 60_000,
  })

  const pred = data?.[0]
  const assetMeta = metadata?.assets?.[String(assetId)]
  const targetField = pred?.target_field ?? 'level'
  const dotColor = (targetField === 'level' || (pred?.risk_score ?? 0) > 0)
    ? (RISK_DOT[pred?.risk_level] ?? 'bg-surface-sunken')
    : 'bg-ok'

  return (
    <Card>
      <button onClick={onToggle} className="w-full text-left">
        <CardHeader
          title={pred?.asset_name ?? `Asset ${assetId}`}
          subtitle={
            isPending ? 'Loading...' : isError ? 'Failed to load' : pred ? `${pred.horizon_days}-day forecast` : 'No model trained'
          }
          icon={
            pred ? (
              <div className={`h-3 w-3 rounded-full ${dotColor}`} />
            ) : (
              <Cpu className="h-5 w-5 text-ink-subtle" />
            )
          }
          accent={pred ? RISK_COLORS[pred.risk_level] ?? 'bg-surface-sunken text-ink-muted' : 'bg-surface-sunken text-ink-subtle'}
          action={reliability ? <ReliabilityBadge r={reliability} /> : undefined}
        />
      </button>

      {isExpanded && (
        <CardBody className="border-t border-line pt-4">
          {isPending ? (
            <Spinner />
          ) : isError ? (
            <ErrorState onRetry={() => refetch()} />
          ) : !pred ? (
            <EmptyState
              title="No forecast available"
              message="The model needs at least 10 official readings from the last 60 days for this asset. Check IRSA/FFD ingestion, or retrain if model files are missing."
            />
          ) : (
            <>
              <PredictionDetails pred={pred} status={status} />
              {assetMeta && <ModelHealthBar assetMeta={assetMeta} />}
            </>
          )}
        </CardBody>
      )}
    </Card>
  )
}

function PredictionDetails({ pred, status }: { pred: MLPrediction; status?: string }) {
  const effectiveStatus = status ?? pred.model_status
  const topFeatures = Object.entries(pred.feature_importance)
    .map(([k, v]) => [k, Number(v)] as const)
    .sort(([, a], [, b]) => b - a)
    .slice(0, 5)

  const targetField = pred.target_field ?? 'level'
  const predictedValue = targetField === 'inflow'
    ? pred.predicted_inflow
    : targetField === 'outflow'
    ? pred.predicted_outflow
    : targetField === 'discharge'
    ? pred.predicted_discharge
    : pred.predicted_level_ft
  const valueLabel = targetField === 'inflow'
    ? 'Predicted Inflow (cusecs)'
    : targetField === 'outflow'
    ? 'Predicted Outflow (cusecs)'
    : targetField === 'discharge'
    ? 'Predicted Discharge (cusecs)'
    : 'Predicted Level (ft)'
  const unit = targetField === 'level' ? 'ft' : 'cusecs'
  const hasRisk = targetField === 'level' || pred.risk_score > 0

  return (
    <div className="space-y-3 text-xs">
      <div className="grid grid-cols-2 gap-3">
        <div>
          <div className="text-ink-subtle">{valueLabel}</div>
          <div className="text-lg font-bold text-ink">
            {predictedValue != null ? predictedValue.toLocaleString() : '—'}
          </div>
        </div>
        <div>
          <div className="text-ink-subtle">Prediction Interval</div>
          <div className="font-medium text-ink-muted">
            {pred.lower_bound != null ? pred.lower_bound.toLocaleString() : '—'}
            {' — '}
            {pred.upper_bound != null ? pred.upper_bound.toLocaleString() : '—'}
          </div>
        </div>
        <div>
          <div className="text-ink-subtle">High-flow chance ({pred.horizon_days}d)</div>
          <div className="text-lg font-bold text-ink">
            {pred.flood_probability != null ? `${(pred.flood_probability * 100).toFixed(0)}%` : '—'}
          </div>
        </div>
        <div>
          <div className="text-ink-subtle">High-Flow Readiness ({pred.horizon_days}d)</div>
          <div
            className={`text-lg font-bold ${
              pred.highflow_probability != null && pred.highflow_probability >= 0.6
                ? 'text-crit'
                : 'text-ink'
            }`}
          >
            {pred.highflow_probability != null
              ? `${(pred.highflow_probability * 100).toFixed(0)}%`
              : '—'}
          </div>
        </div>
        {hasRisk ? (
          <>
            <div>
              <div className="text-ink-subtle">Risk Score</div>
              <div className="flex items-center gap-2">
                <span className="font-bold text-ink">{pred.risk_score}/100</span>
                <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${RISK_COLORS[pred.risk_level] ?? ''}`}>
                  {pred.risk_level}
                </span>
              </div>
            </div>
            <div>
              <div className="text-ink-subtle">Status</div>
              <Badge tone={statusTone(effectiveStatus)}>
                <FlaskConical className="mr-1 inline h-3 w-3" />
                {effectiveStatus}
              </Badge>
            </div>
          </>
        ) : (
          <>
            <div>
              <div className="text-ink-subtle">Model Type</div>
              <div className="font-medium text-ink-muted capitalize">{targetField} Prediction</div>
            </div>
            <div>
              <div className="text-ink-subtle">Status</div>
              <Badge tone={statusTone(effectiveStatus)}>
                <FlaskConical className="mr-1 inline h-3 w-3" />
                {effectiveStatus}
              </Badge>
            </div>
          </>
        )}
      </div>

      <div className="flex gap-2">
        {pred.exceeds_warning && (
          <Badge tone="amber">
            <AlertTriangle className="mr-1 inline h-3 w-3" />
            Exceeds Warning
          </Badge>
        )}
        {pred.exceeds_danger && (
          <Badge tone="red">
            <AlertTriangle className="mr-1 inline h-3 w-3" />
            Exceeds Danger
          </Badge>
        )}
        {targetField !== 'level' && (
          <Badge tone="emerald">
            <Activity className="mr-1 inline h-3 w-3" />
            {targetField === 'inflow'
              ? 'Inflow Forecast'
              : targetField === 'outflow'
              ? 'Outflow Forecast'
              : 'Discharge Forecast'}
          </Badge>
        )}
      </div>

      {/* Weather Context Indicator */}
      <div className="rounded-lg border border-brand/25 bg-brand-soft p-2">
        <div className="flex items-center gap-1.5 text-xs font-semibold uppercase text-brand">
          <TrendingUp className="h-3 w-3" />
          Weather Context
        </div>
        <div className="mt-1 grid grid-cols-3 gap-2 text-xs">
          <div>
            <div className="text-ink-subtle">7-Day Precip</div>
            <div className="font-mono text-ink-muted">{pred.feature_importance?.forecast_precip_7d ? 'Included' : 'N/A'}</div>
          </div>
          <div>
            <div className="text-ink-subtle">Max Temp</div>
            <div className="font-mono text-ink-muted">{pred.feature_importance?.forecast_temp_max ? 'Included' : 'N/A'}</div>
          </div>
          <div>
            <div className="text-ink-subtle">Humidity</div>
            <div className="font-mono text-ink-muted">{pred.feature_importance?.forecast_humidity_mean ? 'Included' : 'N/A'}</div>
          </div>
        </div>
      </div>

      {topFeatures.length > 0 && (
        <div>
          <div className="mb-1 text-ink-subtle">Top Features</div>
          <div className="space-y-1">
            {topFeatures.map(([name, importance]) => (
              <div key={name} className="flex items-center gap-2">
                <div className="h-1.5 rounded-full bg-brand-soft" style={{ width: `${importance * 100}%`, minWidth: 4 }} />
                <span className="text-ink-muted">{name}</span>
                <span className="ml-auto text-ink-subtle">{(importance * 100).toFixed(1)}%</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="text-ink-subtle">
        Model: {pred.model_version} | {effectiveStatus} | {pred.prediction_date}
      </div>
    </div>
  )
}

function ModelHealthBar({ assetMeta }: { assetMeta: any }) {
  const models = assetMeta.models || {}
  const entries = Object.entries(models).filter(([, v]: [string, any]) => v.r2 != null || v.mae != null)

  if (entries.length === 0) return null

  return (
    <div className="mt-3 border-t border-line pt-3">
      <div className="mb-2 text-xs font-semibold uppercase text-ink-subtle">Trained Models</div>
      <div className="space-y-1">
        {entries.map(([key, m]: [string, any]) => (
          <div key={key} className="flex items-center justify-between rounded bg-surface-alt px-2 py-1 text-xs">
            <span className="text-ink-muted">{m.model_type} ({m.horizon}d)</span>
            <div className="flex items-center gap-2">
              <span className="text-ink-subtle">R²={m.r2?.toFixed(3) ?? '—'}</span>
              <span className="text-ink-subtle">MAE={m.mae?.toFixed(2) ?? '—'}</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

// ─── WAI Predictions Tab ────────────────────────────────────────────────────

function WAIPredictionsTab() {
  const [predictions, setPredictions] = useState<WAIPrediction[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    waterApi.getPredictions().then(data => setPredictions(data as WAIPrediction[])).finally(() => setLoading(false))
  }, [])

  if (loading) return <Spinner label="Loading WAI predictions" />
  if (predictions.length === 0) return <EmptyState title="No WAI predictions" message="Run the prediction pipeline to generate forecasts." />

  const startOfToday = new Date()
  startOfToday.setHours(0, 0, 0, 0)
  const openPreds = predictions.filter(p => new Date(p.target_week_start_date) >= startOfToday)
  const historicalPreds = predictions.filter(p => new Date(p.target_week_start_date) < startOfToday)

  return (
    <div className="space-y-4">
      {openPreds.length > 0 && (
        <div>
          <h3 className="mb-3 text-sm font-semibold text-ink-muted">XGBoost Next-Month Forecasts</h3>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {openPreds.map(pred => (
              <WAIPredictionCard key={pred.id} pred={pred} />
            ))}
          </div>
        </div>
      )}

      {historicalPreds.length > 0 && (
        <div>
          <h3 className="mb-3 text-sm font-semibold text-ink-muted">Historical Predictions</h3>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {historicalPreds.slice(0, 14).map(pred => (
              <WAIPredictionCard key={pred.id} pred={pred} />
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function WAIPredictionCard({ pred }: { pred: WAIPrediction }) {
  const tone = SEVERITY_TONE[pred.predicted_severity] || 'slate'
  return (
    <Card>
      <div className="p-4">
        <div className="flex items-start justify-between mb-2">
          <span className="font-bold text-ink">Region {pred.region_id}</span>
          <Badge tone={tone}>{pred.predicted_severity}</Badge>
        </div>
        <div className="space-y-1 text-xs">
          <div className="flex justify-between">
            <span className="text-ink-subtle">WAI Score</span>
            <span className="font-mono font-bold text-ink">{pred.predicted_wai_score?.toFixed(1) ?? '—'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-subtle">Confidence</span>
            <span className="font-mono text-ink-muted">
              {pred.confidence != null ? `${(pred.confidence * 100).toFixed(0)}%` : '—'}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-subtle">80% Range</span>
            <span className="font-mono text-ink-muted">
              {pred.lower_bound != null && pred.upper_bound != null
                ? `${pred.lower_bound.toFixed(1)} — ${pred.upper_bound.toFixed(1)}`
                : '—'}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-subtle">Target</span>
            <span className="text-ink-muted">{pred.target_week_start_date}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-subtle">Model</span>
            <span className="text-ink-muted">{pred.model_version}</span>
          </div>
        </div>
      </div>
    </Card>
  )
}
