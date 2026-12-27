// packages/dashboard/src/app/water/indicators/page.tsx
// AquaVision Indicators - WAI (actual vs predicted), monitored regions, observed flows.
'use client'

import { useMemo, useState } from 'react'
import {
  Activity, TrendingUp, TrendingDown, RefreshCw, LineChart as LineIcon, Table2,
  ShieldCheck, ShieldAlert, ShieldQuestion, CheckCircle2, AlertTriangle, XCircle,
  Database, Clock, Target, ArrowLeftRight,
} from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Button } from '@/components/ui/button'
import { Badge, type BadgeTone } from '@/components/ui/badge'
import { useQuery } from '@tanstack/react-query'
import {
  ResponsiveContainer, AreaChart, Area, XAxis, YAxis,
  Tooltip as RTooltip, CartesianGrid, Legend,
  LineChart, Line,
} from 'recharts'
import { waterApi } from '@/features/water/api'
import { useSurfaceWater, useWaiThresholds } from '@/features/water/hooks'
import type {
  AssetWeeklySummary, WaterIndicator, WaterPrediction, Region,
  WaiCheckStatus, WaiCrossCheckStatus, WaiTodayResponse, WaiThresholdsResponse,
  WaiValidationResponse, WaiVerdict,
} from '@/features/water/types'
import { fmtDate, fmtNumber, fmtPct } from '@/lib/format'
import { REFRESH_INTERVAL } from '@/lib/config'

const REFRESH_MS = REFRESH_INTERVAL

const PROVINCE_COLORS: Record<string, string> = {
  KPK: '#38bdf8',
  AJK: '#a78bfa',
  Punjab: '#34d399',
  Sindh: '#fbbf24',
  Balochistan: '#fb7185',
  GB: '#f472b6',
  'Gilgit-Baltistan': '#f472b6',
  ISB: '#60a5fa',
  ICT: '#60a5fa',
  Islamabad: '#60a5fa',
}

const SEVERITY_COLOR: Record<string, string> = {
  Critical: 'text-crit bg-crit-soft border-crit/25',
  Severe: 'text-warn bg-warn-soft border-warn/25',
  Stressed: 'text-brand bg-brand-soft border-brand/25',
  Moderate: 'text-ok bg-ok-soft border-ok/25',
  Normal: 'text-ok bg-ok-soft border-ok/25',
}

const SEVERITY_RANK: Record<string, number> = { Critical: 0, Severe: 1, Stressed: 2, Moderate: 3, Normal: 4 }

const ACTUAL_COLOR = '#1d7a5f'
const PREDICTED_COLOR = '#d99a2b'

function severityFromWai(
  wai: number | null,
  thresholds: WaiThresholdsResponse | undefined,
): string | null {
  if (wai == null || !thresholds) return null
  if (wai < thresholds.wai_critical_min) return 'Critical'
  if (wai < thresholds.wai_severe_min) return 'Severe'
  if (wai < thresholds.wai_stressed_min) return 'Stressed'
  if (wai < thresholds.wai_moderate_min) return 'Moderate'
  return 'Normal'
}

const weekEnd = (start: string): string => {
  const d = new Date(start + 'T00:00:00Z')
  d.setUTCDate(d.getUTCDate() + 6)
  return d.toISOString().slice(0, 10)
}

function SeverityChip({ severity }: { severity?: string | null }) {
  if (!severity) return <span className="text-ink-subtle">—</span>
  return (
    <span className={`inline-block px-2.5 py-0.5 rounded-full text-xs font-semibold border ${SEVERITY_COLOR[severity] || 'text-ink-muted bg-surface-sunken border-line-strong'}`}>
      {severity}
    </span>
  )
}

interface RegionAggregate {
  province: string
  weeks: Record<string, {
    observations: number
    totalInflow: number
    totalOutflow: number
    totalDischarge: number
    avgLevel: number | null
    levelCount: number
    assetCount: number
    sources: Set<string>
    origins: Set<string>
  }>
  totalObs: number
  assetCount: number
  assets: string[]
  lastObs: string
}

function aggregateByRegion(summaries: AssetWeeklySummary[]): RegionAggregate[] {
  const byProvince = new Map<string, RegionAggregate>()

  for (const asset of summaries) {
    const prov = asset.province || 'Unknown'
    if (!byProvince.has(prov)) {
      byProvince.set(prov, { province: prov, weeks: {}, totalObs: 0, assetCount: 0, assets: [], lastObs: '' })
    }
    const reg = byProvince.get(prov)!
    reg.totalObs += asset.total_observations
    reg.assetCount += 1
    reg.assets.push(asset.asset_name)
    if (asset.last_observed_at && asset.last_observed_at > reg.lastObs) reg.lastObs = asset.last_observed_at

    for (const w of asset.weeks) {
      if (!reg.weeks[w.week_start]) {
        reg.weeks[w.week_start] = {
          observations: 0, totalInflow: 0, totalOutflow: 0, totalDischarge: 0,
          avgLevel: null, levelCount: 0, assetCount: 0, sources: new Set(), origins: new Set(),
        }
      }
      const wk = reg.weeks[w.week_start]
      wk.observations += w.observations
      wk.totalInflow += (w.avg_inflow || 0) * w.observations
      wk.totalOutflow += (w.avg_outflow || 0) * w.observations
      wk.totalDischarge += (w.avg_discharge || 0) * w.observations
      if (w.avg_level_ft) { wk.avgLevel = (wk.avgLevel || 0) + w.avg_level_ft; wk.levelCount += 1 }
      wk.assetCount += 1
      for (const s of w.data_sources) wk.sources.add(s)
      for (const o of w.data_origins || []) wk.origins.add(o)
    }
  }

  return Array.from(byProvince.values()).sort((a, b) => b.totalObs - a.totalObs)
}

function RegionChart({ region }: { region: RegionAggregate }) {
  const data = Object.entries(region.weeks)
    .sort(([a], [b]) => a.localeCompare(b))
    .slice(-16)
    .map(([wk, w]) => ({
      week: wk,
      inflow: w.observations > 0 ? Math.round(w.totalInflow / w.observations) : 0,
      outflow: w.observations > 0 ? Math.round(w.totalOutflow / w.observations) : 0,
      discharge: w.observations > 0 ? Math.round(w.totalDischarge / w.observations) : 0,
    }))

  return (
    <div className="h-48">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 5, right: 5, left: 0, bottom: 0 }}>
          <defs>
            <linearGradient id={`inflow-${region.province}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#38bdf8" stopOpacity={0.3} />
              <stop offset="95%" stopColor="#38bdf8" stopOpacity={0} />
            </linearGradient>
            <linearGradient id={`outflow-${region.province}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#34d399" stopOpacity={0.3} />
              <stop offset="95%" stopColor="#34d399" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--chart-grid))" />
          <XAxis dataKey="week" tick={{ fontSize: 12, fill: 'rgb(var(--chart-axis))' }} />
          <YAxis tick={{ fontSize: 12, fill: 'rgb(var(--chart-axis))' }} />
          <RTooltip
            contentStyle={{ background: 'rgb(var(--chart-tooltip-bg))', border: '1px solid rgb(var(--chart-tooltip-border))', borderRadius: 8, fontSize: 12 }}
            labelStyle={{ color: 'rgb(var(--chart-axis))' }}
            labelFormatter={(label: string) => `week ${label} → ${weekEnd(label)}`}
            formatter={(v: any) => fmtNumber(v)}
          />
          <Legend wrapperStyle={{ fontSize: 12 }} />
          <Area type="monotone" dataKey="inflow" stroke="#38bdf8" strokeWidth={1.5} fill={`url(#inflow-${region.province})`} name="Avg Inflow" />
          <Area type="monotone" dataKey="outflow" stroke="#34d399" strokeWidth={1.5} fill={`url(#outflow-${region.province})`} name="Avg Outflow" />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

function TrendArrow({ current, previous }: { current: number; previous: number }) {
  if (!previous) return null
  const pct = ((current - previous) / previous) * 100
  return (
    <span className={`inline-flex items-center gap-0.5 text-xs font-medium ${pct > 0 ? 'text-warn' : 'text-brand'}`}>
      {pct > 0 ? <TrendingUp className="w-3 h-3" /> : <TrendingDown className="w-3 h-3" />}
      {pct > 0 ? '+' : ''}{pct.toFixed(1)}%
    </span>
  )
}

function SourceBadge({ source }: { source: string }) {
  const colors: Record<string, string> = {
    IRSA: 'bg-brand-soft text-brand border-brand/25',
    KAGGLE: 'bg-brand-soft text-brand border-brand/25',
    'FFD/PMD': 'bg-warn-soft text-warn border-warn/25',
  }
  return (
    <span className={`px-1.5 py-0.5 rounded text-xs font-medium border ${colors[source] || 'bg-surface-sunken text-ink-muted border-line-strong'}`}>
      {source}
    </span>
  )
}

// Provenance from data_origin — makes simulator rows instantly visible.
const ORIGIN_COLOR: Record<string, string> = {
  REAL: 'bg-ok-soft text-ok border-ok/25',
  REANALYSIS: 'bg-brand-soft text-brand border-brand/25',
  SYNTHETIC: 'bg-warn-soft text-warn border-warn/25',
  OFFICIAL_REPLAY: 'bg-surface-sunken text-ink-muted border-line-strong',
}

function OriginBadge({ origin }: { origin: string }) {
  return (
    <span className={`px-1.5 py-0.5 rounded text-xs font-semibold border ${ORIGIN_COLOR[origin] || 'bg-surface-sunken text-ink-muted border-line-strong'}`}>
      {origin}
    </span>
  )
}

// ─── WAI: national headline ────────────────────────────────────────────────

const MONTH_NAMES = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
]

function monthLabel(week: string): string {
  const [y, m] = week.split('-').map(Number)
  return m >= 1 && m <= 12 ? `${MONTH_NAMES[m - 1]} ${y}` : week
}

function NationalWaiCard({
  rows, week, thresholds,
}: {
  rows: WaterIndicator[]
  week: string
  thresholds?: WaiThresholdsResponse
}) {
  const scored = rows.filter(r => r.wai_score != null)
  const avg = scored.length ? scored.reduce((s, r) => s + Number(r.wai_score), 0) / scored.length : null
  const sevCounts = new Map<string, number>()
  for (const r of rows) {
    if (r.severity) sevCounts.set(r.severity, (sevCounts.get(r.severity) || 0) + 1)
  }
  const severities = Array.from(sevCounts.entries()).sort(
    (a, b) => (SEVERITY_RANK[a[0]] ?? 9) - (SEVERITY_RANK[b[0]] ?? 9),
  )
  const national = severityFromWai(avg, thresholds)
  // WAI is a monthly index; until the month closes (complete period, VALID
  // quality) the published score is provisional and labelled as such.
  const provisional = rows.some(
    r => r.is_complete_period === false
      || (r.quality_status || r.data_quality || '').toUpperCase() === 'PARTIAL',
  )
  const worst = [...scored].sort((a, b) => Number(a.wai_score) - Number(b.wai_score)).slice(0, 3)

  return (
    <div className="rounded-xl border border-line bg-surface p-5">
      <div className="flex flex-wrap items-start gap-x-8 gap-y-4">
        <div>
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-ink-subtle">
            <Activity className="h-4 w-4 text-brand" />
            National WAI — {monthLabel(week)}
          </div>
          <div className="mt-1 flex items-baseline gap-2">
            <span className="text-5xl font-bold leading-none text-ink">
              {avg != null ? avg.toFixed(1) : '—'}
            </span>
            <span className="text-base text-ink-subtle">/ 100</span>
            <SeverityChip severity={national} />
          </div>
          <p className="mt-2 text-sm text-ink-muted">
            {provisional
              ? 'Provisional — month incomplete; final score after month close and the next GEE fetch.'
              : 'Complete period.'}
            {' '}Week of {week} · {rows.length} regions.
          </p>
        </div>
        <div className="min-w-48">
          <div className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">Severity spread</div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {severities.map(([sev, n]) => (
              <span key={sev} className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border ${SEVERITY_COLOR[sev] || 'text-ink-muted border-line-strong'}`}>
                {n} {sev}
              </span>
            ))}
            {!severities.length && <span className="text-sm text-ink-subtle">—</span>}
          </div>
          {worst.length > 0 && (
            <p className="mt-2 text-sm text-ink-muted">
              Lowest: {worst.map(r => Number(r.wai_score).toFixed(0)).join(' · ')} / 100
            </p>
          )}
        </div>
      </div>
    </div>
  )
}

// Observed satellite inputs behind the WAI, averaged over the regions that
// actually reported them this period. Missing inputs say so (source lag) —
// they are never filled in.
function ObservedInputsRow({ rows }: { rows: WaterIndicator[] }) {
  const avgOf = (pick: (r: WaterIndicator) => number | null | undefined) => {
    const vals = rows.map(pick).filter((v): v is number => v != null)
    return vals.length
      ? { avg: vals.reduce((a, b) => a + Number(b), 0) / vals.length, n: vals.length }
      : null
  }
  // National total against the prior week. A mean of regional percentages is
  // dominated by regions with almost no water (it read +320 %).
  const surface = useSurfaceWater().data
  const rain = avgOf(r => r.rainfall_mm_30day)
  const et = avgOf(r => r.et_mm_8day)

  const items = [
    {
      label: 'Surface water change',
      value: surface?.surface_water_change_pct != null ? fmtPct(surface.surface_water_change_pct) : null,
      detail: surface?.surface_water_change_pct != null
        ? `national total vs prior week · week of ${fmtDate(surface.latest_week)}`
        : 'not reported this period',
    },
    {
      label: 'Rainfall, last 30 days',
      value: rain ? `${rain.avg.toFixed(1)} mm` : null,
      detail: rain ? `avg of ${rain.n} of ${rows.length} regions · CHIRPS` : 'source lag — not finalized',
    },
    {
      label: 'Evapotranspiration, 8 days',
      value: et ? `${et.avg.toFixed(1)} mm` : null,
      detail: et ? `avg of ${et.n} of ${rows.length} regions · ERA5` : 'source lag — not finalized',
    },
  ]

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
      {items.map(item => (
        <div key={item.label} className="rounded-xl border border-line bg-surface p-4">
          <div className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">{item.label}</div>
          <div className="mt-1 text-3xl font-bold text-ink">
            {item.value ?? <span className="text-lg font-semibold text-warn">Awaiting data</span>}
          </div>
          <div className="mt-1 text-sm text-ink-muted">{item.detail}</div>
        </div>
      ))}
    </div>
  )
}

// ─── WAI: predicted vs actual ──────────────────────────────────────────────

interface ChartPoint {
  week: string
  actual: number | null
  predicted: number | null
}

interface DetailRow {
  week: string
  predicted: number | null
  predictedSeverity: string | null
  actual: number | null
  actualSeverity: string | null
  error: number | null
  confidence: number | null
  n: number
}

interface PvaData {
  chartData: ChartPoint[]
  detail: DetailRow[]
  modelVersions: string
  regionOptions: Array<[number, string]>
}

// Predicted-vs-actual computation, shared by the overview chart and the
// validation-tab detail table so both always show the same numbers.
function buildPredictedVsActual(
  predictions: WaterPrediction[],
  indicators: WaterIndicator[],
  thresholds: WaiThresholdsResponse | undefined,
  selected: string,
): PvaData {
  const targetWeeks = Array.from(new Set(predictions.map(p => p.target_week_start_date))).sort()
  const rows = selected === 'national'
    ? predictions
    : predictions.filter(p => String(p.region_id) === selected)

  // Actual WAI by (region, week); national line = average across regions.
  const scoped = selected === 'national'
    ? indicators
    : indicators.filter(i => String(i.region_id) === selected)
  const byWeek = new Map<string, number[]>()
  for (const i of scoped) {
    if (i.wai_score == null) continue
    const list = byWeek.get(i.week_start_date) || []
    list.push(Number(i.wai_score))
    byWeek.set(i.week_start_date, list)
  }
  const actualByWeek = new Map<string, number>()
  byWeek.forEach((vals, wk) => actualByWeek.set(wk, vals.reduce((a, b) => a + b, 0) / vals.length))

  const weeks = new Set<string>(targetWeeks)
  actualByWeek.forEach((_v, wk) => weeks.add(wk))
  const predByWeek = new Map<string, number[]>()
  for (const p of rows) {
    if (p.predicted_wai_score == null) continue
    const list = predByWeek.get(p.target_week_start_date) || []
    list.push(Number(p.predicted_wai_score))
    predByWeek.set(p.target_week_start_date, list)
  }
  const chartData: ChartPoint[] = Array.from(weeks).sort().map(wk => {
    const act = actualByWeek.get(wk)
    const pred = predByWeek.get(wk)
    return {
      week: wk.slice(0, 7),
      actual: act != null ? Math.round(act * 10) / 10 : null,
      predicted: pred && pred.length
        ? Math.round((pred.reduce((a, b) => a + b, 0) / pred.length) * 10) / 10
        : null,
    }
  })

  // Detail rows: per-target-week predicted vs actual.
  let detail: DetailRow[]
  if (selected === 'national') {
    detail = targetWeeks.map(wk => {
      const wkRows = rows.filter(p => p.target_week_start_date === wk)
      if (!wkRows.length) return null
      const predVals = wkRows.filter(p => p.predicted_wai_score != null).map(p => Number(p.predicted_wai_score))
      const actVals = wkRows.filter(p => p.actual_wai_score != null).map(p => Number(p.actual_wai_score))
      const avgPred = predVals.length ? predVals.reduce((a, b) => a + b, 0) / predVals.length : null
      const avgAct = actVals.length ? actVals.reduce((a, b) => a + b, 0) / actVals.length : null
      const confs = wkRows.filter(p => p.confidence != null).map(p => Number(p.confidence))
      return {
        week: wk,
        predicted: avgPred,
        predictedSeverity: severityFromWai(avgPred, thresholds),
        actual: avgAct,
        actualSeverity: severityFromWai(avgAct, thresholds),
        error: avgPred != null && avgAct != null ? Math.abs(avgAct - avgPred) : null,
        confidence: confs.length ? confs.reduce((a, b) => a + b, 0) / confs.length : null,
        n: wkRows.length,
      }
    }).filter(Boolean) as DetailRow[]
  } else {
    detail = rows.map(p => ({
      week: p.target_week_start_date,
      predicted: p.predicted_wai_score != null ? Number(p.predicted_wai_score) : null,
      predictedSeverity: p.predicted_severity || null,
      actual: p.actual_wai_score != null ? Number(p.actual_wai_score) : null,
      actualSeverity: p.actual_severity || null,
      error: p.absolute_error != null ? Number(p.absolute_error) : null,
      confidence: p.confidence != null ? Number(p.confidence) : null,
      n: 1,
    })).sort((a, b) => b.week.localeCompare(a.week))
  }

  return {
    chartData,
    detail,
    modelVersions: Array.from(new Set(rows.map(p => p.model_version))).join(', ') || '—',
    regionOptions: Array.from(
      new Map(predictions.map(p => [p.region_id, p.region_name || `Region ${p.region_id}`])).entries(),
    ).sort((a, b) => a[1].localeCompare(b[1])),
  }
}

function PredictedVsActualChart({
  data, selected, onSelect,
}: {
  data: PvaData
  selected: string
  onSelect: (v: string) => void
}) {
  return (
    <div className="rounded-xl border border-line bg-surface p-4">
      <div className="flex items-center gap-2 mb-1 flex-wrap">
        <LineIcon className="h-4 w-4 text-brand" />
        <h2 className="text-base font-semibold text-ink">National WAI — predicted vs actual</h2>
        <span className="text-xs text-ink-subtle">model {data.modelVersions}</span>
        <select
          value={selected}
          onChange={e => onSelect(e.target.value)}
          className="ml-auto rounded-lg border border-line bg-surface px-3 py-1.5 text-sm text-ink focus:outline-none focus:border-brand"
          aria-label="Region for predicted vs actual chart"
        >
          <option value="national">National (avg)</option>
          {data.regionOptions.map(([id, name]) => (
            <option key={id} value={String(id)}>{name}</option>
          ))}
        </select>
      </div>
      <p className="text-sm text-ink-subtle mb-3">
        Solid = observed indicator · dashed = model prediction · gaps mean no data, never zero.
        Scored detail is under Validation &amp; trust.
      </p>

      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data.chartData} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--chart-grid))" />
            <XAxis dataKey="week" tick={{ fontSize: 12, fill: 'rgb(var(--chart-axis))' }} />
            <YAxis domain={[0, 100]} tick={{ fontSize: 12, fill: 'rgb(var(--chart-axis))' }} />
            <RTooltip
              contentStyle={{ background: 'rgb(var(--chart-tooltip-bg))', border: '1px solid rgb(var(--chart-tooltip-border))', borderRadius: 8, fontSize: 12 }}
              labelStyle={{ color: 'rgb(var(--chart-axis))' }}
              formatter={(v: any, name: any) => [`${v}`, name === 'actual' ? 'Actual' : 'Predicted']}
            />
            <Legend formatter={(v) => (v === 'actual' ? 'Actual' : 'Predicted')} wrapperStyle={{ fontSize: 12 }} />
            <Line type="monotone" dataKey="actual" stroke={ACTUAL_COLOR} strokeWidth={2.5} dot={{ r: 3 }} name="actual" />
            <Line type="monotone" dataKey="predicted" stroke={PREDICTED_COLOR} strokeWidth={2} strokeDasharray="7 5" dot={{ r: 3 }} name="predicted" />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  )
}

// Scored predicted-vs-actual rows. Lives in the Validation & trust tab;
// backtest/validation numbers stay apart from the live headline.
function PredictedVsActualTable({ detail }: { detail: DetailRow[] }) {
  return (
    <div className="rounded-xl border border-line bg-surface overflow-hidden">
      <div className="px-4 py-3 border-b border-line">
        <h2 className="text-base font-semibold text-ink">Predicted vs actual WAI — scored weeks</h2>
        <p className="text-sm text-ink-subtle">
          Each target week is scored against the observed indicator once the week completes.
          Rows stay <span className="text-warn font-semibold">AWAITING ACTUAL</span> until then — no number is invented.
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line">
              <th className="px-3 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Target week</th>
              <th className="px-3 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Predicted WAI</th>
              <th className="px-3 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Predicted severity</th>
              <th className="px-3 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Actual WAI</th>
              <th className="px-3 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Actual severity</th>
              <th className="px-3 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">|Error|</th>
              <th className="px-3 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Confidence</th>
              <th className="px-3 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Status</th>
            </tr>
          </thead>
          <tbody>
            {detail.map(d => (
              <tr key={d.week} className="border-b border-line last:border-0">
                <td className="px-3 py-2 font-medium text-ink-muted">{d.week}</td>
                <td className="px-3 py-2 text-right font-medium text-warn">{d.predicted != null ? d.predicted.toFixed(1) : '—'}</td>
                <td className="px-3 py-2"><SeverityChip severity={d.predictedSeverity} /></td>
                <td className="px-3 py-2 text-right font-medium text-ink">{d.actual != null ? d.actual.toFixed(1) : '—'}</td>
                <td className="px-3 py-2"><SeverityChip severity={d.actualSeverity} /></td>
                <td className="px-3 py-2 text-right font-mono text-ink-muted">{d.error != null ? `±${d.error.toFixed(1)}` : '—'}</td>
                <td className="px-3 py-2 text-right font-mono text-ink-muted">{d.confidence != null ? `${(d.confidence * 100).toFixed(1)}%` : '—'}</td>
                <td className="px-3 py-2">
                  {d.actual != null
                    ? <span className="text-xs font-semibold text-ok">SCORED</span>
                    : <span className="text-xs font-semibold text-warn">AWAITING ACTUAL</span>}
                </td>
              </tr>
            ))}
            {!detail.length && (
              <tr><td colSpan={8} className="px-3 py-4 text-center text-ink-subtle">No predictions recorded yet.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ─── WAI: upcoming prediction ──────────────────────────────────────────────

function UpcomingCard({ predictions }: { predictions: WaterPrediction[] }) {
  const upcoming = useMemo(() => {
    const weeks = Array.from(new Set(predictions.map(p => p.target_week_start_date))).sort()
    const last = weeks[weeks.length - 1]
    if (!last) return null
    const rows = predictions.filter(p => p.target_week_start_date === last)
    const vals = rows.filter(p => p.predicted_wai_score != null).map(p => Number(p.predicted_wai_score))
    const confs = rows.filter(p => p.confidence != null).map(p => Number(p.confidence))
    const sevCounts = new Map<string, number>()
    for (const r of rows) if (r.predicted_severity) sevCounts.set(r.predicted_severity, (sevCounts.get(r.predicted_severity) || 0) + 1)
    return {
      week: last,
      model: Array.from(new Set(rows.map(r => r.model_version))).join(', '),
      n: rows.length,
      avg: vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null,
      min: vals.length ? Math.min(...vals) : null,
      max: vals.length ? Math.max(...vals) : null,
      conf: confs.length ? confs.reduce((a, b) => a + b, 0) / confs.length : null,
      severities: Array.from(sevCounts.entries()).sort((a, b) => (SEVERITY_RANK[a[0]] ?? 9) - (SEVERITY_RANK[b[0]] ?? 9)),
    }
  }, [predictions])

  if (!upcoming) return null

  return (
    <div className="rounded-xl border border-line bg-surface p-4">
      <div className="flex items-center gap-2 mb-3">
        <TrendingUp className="h-4 w-4 text-warn" />
        <h2 className="text-sm font-semibold text-ink">Next predicted week</h2>
        <span className="ml-auto text-xs font-mono text-ink-subtle">{upcoming.week} · {upcoming.model}</span>
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
        <div>
          <div className="text-ink-subtle">Avg predicted WAI</div>
          <div className="text-4xl font-bold text-ink">{upcoming.avg != null ? upcoming.avg.toFixed(1) : '—'}</div>
          {upcoming.min != null && (
            <div className="text-xs text-ink-subtle">range {upcoming.min.toFixed(1)} – {upcoming.max?.toFixed(1)}</div>
          )}
        </div>
        <div>
          <div className="text-ink-subtle mb-1">Predicted severity</div>
          <div className="flex flex-wrap gap-1">
            {upcoming.severities.map(([sev, n]) => (
              <span key={sev} className={`px-1.5 py-0.5 rounded text-xs font-semibold border ${SEVERITY_COLOR[sev] || 'text-ink-muted border-line-strong'}`}>
                {n} {sev}
              </span>
            ))}
          </div>
        </div>
        <div>
          <div className="text-ink-subtle">Model-reported confidence</div>
          <div className="font-mono text-ink">{upcoming.conf != null ? `${(upcoming.conf * 100).toFixed(1)}%` : '-'}</div>
          <div className="text-xs text-ink-subtle">not an empirical hit rate</div>
        </div>
        <div>
          <div className="text-ink-subtle">Regions covered</div>
          <div className="font-mono text-ink">{upcoming.n}</div>
        </div>
      </div>
    </div>
  )
}

// ─── WAI: trust & validation ───────────────────────────────────────────────

const CROSS_TONE: Record<WaiCrossCheckStatus, BadgeTone> = {
  VERIFIED: 'ok',
  MISMATCH: 'crit',
  NOT_COMPARABLE: 'warn',
  NO_SOURCE: 'neutral',
}

const CROSS_CHIP: Record<WaiCrossCheckStatus, string> = {
  VERIFIED: 'bg-ok-soft text-ok border-ok/25',
  MISMATCH: 'bg-crit-soft text-crit border-crit/25',
  NOT_COMPARABLE: 'bg-warn-soft text-warn border-warn/25',
  NO_SOURCE: 'bg-surface-sunken text-ink-muted border-line-strong',
}

const RELIABILITY_TONE: Record<string, BadgeTone> = {
  VALIDATED: 'ok',
  TRACKING: 'info',
  LOW_CONFIDENCE: 'warn',
  UNRELIABLE: 'crit',
  UNPROVEN: 'neutral',
}

const fmt = {
  num: (v: number | null | undefined, digits = 1) => (v == null ? '—' : v.toFixed(digits)),
  pct: (v: number | null | undefined) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`),
  signed: (v: number | null | undefined) =>
    v == null ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(2)}`,
  day: (v: string | null | undefined) => (v ? v.slice(0, 10) : '—'),
}

function CheckIcon({ status }: { status: WaiCheckStatus }) {
  if (status === 'pass') return <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-ok" />
  if (status === 'fail') return <XCircle className="h-3.5 w-3.5 shrink-0 text-crit" />
  return <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-warn" />
}

function VerdictIcon({ verdict }: { verdict: WaiVerdict }) {
  if (verdict === 'VERIFIED') return <ShieldCheck className="h-4 w-4 text-ok" />
  if (verdict === 'MISMATCH') return <ShieldAlert className="h-4 w-4 text-crit" />
  if (verdict === 'PROVISIONAL') return <ShieldAlert className="h-4 w-4 text-warn" />
  return <ShieldQuestion className="h-4 w-4 text-ink-subtle" />
}

function WaiTrustPanel() {
  const {
    data: today,
    isLoading: todayLoading,
    error: todayError,
  } = useQuery<WaiTodayResponse>({
    queryKey: ['wai-today'],
    queryFn: () => waterApi.getWaiToday(),
    refetchInterval: REFRESH_MS,
    retry: 1,
  })

  const { data: validation, isLoading: validationLoading } = useQuery<WaiValidationResponse>({
    queryKey: ['wai-validation'],
    queryFn: () => waterApi.getWaiValidation(),
    refetchInterval: REFRESH_MS,
    retry: 1,
  })

  if (todayLoading || validationLoading) {
    return (
      <div className="rounded-xl border border-line bg-surface p-4 text-xs text-ink-subtle">
        Running independent WAI checks…
      </div>
    )
  }

  if (!today) {
    return (
      <div className="rounded-xl border border-line bg-surface p-4 text-xs text-ink-subtle">
        WAI trust checks unavailable{todayError ? ' (service did not return a result)' : ''}.
      </div>
    )
  }

  const cross = today.cross_check
  const provenance = today.provenance
  const worst = validation?.regions?.[0]

  return (
    <div className="rounded-xl border border-line bg-surface p-4">
      <div className="flex items-center gap-2 flex-wrap">
        <VerdictIcon verdict={today.verdict} />
        <h2 className="text-sm font-semibold text-ink">WAI trust &amp; validation</h2>
        <Badge tone={today.verdict === 'MISMATCH' ? 'crit' : today.verdict === 'VERIFIED' ? 'ok' : today.verdict === 'PROVISIONAL' ? 'warn' : 'neutral'}>
          {today.verdict_label}
        </Badge>
        <span className="ml-auto text-xs font-mono text-ink-subtle">
          checked {today.as_of.slice(0, 19).replace('T', ' ')} UTC
        </span>
      </div>
      <p className="mt-2 text-xs leading-relaxed text-ink-muted">{today.verdict_detail}</p>

      <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
        <div className="rounded-lg border border-line bg-surface-alt p-3">
          <div className="flex items-center gap-1.5 text-xs uppercase tracking-wider text-ink-subtle">
            <Target className="h-3.5 w-3.5" /> Published score
          </div>
          <div className="mt-1 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-ink">{fmt.num(today.national_avg_wai)}</span>
            <SeverityChip severity={today.national_severity} />
          </div>
          <div className="mt-1 text-xs font-mono text-ink-subtle">
            week {today.week_start_date} · {today.regions_monitored} regions
          </div>
          <div className="mt-1 text-xs text-ink-subtle">
            {provenance.is_complete_period ? 'Complete period' : 'Partial period — rainfall/ET not finalized'}
          </div>
        </div>

        <div className="rounded-lg border border-line bg-surface-alt p-3">
          <div className="flex items-center gap-1.5 text-xs uppercase tracking-wider text-ink-subtle">
            <ArrowLeftRight className="h-3.5 w-3.5" /> Raw-source re-derivation
          </div>
          <div className="mt-1 flex items-center gap-2">
            <Badge tone={CROSS_TONE[cross.status]}>{cross.status.replace(/_/g, ' ')}</Badge>
          </div>
          <div className="mt-1 text-xs font-mono text-ink-muted">
            {cross.compared ? `${cross.matched}/${cross.compared} within ±${cross.tolerance}` : 'no comparable rows'}
            {cross.max_abs_delta != null ? ` · max Δ ${cross.max_abs_delta.toFixed(2)}` : ''}
          </div>
          <div className="mt-1 text-xs font-mono text-ink-subtle">
            raw through {cross.source_latest_month ?? '—'} · last verified {today.last_verified_week ?? '—'}
          </div>
        </div>

        <div className="rounded-lg border border-line bg-surface-alt p-3">
          <div className="flex items-center gap-1.5 text-xs uppercase tracking-wider text-ink-subtle">
            <LineIcon className="h-3.5 w-3.5" /> Forecast accuracy
          </div>
          {validation ? (
            <>
              <div className="mt-1 flex items-center gap-2">
                <span className="text-2xl font-bold text-ink">{fmt.num(validation.mae, 2)}</span>
                <span className="text-xs text-ink-subtle">MAE</span>
                <Badge tone={RELIABILITY_TONE[validation.reliability.tier] ?? 'neutral'}>
                  {validation.reliability.label}
                </Badge>
              </div>
              <div className="mt-1 text-xs font-mono text-ink-muted">
                hit@10 <span className="font-semibold text-ink">{fmt.pct(validation.hit_rate_10)}</span> · MAPE {fmt.num(validation.mape, 1)}% · bias {fmt.signed(validation.bias)}
              </div>
              <div className="mt-1 text-xs font-mono text-ink-subtle">
                model-reported conf {fmt.pct(validation.mean_confidence)} · calibration gap {fmt.pct(validation.calibration_gap)}
              </div>
              {validation.severity_n > 0 && (
                <div className="mt-1 text-xs font-mono text-ink-subtle">
                  severity exact {fmt.pct(validation.severity_accuracy)} · within-one {fmt.pct(validation.severity_within_one)} · {validation.severity_n} scored
                </div>
              )}
              <div className="mt-1 text-xs font-mono text-ink-subtle">
                {validation.n_scored} scored · {validation.n_pending} pending · latest {validation.latest_scored_week ?? '—'}
                {validation.band_coverage_80 != null
                  ? ` · interval ${fmt.pct(validation.band_coverage_80)}`
                  : ' · live interval coverage unavailable'}
              </div>
            </>
          ) : (
            <div className="mt-2 text-xs text-ink-subtle">No validation data available.</div>
          )}
        </div>

        <div className="rounded-lg border border-line bg-surface-alt p-3">
          <div className="flex items-center gap-1.5 text-xs uppercase tracking-wider text-ink-subtle">
            <Database className="h-3.5 w-3.5" /> Provenance
          </div>
          <div className="mt-1 space-y-0.5 text-xs font-mono text-ink-muted">
            <div>source {provenance.data_source_version ?? '—'}</div>
            <div>model {provenance.wai_model_version ?? '—'}</div>
            <div>provider {provenance.data_provider ?? '—'}</div>
            <div>observed {fmt.day(provenance.source_observed_at)}</div>
            <div>
              snapshot {provenance.source_snapshot_sha256 ? `${provenance.source_snapshot_sha256.slice(0, 12)}…` : '—'}
            </div>
          </div>
          {provenance.source_snapshot_matches === false && (
            <div className="mt-1 text-xs font-semibold text-crit">
              Source snapshot hash mismatch
            </div>
          )}
          {provenance.source_snapshot_matches == null && (
            <div className="mt-1 text-xs font-semibold text-warn">
              No recorded source snapshot hash
            </div>
          )}
          {provenance.source_observed_in_future && (
            <div className="mt-1 text-xs font-semibold text-warn">
              Observed-at is after today (month-end placeholder)
            </div>
          )}
          {provenance.missing_components.length > 0 && (
            <div className="mt-1 text-xs text-ink-subtle">
              Missing: {provenance.missing_components.join(', ')}
            </div>
          )}
        </div>
      </div>

      <div className="mt-4 grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div>
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-ink-muted">
            <ShieldCheck className="h-3.5 w-3.5 text-brand" /> Independent checks
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-2">
            {today.checks.map(check => (
              <div key={check.key} className="flex gap-2">
                <CheckIcon status={check.status} />
                <div className="min-w-0">
                  <div className="text-xs font-medium text-ink-muted">{check.label}</div>
                  <div className="text-xs leading-snug text-ink-subtle">{check.detail}</div>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div>
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-ink-muted">
            <Clock className="h-3.5 w-3.5 text-brand" /> Scored forecast weeks
          </div>
          <div className="overflow-x-auto rounded-lg border border-line">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-line bg-surface-alt">
                  <th className="px-2 py-1.5 text-left font-medium uppercase tracking-wider text-ink-subtle">Week</th>
                  <th className="px-2 py-1.5 text-left font-medium uppercase tracking-wider text-ink-subtle">Model</th>
                  <th className="px-2 py-1.5 text-left font-medium uppercase tracking-wider text-ink-subtle">Status</th>
                  <th className="px-2 py-1.5 text-right font-medium uppercase tracking-wider text-ink-subtle">n</th>
                  <th className="px-2 py-1.5 text-right font-medium uppercase tracking-wider text-ink-subtle">MAE</th>
                  <th className="px-2 py-1.5 text-right font-medium uppercase tracking-wider text-ink-subtle">Bias</th>
                </tr>
              </thead>
              <tbody>
                {(validation?.weeks ?? []).map(week => (
                  <tr key={`${week.target_week_start_date}-${week.model_version}`} className="border-b border-line last:border-0">
                    <td className="px-2 py-1.5 font-mono text-ink-muted">{week.target_week_start_date}</td>
                    <td className="px-2 py-1.5 font-mono text-ink-subtle">{week.model_version}</td>
                    <td className="px-2 py-1.5">
                      <span className={`font-semibold ${week.status === 'SCORED' ? 'text-ok' : 'text-warn'}`}>
                        {week.status}
                      </span>
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-ink-muted">
                      {week.n_scored}/{week.n}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-ink-muted">{fmt.num(week.mae, 2)}</td>
                    <td className="px-2 py-1.5 text-right font-mono text-ink-muted">{fmt.signed(week.bias)}</td>
                  </tr>
                ))}
                {!(validation?.weeks ?? []).length && (
                  <tr><td colSpan={6} className="px-2 py-3 text-center text-ink-subtle">No prediction weeks recorded.</td></tr>
                )}
              </tbody>
            </table>
          </div>
          {worst && (
            <div className="mt-1.5 text-xs text-ink-subtle">
              Worst recent miss: <span className="text-ink-muted">{worst.region_name ?? `Region ${worst.region_id}`}</span>{' '}
              {worst.target_week_start_date} · predicted {fmt.num(worst.predicted)} vs actual {fmt.num(worst.actual)} · |Δ| {fmt.num(worst.abs_error)}
            </div>
          )}
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        <span className="text-xs uppercase tracking-wider text-ink-subtle">Recent re-derivations</span>
        {today.recent_checks.slice(0, 8).map(check => (
          <span
            key={check.week_start_date}
            className={`rounded border px-1.5 py-0.5 text-xs font-semibold ${CROSS_CHIP[check.status]}`}
            title={`${check.matched}/${check.compared} regions matched`}
          >
            {check.week_start_date} · {check.status.replace(/_/g, ' ')}
            {check.max_abs_delta != null ? ` · Δ${check.max_abs_delta.toFixed(2)}` : ''}
          </span>
        ))}
      </div>

      <p className="mt-3 text-xs leading-relaxed text-ink-subtle">
        Checks are recomputed from the published indicator row, the raw region_features table, and the documented
        WAI weights; they are not copied from the model. Forecast accuracy only counts complete, VALID observed weeks,
        so pending targets stay pending rather than being scored against provisional data.
      </p>
    </div>
  )
}

// ─── All monitored regions (latest week) ───────────────────────────────────

function RegionsTableCard({ rows, week, regions }: { rows: WaterIndicator[]; week: string; regions: Region[] }) {
  const [sevFilter, setSevFilter] = useState<string>('ALL')
  const [showAll, setShowAll] = useState(false)

  const nameOf = useMemo(() => {
    const m = new Map<number, string>()
    for (const r of regions) m.set(r.id, r.name)
    return m
  }, [regions])

  const presentSeverities = useMemo(
    () => Array.from(new Set(rows.map(r => r.severity).filter(Boolean) as string[]))
      .sort((a, b) => (SEVERITY_RANK[a] ?? 9) - (SEVERITY_RANK[b] ?? 9)),
    [rows],
  )

  // Lowest WAI first — the regions needing water most lead the table.
  const sorted = useMemo(() => {
    const list = sevFilter === 'ALL' ? rows : rows.filter(r => r.severity === sevFilter)
    return [...list].sort(
      (a, b) => Number(a.wai_score ?? 999) - Number(b.wai_score ?? 999),
    )
  }, [rows, sevFilter])

  const expanded = showAll || sevFilter !== 'ALL'
  const visible = expanded ? sorted : sorted.slice(0, 5)

  return (
    <div className="rounded-xl border border-line bg-surface overflow-hidden">
      <div className="px-4 py-3 border-b border-line flex items-center gap-2 flex-wrap">
        <Table2 className="h-4 w-4 text-brand" />
        <h2 className="text-base font-semibold text-ink">Regions needing water most</h2>
        <span className="text-sm text-ink-subtle">lowest WAI first · week {week} · {rows.length} regions</span>
        <div className="ml-auto flex gap-1.5 flex-wrap">
          {['ALL', ...presentSeverities].map(s => (
            <button
              key={s}
              onClick={() => setSevFilter(s)}
              className={`px-2 py-1 rounded text-xs font-semibold border transition-colors ${
                sevFilter === s
                  ? 'bg-brand-soft text-brand border-brand/25'
                  : 'text-ink-subtle hover:text-ink-muted border-line'
              }`}
            >
              {s}
            </button>
          ))}
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line">
              <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Region</th>
              <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">WAI</th>
              <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Severity</th>
              <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Rain 30d</th>
              <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">ET 8d</th>
              <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Surface water Δ</th>
              <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Data status</th>
            </tr>
          </thead>
          <tbody>
            {visible.map(r => (
              <tr key={r.region_id} className="border-b border-line last:border-0 hover:bg-surface-alt transition-colors">
                <td className="px-4 py-2 font-medium text-ink">{nameOf.get(r.region_id) || `Region ${r.region_id}`}</td>
                <td className="px-4 py-2 text-right font-semibold text-ink">{r.wai_score != null ? Number(r.wai_score).toFixed(1) : '—'}</td>
                <td className="px-4 py-2"><SeverityChip severity={r.severity} /></td>
                <td className="px-4 py-2 text-right font-mono text-ink-muted">
                  {r.rainfall_mm_30day != null ? `${Number(r.rainfall_mm_30day).toFixed(0)} mm` : <span className="text-warn">source lag</span>}
                  {r.rainfall_anomaly != null && (
                    <span className={`ml-1 text-xs ${Number(r.rainfall_anomaly) < 0 ? 'text-crit' : 'text-ok'}`}>
                      {Number(r.rainfall_anomaly) > 0 ? '+' : ''}{Number(r.rainfall_anomaly).toFixed(0)}%
                    </span>
                  )}
                </td>
                <td className="px-4 py-2 text-right font-mono text-ink-muted">
                  {r.et_mm_8day != null ? `${Number(r.et_mm_8day).toFixed(0)} mm` : <span className="text-warn">source lag</span>}
                </td>
                <td className={`px-4 py-2 text-right font-mono ${r.surface_water_change_pct == null ? 'text-ink-subtle' : Number(r.surface_water_change_pct) >= 0 ? 'text-ok' : 'text-warn'}`}>
                  {r.surface_water_change_pct != null
                    ? `${Number(r.surface_water_change_pct) > 0 ? '+' : ''}${Number(r.surface_water_change_pct).toFixed(1)}%`
                    : '—'}
                </td>
                <td className="px-4 py-2 text-xs font-mono text-ink-subtle">
                  {r.data_status || '—'}
                  {r.data_quality ? ` · ${r.data_quality}` : ''}
                </td>
              </tr>
            ))}
            {!visible.length && (
              <tr><td colSpan={7} className="px-4 py-4 text-center text-ink-subtle">No indicator rows.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {sevFilter === 'ALL' && sorted.length > 5 && (
        <button
          onClick={() => setShowAll(v => !v)}
          className="block w-full px-4 py-3 text-left text-sm font-semibold text-brand hover:bg-surface-alt transition-colors"
        >
          {showAll ? 'Show top 5 only' : `View all ${sorted.length} regions`}
        </button>
      )}
    </div>
  )
}

// ─── Page ──────────────────────────────────────────────────────────────────

export default function IndicatorsPage() {
  const [tab, setTab] = useState<'overview' | 'flows' | 'validation'>('overview')
  const [pvaSelected, setPvaSelected] = useState<string>('national')
  const [selectedProvince, setSelectedProvince] = useState<string | null>(null)
  const { data: thresholds } = useWaiThresholds()

  const { data: summaries, isLoading, refetch, isFetching } = useQuery<AssetWeeklySummary[]>({
    queryKey: ['weekly-summary', 24],
    queryFn: () => waterApi.getWeeklySummary(24),
    refetchInterval: REFRESH_MS,
  })

  const { data: indicators } = useQuery<WaterIndicator[]>({
    queryKey: ['indicators', 500],
    queryFn: () => waterApi.getIndicators({ limit: 500 }),
    refetchInterval: REFRESH_MS,
  })

  const { data: predictions } = useQuery<WaterPrediction[]>({
    queryKey: ['predictions', 'with-actual'],
    queryFn: () => waterApi.getPredictions({ include_actual: true }),
    refetchInterval: REFRESH_MS,
  })

  const { data: regionList } = useQuery<Region[]>({
    queryKey: ['regions'],
    queryFn: () => waterApi.getRegions(),
    staleTime: 5 * 60_000,
  })

  const regions = useMemo(() => summaries ? aggregateByRegion(summaries) : [], [summaries])
  const displayRegions = selectedProvince
    ? regions.filter(r => r.province === selectedProvince)
    : regions

  // Latest indicator week (the real, current WAI rows).
  const { latestWeek, latestRows, latestQuality, latestWeekAgeDays } = useMemo(() => {
    if (!indicators?.length) {
      return { latestWeek: '', latestRows: [] as WaterIndicator[], latestQuality: '', latestWeekAgeDays: null as number | null }
    }
    const week = indicators.map(i => i.week_start_date).sort().slice(-1)[0]
    const rows = indicators.filter(i => i.week_start_date === week)
    const qualities = Array.from(new Set(rows.map(r => (r.quality_status || r.data_quality || '').toUpperCase()).filter(Boolean)))
    const quality = qualities.includes('PARTIAL') ? 'PARTIAL' : qualities.includes('VALID') ? 'VALID' : (qualities[0] || '')
    const ageDays = Math.max(0, Math.round((Date.now() - new Date(week + 'T00:00:00Z').getTime()) / 86_400_000))
    return { latestWeek: week, latestRows: rows, latestQuality: quality, latestWeekAgeDays: ageDays }
  }, [indicators])

  // Latest observed week across assets (freshness of the flow sections).
  const obsThrough = useMemo(() => {
    let max = ''
    for (const s of summaries || []) for (const w of s.weeks) if (w.week_start > max) max = w.week_start
    return max
  }, [summaries])

  // Newest actual observation timestamp (real ingestion date, not week bucket).
  const lastObs = useMemo(() => {
    let max = ''
    for (const s of summaries || []) {
      const ts = s.last_observed_at
      if (ts && ts > max) max = ts
    }
    return max ? max.slice(0, 10) : ''
  }, [summaries])

  // National totals
  const national = useMemo(() => {
    if (!regions.length) return null
    const totalObs = regions.reduce((s, r) => s + r.totalObs, 0)
    const totalAssets = regions.reduce((s, r) => s + r.assetCount, 0)
    const provinces = regions.length
    return { totalObs, totalAssets, provinces }
  }, [regions])

  // Latest week per province for trend comparison
  const latestByProvince = useMemo(() => {
    const map = new Map<string, { inflow: number; outflow: number; week: string }>()
    for (const reg of regions) {
      const weeks = Object.entries(reg.weeks).sort(([a], [b]) => b.localeCompare(a))
      if (weeks.length > 0) {
        const [wk, w] = weeks[0]
        const avgIn = w.observations > 0 ? w.totalInflow / w.observations : 0
        const avgOut = w.observations > 0 ? w.totalOutflow / w.observations : 0
        map.set(reg.province, { inflow: avgIn, outflow: avgOut, week: wk })
      }
    }
    return map
  }, [regions])

  const pva = useMemo(
    () => (predictions && indicators
      ? buildPredictedVsActual(predictions, indicators, thresholds, pvaSelected)
      : null),
    [predictions, indicators, thresholds, pvaSelected],
  )

  return (
    <AppShell>
      <div className="space-y-5">
        <PageHeader
          title="Indicators"
          sources={['wai', 'irsa']}
          description="Monthly water availability (WAI), without the validation wall — detail is one tab away."
          icon={<Activity className="h-6 w-6" />}
          action={
            <Button variant="ghost" size="sm" onClick={() => refetch()} loading={isFetching}>
              {!isFetching && <RefreshCw className="h-3.5 w-3.5" />} Refresh
            </Button>
          }
        />

        {/* Freshness strip */}
        <div className="rounded-xl border border-line bg-surface px-4 py-2.5 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs font-mono text-ink-subtle">
          <span>WAI week <span className="text-ink">{latestWeek || '—'}</span> · <span className="text-ink">{latestRows.length}</span> regions</span>
          {latestQuality && (
            <span
              className={latestQuality === 'VALID' ? '' : 'text-warn'}
              title="Indicator quality: PARTIAL means GEE rainfall/ET features were unavailable for that week, so the WAI uses the partial feature set."
            >
              WAI quality <span className="font-semibold">{latestQuality}</span>
              {latestWeekAgeDays != null ? ` · ${latestWeekAgeDays}d old` : ''}
            </span>
          )}
          <span>Observed flows · week <span className="text-ink">{obsThrough || '—'}</span> · last obs <span className="text-ink">{lastObs || '—'}</span></span>
          <span>Predictions <span className="text-ink">{(predictions || []).length}</span> rows · model <span className="text-ink">{predictions?.[0]?.model_version || '—'}</span></span>
        </div>

        {/* Tabs: simple default; flows and validation detail behind tabs */}
        <div className="flex gap-1 rounded-xl border border-line-strong bg-surface-alt p-1 w-fit flex-wrap">
          {([
            ['overview', 'Overview'],
            ['flows', 'Observed flows'],
            ['validation', 'Validation & trust'],
          ] as const).map(([key, label]) => (
            <button
              key={key}
              onClick={() => setTab(key)}
              className={`rounded-lg px-4 py-2 text-sm font-medium transition-colors ${
                tab === key ? 'bg-brand-soft text-brand' : 'text-ink-muted hover:text-ink'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {tab === 'overview' && (
          <>
            {/* National WAI headline */}
            {latestWeek && (
              <NationalWaiCard rows={latestRows} week={latestWeek} thresholds={thresholds} />
            )}

            {/* Observed satellite inputs behind the index */}
            {latestWeek && <ObservedInputsRow rows={latestRows} />}

            {/* Regions needing water most (top 5 + view all) */}
            {latestWeek && indicators && (
              <RegionsTableCard rows={latestRows} week={latestWeek} regions={regionList || []} />
            )}

            {/* One main chart + next predicted week */}
            <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
              <div className="xl:col-span-2">
                {pva && (
                  <PredictedVsActualChart data={pva} selected={pvaSelected} onSelect={setPvaSelected} />
                )}
              </div>
              <div className="space-y-5">
                {predictions && <UpcomingCard predictions={predictions} />}
                <div className="rounded-xl border border-line bg-surface p-4 text-sm leading-relaxed text-ink-subtle">
                  <span className="font-semibold text-ink-muted">How to read this:</span> WAI is a monthly
                  satellite index (rainfall, evapotranspiration, surface water) — not a daily flow reading.
                  Daily flows are on Overview and Station detail. Predictions are scored against the observed
                  indicator once each target week completes; the scored detail is under Validation &amp; trust.
                </div>
              </div>
            </div>
          </>
        )}

        {tab === 'validation' && (
          <>
            {/* WAI trust: provenance, independent checks, forecast accuracy */}
            <WaiTrustPanel />
            {pva && <PredictedVsActualTable detail={pva.detail} />}
          </>
        )}

        {tab === 'flows' && (
          <>
        {/* Observed flow KPIs */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {[
            { label: 'Provinces', value: national?.provinces ?? '—', color: 'sky' },
            { label: 'Assets', value: national?.totalAssets ?? '—', color: 'emerald' },
            { label: 'Total Observations', value: national?.totalObs?.toLocaleString() ?? '—', color: 'violet' },
            { label: 'Data Sources', value: 'IRSA · Kaggle · FFD', color: 'amber' },
          ].map(kpi => (
            <div key={kpi.label} className="rounded-xl border border-line bg-surface p-4">
              <div className="text-xs font-medium uppercase tracking-wider text-ink-subtle mb-1">{kpi.label}</div>
              <div className="text-2xl font-bold text-ink">{kpi.value}</div>
            </div>
          ))}
        </div>

        {/* Observed flows section header */}
        <div className="flex items-center gap-2">
          <h2 className="text-base font-semibold text-ink">Observed flows by province</h2>
          <span className="text-xs text-ink-subtle">IRSA · Kaggle · FFD/PMD weekly aggregates</span>
          {lastObs && (
            <span className="ml-auto text-xs font-mono font-semibold text-ok">latest observation {lastObs}</span>
          )}
        </div>

        {/* Province filter */}
        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={() => setSelectedProvince(null)}
            className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${!selectedProvince ? 'bg-brand-soft text-brand border border-brand/25' : 'text-ink-subtle hover:text-ink-muted border border-transparent'}`}
          >
            All Provinces
          </button>
          {regions.map(r => (
            <button
              key={r.province}
              onClick={() => setSelectedProvince(r.province)}
              className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${selectedProvince === r.province ? 'bg-brand-soft text-brand border border-brand/25' : 'text-ink-subtle hover:text-ink-muted border border-transparent'}`}
            >
              {r.province} <span className="text-ink-subtle ml-1">({r.assetCount})</span>
            </button>
          ))}
        </div>

        {isLoading && (
          <div className="rounded-xl border border-line bg-surface p-12 text-center">
            <RefreshCw className="w-5 h-5 text-ink-subtle animate-spin mx-auto mb-2" />
            <p className="text-sm text-ink-subtle">Loading indicators...</p>
          </div>
        )}

        {/* Region cards */}
        {displayRegions.map(region => {
          const latest = latestByProvince.get(region.province)
          const weeks = Object.entries(region.weeks).sort(([a], [b]) => a.localeCompare(b))
          const prevWeek = weeks.length > 1 ? weeks[weeks.length - 2] : null
          const prevInflow = prevWeek ? (prevWeek[1].observations > 0 ? prevWeek[1].totalInflow / prevWeek[1].observations : 0) : 0

          return (
            <div key={region.province} className="rounded-xl border border-line bg-surface overflow-hidden">
              {/* Header */}
              <div className="px-5 py-4 border-b border-line flex items-center justify-between">
                <div>
                  <div className="flex items-center gap-2">
                    <div className="w-3 h-3 rounded-full" style={{ backgroundColor: PROVINCE_COLORS[region.province] || 'rgb(var(--chart-axis))' }} />
                    <h3 className="text-sm font-semibold text-ink">{region.province}</h3>
                    <span className="text-xs text-ink-subtle">{region.assetCount} assets · {region.totalObs.toLocaleString()} obs</span>
                    {region.lastObs && (
                      <span className="text-xs font-mono font-semibold text-ok">last obs {region.lastObs.slice(0, 10)}</span>
                    )}
                  </div>
                  <p className="text-xs text-ink-subtle mt-0.5">{region.assets.join(' · ')}</p>
                </div>
                {latest && (
                  <div className="text-right">
                    <div className="flex items-center gap-4">
                      <div>
                        <div className="text-xs text-ink-subtle uppercase tracking-wider">Avg Inflow</div>
                        <div className="text-sm font-semibold text-ink">{fmtNumber(latest.inflow)}</div>
                        <TrendArrow current={latest.inflow} previous={prevInflow} />
                      </div>
                      <div>
                        <div className="text-xs text-ink-subtle uppercase tracking-wider">Avg Outflow</div>
                        <div className="text-sm font-semibold text-ink">{fmtNumber(latest.outflow)}</div>
                      </div>
                    </div>
                    <div className="mt-0.5 text-xs font-mono text-ink-subtle">
                      week {latest.week} → {weekEnd(latest.week).slice(5)}
                      {region.lastObs ? ` · obs to ${region.lastObs.slice(0, 10)}` : ''}
                    </div>
                  </div>
                )}
              </div>

              {/* Chart */}
              <div className="px-5 py-3 border-b border-line">
                <RegionChart region={region} />
              </div>

              {/* Weekly detail table */}
              <div className="overflow-x-auto max-h-[300px]">
                <table className="w-full text-sm">
                  <thead className="sticky top-0 bg-surface">
                    <tr className="border-b border-line">
                      <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Week (mon–sun)</th>
                      <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Obs</th>
                      <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Avg Inflow</th>
                      <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Avg Outflow</th>
                      <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Avg Discharge</th>
                      <th className="px-4 py-2 text-right text-xs font-medium uppercase tracking-wider text-ink-subtle">Assets</th>
                      <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Sources</th>
                      <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-ink-subtle">Origin</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...weeks].reverse().map(([wk, w], i) => {
                      const avgIn = w.observations > 0 ? w.totalInflow / w.observations : 0
                      const avgOut = w.observations > 0 ? w.totalOutflow / w.observations : 0
                      const avgDis = w.observations > 0 ? w.totalDischarge / w.observations : 0
                      return (
                        <tr key={wk} className={`border-b border-line ${i === 0 ? 'bg-brand-soft' : 'hover:bg-surface-alt'} transition-colors`}>
                          <td className="px-4 py-2 font-medium text-ink-muted">
                            {wk}
                            <span className="text-ink-subtle font-normal"> → {weekEnd(wk).slice(5)}</span>
                            {i === 0 && <span className="ml-1.5 text-xs text-brand font-semibold">LATEST</span>}
                          </td>
                          <td className="px-4 py-2 text-right text-ink-muted">{w.observations}</td>
                          <td className="px-4 py-2 text-right font-medium text-ink">{fmtNumber(avgIn)}</td>
                          <td className="px-4 py-2 text-right text-ink-muted">{fmtNumber(avgOut)}</td>
                          <td className="px-4 py-2 text-right text-ink-muted">{fmtNumber(avgDis)}</td>
                          <td className="px-4 py-2 text-right text-ink-muted">{w.assetCount}</td>
                          <td className="px-4 py-2">
                            <div className="flex flex-wrap gap-1">
                              {Array.from(w.sources).map(s => <SourceBadge key={s} source={s} />)}
                            </div>
                          </td>
                          <td className="px-4 py-2">
                            <div className="flex flex-wrap gap-1">
                              {Array.from(w.origins).map(o => <OriginBadge key={o} origin={o} />)}
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )
        })}
          </>
        )}
      </div>
    </AppShell>
  )
}
